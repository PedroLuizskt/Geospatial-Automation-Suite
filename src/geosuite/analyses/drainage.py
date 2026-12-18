"""The drainage network over a unit: lengths, density, Strahler orders, rivers and springs.

The analysis reads the stretches of the BHO around the unit
(:mod:`geosuite.domain.vector_themes.drainage`), cuts them to it and measures:

* the **length** of each stretch inside the unit: the ANA length of the stretch
  (``NUCOMPTREC``, km) times the share of its line inside the unit, both
  measured on the ellipsoid, so lines generalized by the server keep their
  exact length; stretches without that attribute use the length of the cut;
* the **springs**: the upstream end of each stretch no other stretch flows
  into (no stretch has it as ``NUTRJUS``), counted when it lies inside the
  unit. The stretches read for the box of the unit are enough to know: a
  tributary meets the stretch it feeds at that point, so it meets the box
  too. The upstream end is the end farther from the stretch downstream (or,
  at an outlet, the first vertex: BHO lines follow the flow).

Example:
    >>> from shapely.geometry import LineString, box
    >>> from geosuite.domain.aoi import AOI
    >>> from geosuite.domain.features import Feature
    >>> from geosuite.domain.territory import CustomArea
    >>> from geosuite.domain.vector_themes.drainage import BHO_5K, HYDROGRAPHY
    >>> from geosuite.testing import FakeFeatureService
    >>> def stretch(code, down, line):
    ...     return Feature(LineString(line), {"COTRECHO": code, "NUTRJUS": down, "NUSTRAHLER": 1})
    >>> fake = FakeFeatureService(
    ...     {
    ...         BHO_5K.name: [
    ...             stretch(1, 3, [(-43.99, -20.995), (-43.995, -20.995)]),
    ...             stretch(2, 3, [(-43.995, -20.999), (-43.995, -20.995)]),
    ...             stretch(3, None, [(-43.995, -20.995), (-43.995, -20.991)]),
    ...         ]
    ...     }
    ... )
    >>> aoi = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44, -21, -43.98, -20.99))
    >>> outcome = DrainageAnalysis(fake, HYDROGRAPHY).run(aoi)
    >>> outcome.result.springs, outcome.result.stretches
    (2, 3)
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Point
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.overlay import Linear, clip_to, geodesic_length_m, linear_part
from geosuite.domain.aoi import AOI
from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.drainage import (
    DOMAIN,
    DOWNSTREAM,
    LENGTH_KM,
    MAX_RIVERS,
    RIVER_NAME,
    STRAHLER,
    STRETCH_CODE,
    DrainageNetwork,
    DrainageTheme,
    choose_network,
)
from geosuite.domain.vector_themes.results import (
    HECTARES_PER_KM2,
    DomainLength,
    DrainageResult,
    OrderLength,
    RiverLength,
)
from geosuite.log import get_logger
from geosuite.ports import FeatureService

log = get_logger(__name__)

METERS_PER_KM: Final = 1000.0
NO_DOMAIN: Final = "Sem informação"


@dataclass(frozen=True, slots=True)
class DrainagePieces:
    """What the map draws: the stretches cut to the unit, their orders and the springs.

    Attributes:
        lines: Stretches inside the unit, longitude/latitude.
        orders: Strahler order of each line (0 without one).
        springs: Springs inside the unit.
        lengths_km: Length of each line inside the unit.
        codes: BHO code of each stretch (``COTRECHO``).
        names: River name of each stretch, ``None`` without one.
    """

    lines: tuple[Linear, ...]
    orders: tuple[int, ...]
    springs: tuple[Point, ...]
    lengths_km: tuple[float, ...] = ()
    codes: tuple[int | None, ...] = ()
    names: tuple[str | None, ...] = ()


@dataclass(frozen=True, slots=True)
class DrainageOutcome:
    """What :meth:`DrainageAnalysis.run` returns: the result and the pieces of the map."""

    result: DrainageResult
    pieces: DrainagePieces


def _endpoints(geometry: BaseGeometry) -> tuple[Point, Point]:
    lines = list(geometry.geoms) if isinstance(geometry, MultiLineString) else [geometry]
    first, last = lines[0], lines[-1]
    if not isinstance(first, LineString) or not isinstance(last, LineString):
        raise ValueError(f"A drainage stretch must be linear, got {geometry.geom_type}")
    return Point(first.coords[0]), Point(last.coords[-1])


def upstream_end(geometry: BaseGeometry, downstream: BaseGeometry | None) -> Point:
    """The upstream end of a stretch: the end farther from the stretch it flows into.

    Without the stretch downstream (an outlet, or a neighbour not read), the
    first vertex, since BHO lines follow the flow.

    Example:
        >>> line = LineString([(0, 0), (1, 0)])
        >>> upstream_end(line, LineString([(0, 0), (0, -1)])).coords[0]
        (1.0, 0.0)
        >>> upstream_end(line, None).coords[0]
        (0.0, 0.0)
    """
    start, end = _endpoints(geometry)
    if downstream is None:
        return start
    return start if start.distance(downstream) >= end.distance(downstream) else end


@dataclass(frozen=True, slots=True)
class _Stretch:
    feature: Feature
    piece: Linear
    length_km: float
    order: int


class DrainageAnalysis:
    """Measure the drainage network over any area of interest."""

    def __init__(
        self,
        service: FeatureService,
        theme: DrainageTheme,
        network: DrainageNetwork | None = None,
    ) -> None:
        """Keep the feature service, the theme and the network to read.

        Args:
            service: Feature services (or a fake in tests).
            theme: The drainage theme.
            network: Edition to read; ``None`` chooses by the area of the unit
                (:func:`~geosuite.domain.vector_themes.drainage.choose_network`).
        """
        self._service = service
        self._theme = theme
        self._network = network

    def network_for(self, aoi: AOI) -> DrainageNetwork:
        """The network read for ``aoi``."""
        return self._network or choose_network(aoi.area_ha() / HECTARES_PER_KM2)

    def run(self, aoi: AOI) -> DrainageOutcome:
        """Read, cut and measure the stretches around ``aoi``, and find its springs.

        Raises:
            DataSourceError: If the service fails.
        """
        network = self.network_for(aoi)
        layer = self._theme.layer(network)
        region = aoi.to_crs(SIRGAS2000_GEOGRAPHIC).geometry
        features = self._service.features(layer, region, label=aoi.label)
        stretches = self._cut(features, region)
        springs = self._springs(features, region)
        orders: dict[int, list[float]] = defaultdict(list)
        rivers: dict[str, list[float]] = defaultdict(list)
        river_orders: dict[str, int] = defaultdict(int)
        domains: dict[str, list[float]] = defaultdict(list)
        for stretch in stretches:
            orders[stretch.order].append(stretch.length_km)
            name = stretch.feature.text(RIVER_NAME)
            if name is not None:
                rivers[name].append(stretch.length_km)
                river_orders[name] = max(river_orders[name], stretch.order)
            domains[stretch.feature.text(DOMAIN) or NO_DOMAIN].append(stretch.length_km)
        river_rows = sorted(
            (
                RiverLength(name=name, length_km=math.fsum(lengths), order=river_orders[name])
                for name, lengths in rivers.items()
            ),
            key=lambda item: (-item.length_km, item.name),
        )[:MAX_RIVERS]
        source = self._theme.source(network)
        result = DrainageResult(
            unit=aoi.unit,
            theme=self._theme.key,
            edition=source.edition,
            network=network.value,
            length_km=math.fsum(stretch.length_km for stretch in stretches),
            springs=len(springs),
            stretches=len(stretches),
            orders=tuple(
                OrderLength(order=order, length_km=math.fsum(lengths), stretches=len(lengths))
                for order, lengths in sorted(orders.items())
            ),
            rivers=tuple(river_rows),
            domains=tuple(
                sorted(
                    (
                        DomainLength(domain=domain, length_km=math.fsum(lengths))
                        for domain, lengths in domains.items()
                    ),
                    key=lambda item: (-item.length_km, item.domain),
                )
            ),
            region_area_ha=aoi.area_ha(),
            provenance=tuple(
                item
                for item in (aoi.provenance, source.provenance(datetime.now(UTC)))
                if item is not None
            ),
            warnings=() if stretches else ("No drainage stretch inside the unit",),
        )
        log.info(
            "%s of %s: %d stretch(es), %.1f km, %d spring(s) (%s)",
            self._theme.key,
            aoi.label,
            result.stretches,
            result.length_km,
            result.springs,
            result.edition,
        )
        for warning in result.warnings:
            log.warning("%s: %s", aoi.label, warning)
        return DrainageOutcome(
            result=result,
            pieces=DrainagePieces(
                lines=tuple(stretch.piece for stretch in stretches),
                orders=tuple(stretch.order for stretch in stretches),
                springs=tuple(springs),
                lengths_km=tuple(stretch.length_km for stretch in stretches),
                codes=tuple(stretch.feature.integer(STRETCH_CODE) for stretch in stretches),
                names=tuple(stretch.feature.text(RIVER_NAME) for stretch in stretches),
            ),
        )

    def _cut(self, features: Sequence[Feature], region: BaseGeometry) -> list[_Stretch]:
        lines = [feature.geometry for feature in features]
        cut = [
            (index, part)
            for index, piece in enumerate(clip_to(lines, region))
            if (part := linear_part(piece)) is not None
        ]
        whole = geodesic_length_m([lines[index] for index, _ in cut])
        inside = geodesic_length_m([part for _, part in cut])
        stretches: list[_Stretch] = []
        for (index, part), full_m, part_m in zip(cut, whole, inside, strict=True):
            feature = features[index]
            share = min(1.0, float(part_m / full_m)) if full_m > 0 else 1.0
            attribute = feature.number(LENGTH_KM)
            length = attribute * share if attribute and attribute > 0 else part_m / METERS_PER_KM
            stretches.append(_Stretch(feature, part, float(length), feature.integer(STRAHLER) or 0))
        return stretches

    def _springs(self, features: Sequence[Feature], region: BaseGeometry) -> list[Point]:
        by_code = {
            code: feature.geometry
            for feature in features
            if (code := feature.integer(STRETCH_CODE)) is not None
        }
        drained = {feature.integer(DOWNSTREAM) for feature in features}
        candidates: list[Point] = []
        for feature in features:
            code = feature.integer(STRETCH_CODE)
            if code is None or code in drained or linear_part(feature.geometry) is None:
                continue
            downstream = feature.integer(DOWNSTREAM)
            candidates.append(
                upstream_end(
                    feature.geometry, by_code.get(downstream) if downstream is not None else None
                )
            )
        if not candidates:
            return []
        points = np.empty(len(candidates), dtype=object)
        points[:] = candidates
        inside = np.asarray(shapely.covers(region, points), dtype=bool)
        return [point for point, keep in zip(candidates, inside, strict=True) if keep]
