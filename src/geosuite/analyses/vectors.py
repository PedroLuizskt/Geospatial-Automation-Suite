"""Polygon themes read from feature services: the area of each class over a unit.

One analysis serves every polygon theme (soils, geomorphology, vegetation, biomes):

1. read the features of the theme's layer around the unit (the service
   filters by bounding box);
2. cut them to the unit (:func:`~geosuite.core.overlay.clip_to`: polygons
   strictly inside are kept whole);
3. measure each piece in SIRGAS 2000 / Brazil Albers (EPSG:10857), the
   equal-area projection of the IBGE official areas;
4. sum the areas by class name, and by the theme's second grouping, largest
   first; colors follow that order (:func:`~geosuite.domain.vector_themes.base.assign_colors`).

The pieces come back with the result (:class:`VectorOutcome`), so the map
draws exactly what was measured.

Example:
    >>> from shapely.geometry import box
    >>> from geosuite.domain.aoi import AOI
    >>> from geosuite.domain.features import Feature
    >>> from geosuite.domain.territory import CustomArea
    >>> from geosuite.domain.vector_themes.soils import SOILS
    >>> from geosuite.testing import FakeFeatureService
    >>> fake = FakeFeatureService(
    ...     {
    ...         SOILS.layer.name: [
    ...             Feature(box(-44, -21, -43.995, -20.99), {"legenda": "Latossolo"}),
    ...             Feature(box(-43.995, -21, -43.99, -20.99), {"legenda": "Argissolo"}),
    ...         ]
    ...     }
    ... )
    >>> aoi = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44, -21, -43.99, -20.99))
    >>> outcome = VectorThemeAnalysis(fake, SOILS).run(aoi)
    >>> [(row.label, round(row.area_ha)) for row in outcome.result.classes.rows]
    [('Latossolo', 58), ('Argissolo', 58)]
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.core.overlay import clip_to, equal_area_m2, polygonal_part
from geosuite.domain.aoi import AOI
from geosuite.domain.features import Feature
from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.themes.results import MIN_MAPPED_SHARE
from geosuite.domain.vector_themes.base import VectorTheme, assign_colors
from geosuite.domain.vector_themes.results import VectorThemeResult
from geosuite.log import get_logger
from geosuite.ports import FeatureService

log = get_logger(__name__)

SQUARE_METERS_PER_HECTARE: Final = 10_000.0
MAX_MAPPED_SHARE: Final = 1.005
"""Above this share of the unit, the layer has overlapping polygons."""


@dataclass(frozen=True, slots=True)
class ClassPieces:
    """The polygons of the unit by class, longitude/latitude, as measured.

    Attributes:
        class_ids: Class of each piece (the ids of the result's table).
        geometries: The pieces, cut to the unit.
        areas_ha: Area of each piece.
        secondary: Name of the theme's second grouping for each piece (empty without one).
    """

    class_ids: tuple[int, ...]
    geometries: tuple[Polygonal, ...]
    areas_ha: tuple[float, ...] = ()
    secondary: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class VectorOutcome:
    """What :meth:`VectorThemeAnalysis.run` returns: the result and the pieces of the map."""

    result: VectorThemeResult
    pieces: ClassPieces


def class_table(
    title: str,
    names: Sequence[str],
    areas_m2: Sequence[float],
    colors: Callable[[list[str]], dict[str, str]],
) -> tuple[ClassAreaTable, dict[str, int]]:
    """Sum ``areas_m2`` by name into a table numbered from 1, largest first.

    Args:
        title: Title of the table.
        names: Class name of each piece.
        areas_m2: Area of each piece.
        colors: Colors of the names, given largest first.

    Returns:
        The table and the id of each name.
    """
    totals: dict[str, float] = defaultdict(float)
    for name, area in zip(names, areas_m2, strict=True):
        totals[name] += float(area)
    order = sorted(totals, key=lambda name: (-totals[name], name))
    palette = colors(order)
    ids = {name: number for number, name in enumerate(order, start=1)}
    rows = tuple(
        ClassArea(
            class_id=ids[name],
            label=name,
            area_ha=totals[name] / SQUARE_METERS_PER_HECTARE,
            color=palette[name],
        )
        for name in order
    )
    return ClassAreaTable(title=title, rows=rows), ids


class VectorThemeAnalysis:
    """Measure one polygon theme over any area of interest."""

    def __init__(self, service: FeatureService, theme: VectorTheme) -> None:
        """Keep the feature service and the theme.

        Args:
            service: Feature services (or a fake in tests).
            theme: The theme, from :data:`~geosuite.domain.catalog.VECTOR_THEMES`.
        """
        self._service = service
        self._theme = theme

    @property
    def theme(self) -> VectorTheme:
        """The theme measured."""
        return self._theme

    def run(self, aoi: AOI) -> VectorOutcome:
        """Read, cut and measure the theme's polygons over ``aoi``.

        Raises:
            DataSourceError: If the service fails.
        """
        theme = self._theme
        region = aoi.to_crs(SIRGAS2000_GEOGRAPHIC).geometry
        features = self._service.features(theme.layer, region, label=aoi.label)
        kept: list[tuple[Feature, Polygonal]] = []
        for feature, piece in zip(
            features, clip_to([f.geometry for f in features], region), strict=True
        ):
            polygonal = polygonal_part(piece)
            if polygonal is not None:
                kept.append((feature, polygonal))
        pieces = [piece for _, piece in kept]
        areas = [float(area) for area in equal_area_m2(pieces)]
        names = [theme.classes.name_of(feature) for feature, _ in kept]
        table, ids = class_table(theme.key, names, areas, theme.colors_for)
        secondary_names = (
            [theme.secondary.name_of(feature) for feature, _ in kept]
            if theme.secondary is not None
            else []
        )
        secondary = self._secondary(secondary_names, areas)
        result = VectorThemeResult(
            unit=aoi.unit,
            theme=theme.key,
            edition=theme.source.edition,
            scale=theme.scale,
            classes=table,
            secondary=secondary,
            features_read=len(features),
            region_area_ha=aoi.area_ha(),
            provenance=tuple(
                item
                for item in (aoi.provenance, theme.source.provenance(_now()))
                if item is not None
            ),
        )
        result = result.model_copy(update={"warnings": self._warnings(result)})
        log.info(
            "%s of %s: %d class(es) on %.1f%% of the unit (%d feature(s) read)",
            theme.key,
            aoi.label,
            len(table.rows),
            100 * result.mapped_share,
            len(features),
        )
        for warning in result.warnings:
            log.warning("%s: %s", aoi.label, warning)
        return VectorOutcome(
            result=result,
            pieces=ClassPieces(
                class_ids=tuple(ids[name] for name in names),
                geometries=tuple(pieces),
                areas_ha=tuple(area / SQUARE_METERS_PER_HECTARE for area in areas),
                secondary=tuple(secondary_names),
            ),
        )

    def _secondary(self, names: Sequence[str], areas: Sequence[float]) -> ClassAreaTable | None:
        if self._theme.secondary is None:
            return None
        table, _ = class_table(
            f"{self._theme.key}-secondary", names, areas, lambda order: assign_colors(order, ())
        )
        return table

    def _warnings(self, result: VectorThemeResult) -> tuple[str, ...]:
        theme = self._theme
        if not result.classes.rows:
            return (f"No {theme.key} data inside the unit",)
        share = result.mapped_share
        if theme.covers_unit and share < MIN_MAPPED_SHARE:
            return (
                f"Only {share:.1%} of the unit has a {theme.key} class "
                "(the layer has gaps, or its limits differ from the IBGE mesh)",
            )
        if share > MAX_MAPPED_SHARE:
            return (f"Classes cover {share:.1%} of the unit: the layer has overlapping polygons",)
        return ()


def _now() -> datetime:
    return datetime.now(UTC)
