"""The CAR dossier of a municipality: its registrations by status, type, condition and size.

The properties come from a :class:`~geosuite.ports.CarRepository` (the SICAR
GeoServer selects them by the IBGE code of the municipality; the GeoParquet
copy by the prefix of their CAR code). The analysis:

1. projects every perimeter to the metric CRS of the municipality (its UTM
   zone, or Brazil Albers when it spans more than one) and measures it;
2. counts the properties and sums their declared areas by status, type,
   condition and size class in fiscal modules (Lei 8.629/1993, art. 4);
3. measures how much of the municipality the active properties cover, with
   their overlaps counted once, and how much they overlap one another (a
   sum of declared areas larger than the municipality is common, and v1
   printed it without saying why).

Example:
    >>> from geosuite.testing.car_demo import demo_municipality  # doctest: +SKIP
    >>> outcome = MunicipalDossier().run(
    ...     aoi, repository.municipality(unit, aoi.geometry)
    ... )  # doctest: +SKIP
    >>> outcome.result.status_row(CarStatus.ACTIVE).count  # doctest: +SKIP
    10
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import numpy as np
import shapely

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, crs_label
from geosuite.core.geometry import Polygonal
from geosuite.core.overlay import project_all
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarKind, CarProperty, CarRead, CarStatus, SizeClass
from geosuite.domain.car_municipal import CarMunicipalResult, GroupRow, PropertyRow
from geosuite.domain.territory import Municipality
from geosuite.log import get_logger

log = get_logger(__name__)

SQUARE_METERS_PER_HECTARE: Final = 10_000.0


@dataclass(frozen=True, slots=True)
class MunicipalPieces:
    """What the map of the dossier draws: every perimeter (lon/lat) with its code and status."""

    codes: tuple[str, ...]
    statuses: tuple[CarStatus | None, ...]
    geometries: tuple[Polygonal, ...]


@dataclass(frozen=True, slots=True)
class MunicipalOutcome:
    """What :meth:`MunicipalDossier.run` returns: the result and the map pieces."""

    result: CarMunicipalResult
    pieces: MunicipalPieces


def _key(value: object) -> str | None:
    if value is None:
        return None
    return value.value if isinstance(value, StrEnum) else str(value)


def _groups[K: Hashable](
    rows: Sequence[PropertyRow],
    key: Callable[[PropertyRow], K | None],
    order: Sequence[K] | None,
) -> tuple[GroupRow, ...]:
    """Count and declared area by ``key``, in ``order`` (``None`` last) or by frequency."""
    counts: Counter[K | None] = Counter()
    areas: dict[K | None, list[float]] = defaultdict(list)
    for row in rows:
        value = key(row)
        counts[value] += 1
        areas[value].append(row.area_ha)
    present: list[K | None]
    if order is not None:
        present = [value for value in order if value in counts]
        present += [value for value in counts if value not in order]
    else:
        present = sorted(counts, key=lambda value: (-counts[value], value is None, str(value)))
    return tuple(
        GroupRow(key=_key(value), count=counts[value], area_ha=math.fsum(areas[value]))
        for value in present
    )


class MunicipalDossier:
    """Summarize the CAR registrations of a municipality."""

    def run(self, aoi: AOI, read: CarRead) -> MunicipalOutcome:
        """Measure and group the properties of ``read`` over the municipality of ``aoi``.

        Raises:
            ValueError: If ``aoi`` is not a municipality.
        """
        unit = aoi.unit
        if not isinstance(unit, Municipality):
            raise ValueError(f"A CAR dossier is made for a municipality, not for {unit.label}")
        metric = aoi.metric_crs()
        region = aoi.to_crs(metric).geometry
        records = list(read.properties)
        projected = project_all([record.geometry for record in records], metric)
        measured = [float(geometry.area) / SQUARE_METERS_PER_HECTARE for geometry in projected]
        centers = (
            project_all(
                list(shapely.centroid(np.array(projected, dtype=object))),
                SIRGAS2000_GEOGRAPHIC,
                metric,
            )
            if records
            else []
        )
        rows = [
            self._row(record, area, float(shapely.get_x(center)), float(shapely.get_y(center)))
            for record, area, center in zip(records, measured, centers, strict=True)
        ]
        order = sorted(range(len(rows)), key=lambda index: (-rows[index].area_ha, rows[index].code))
        active = [
            geometry
            for record, geometry in zip(records, projected, strict=True)
            if record.status is CarStatus.ACTIVE
        ]
        union = shapely.union_all(active) if active else None
        covered = float(shapely.intersection(union, region).area) if union is not None else 0.0
        overlap = (
            math.fsum(float(geometry.area) for geometry in active) - float(union.area)
            if union is not None
            else 0.0
        )
        warnings = list(read.warnings)
        if not records:
            warnings.append(f"No CAR registration was found for {unit.label}")
        sorted_rows = [rows[index] for index in order]
        result = CarMunicipalResult(
            unit=unit,
            source=read.source,
            region_area_ha=float(region.area) / SQUARE_METERS_PER_HECTARE,
            crs=crs_label(metric),
            properties=tuple(sorted_rows),
            by_status=_groups(sorted_rows, lambda row: row.status, list(CarStatus)),
            by_kind=_groups(sorted_rows, lambda row: row.kind, list(CarKind)),
            by_size=_groups(sorted_rows, lambda row: row.size_class, list(SizeClass)),
            by_condition=_groups(sorted_rows, lambda row: row.condition, None),
            active_covered_ha=covered / SQUARE_METERS_PER_HECTARE,
            active_overlap_ha=max(overlap, 0.0) / SQUARE_METERS_PER_HECTARE,
            provenance=tuple(
                item for item in (aoi.provenance, read.provenance) if item is not None
            ),
            warnings=tuple(warnings),
        )
        log.info(
            "%s: %d CAR registration(s), %d active covering %.1f%% of the municipality",
            unit.label,
            result.count,
            result.status_row(CarStatus.ACTIVE).count,
            100 * result.active_covered_share,
        )
        for warning in result.warnings:
            log.warning("%s: %s", unit.label, warning)
        pieces = MunicipalPieces(
            codes=tuple(records[index].code for index in order),
            statuses=tuple(records[index].status for index in order),
            geometries=tuple(records[index].geometry for index in order),
        )
        return MunicipalOutcome(result=result, pieces=pieces)

    @staticmethod
    def _row(record: CarProperty, measured_ha: float, lon: float, lat: float) -> PropertyRow:
        return PropertyRow(
            code=record.code,
            status=record.status,
            kind=record.kind,
            condition=record.condition,
            area_ha=record.area_ha if record.area_ha is not None else measured_ha,
            measured_ha=measured_ha,
            fiscal_modules=record.fiscal_modules,
            size_class=record.size_class,
            created_on=record.created_on,
            updated_on=record.updated_on,
            lon=lon,
            lat=lat,
        )
