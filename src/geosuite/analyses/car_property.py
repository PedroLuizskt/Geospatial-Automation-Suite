"""Characterization of one CAR property: areas, declared themes and the Legal Reserve balance.

From the perimeter (:class:`~geosuite.ports.CarPropertySource`) and the declared
themes (:class:`~geosuite.ports.CarThemeSource`) of a property, the analysis:

1. projects everything to the SIRGAS 2000 / UTM zone of the property, where
   the SICAR measures (the area of the perimeter then equals its declared
   area, ADR 0001), and cuts every theme to the perimeter;
2. dissolves the themes of each group, so overlapping polygons count once,
   and measures the general table of v1: native vegetation, consolidated
   area, APP, Legal Reserve, environmental assets (APP and RL together, no
   overlap), easements, and what has no declared cover (neither vegetation,
   consolidated area, fallow land nor water);
3. measures every declared theme by name (the APP detail of v1);
4. weighs the Legal Reserve requirement by area (Lei 12.651/2012, art. 12,
   paragraph 2): the IBGE biome map (``CREN:lm_bioma_250``) splits the
   property into parts, each inside or outside the Legal Amazon, each with
   its share; v1 picked one biome with ``.iloc[0]`` and tested the Legal
   Amazon with ``intersects``, so a property crossing either limit got one
   share for its whole area.

Inside the Legal Amazon the formation that sets the share (forest, cerrado,
general fields) is taken from the biome (:func:`~geosuite.core.forest_code.typology_from_biome`);
the reports say so.

Example:
    >>> from geosuite.testing.car_demo import demo_property  # doctest: +SKIP
    >>> outcome = PropertyCharacterization(biomes).run(read, themes)  # doctest: +SKIP
    >>> outcome.result.legal_reserve.status  # doctest: +SKIP
    <ReserveStatus.SURPLUS: 'surplus'>
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

import shapely
from pyproj import CRS
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, CRSLike, crs_label, sirgas2000_utm
from geosuite.core.forest_code import (
    LEGAL_AMAZON_FULL_STATES,
    LEGAL_AMAZON_MA_MERIDIAN_DEG,
    LEGAL_AMAZON_PARTIAL_STATE,
    Biome,
    ReserveZone,
    Typology,
    legal_reserve_requirement,
    typology_from_biome,
)
from geosuite.core.geometry import Polygonal, centroid_lonlat, to_polygonal, transform_geometry
from geosuite.core.legal_amazon import west_of_meridian
from geosuite.core.overlay import clip_to, polygonal_part, project_all
from geosuite.domain.car import CarProperty, CarRead, CarThemes, ThemeGroup
from geosuite.domain.car_property import (
    AreaKey,
    AreaRow,
    CarPropertyResult,
    CarRegistry,
    LegalReserveResult,
    ReserveZoneRow,
    ThemeArea,
)
from geosuite.domain.provenance import Provenance
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS, BIOMES
from geosuite.exceptions import GeometryError, LegalRuleError
from geosuite.log import get_logger
from geosuite.ports import FeatureService

log = get_logger(__name__)

SQUARE_METERS_PER_HECTARE: Final = 10_000.0
BIOME_FIELD: Final = "bioma"
MIN_BIOME_COVER: Final = 0.99
"""Below this share of the property covered by the biome map, a warning is printed."""
AREA_TOLERANCE: Final = 1e-6
"""Relative difference below which two areas are the same (rounding of declared areas)."""
DECLARED_TOLERANCE: Final = 0.001
"""Relative difference between declared and measured areas that is worth a warning."""
GROUP_ORDER: Final = tuple(ThemeGroup)


@dataclass(frozen=True, slots=True)
class PropertyPieces:
    """What the map of the property draws, longitude/latitude, as measured.

    Attributes:
        perimeter: The perimeter of the property.
        groups: The union of the themes of each group, cut to the perimeter.
        themes: Every declared theme polygon cut to the perimeter, with its name and group.
    """

    perimeter: Polygonal
    groups: dict[ThemeGroup, Polygonal]
    themes: tuple[tuple[str, ThemeGroup, Polygonal, float], ...] = ()


@dataclass(frozen=True, slots=True)
class PropertyOutcome:
    """What :meth:`PropertyCharacterization.run` returns: the result and the map pieces."""

    result: CarPropertyResult
    pieces: PropertyPieces


def _project(geometry: BaseGeometry, source: CRSLike, target: CRSLike) -> Polygonal:
    return to_polygonal(transform_geometry(geometry, source, target))


def _hectares(geometry: BaseGeometry | None) -> float:
    return 0.0 if geometry is None else float(geometry.area) / SQUARE_METERS_PER_HECTARE


def _union(parts: Sequence[BaseGeometry]) -> Polygonal | None:
    if not parts:
        return None
    return polygonal_part(shapely.union_all(list(parts)))


def _cut(a: Polygonal | None, b: Polygonal | None) -> Polygonal | None:
    if a is None or b is None:
        return None
    return polygonal_part(shapely.intersection(a, b))


def _unique(*sources: Provenance | None) -> tuple[Provenance, ...]:
    """The sources, each once (the zip is both the perimeter and the themes)."""
    found: dict[tuple[str, str], Provenance] = {}
    for item in sources:
        if item is not None:
            found.setdefault((item.dataset, item.uri), item)
    return tuple(found.values())


def _registry(record: CarProperty, read: CarRead) -> CarRegistry:
    return CarRegistry(
        status=record.status,
        kind=record.kind,
        condition=record.condition,
        declared_area_ha=record.area_ha,
        fiscal_modules=record.fiscal_modules,
        size_class=record.size_class,
        municipality=record.municipality,
        municipality_code=record.municipality_code,
        created_on=record.created_on,
        updated_on=record.updated_on,
        source=read.source,
    )


def _legal_amazon_parts(uf: str, piece: Polygonal) -> list[tuple[Polygonal, bool]]:
    """``piece`` (lon/lat) split into its parts inside and outside the Legal Amazon."""
    if uf in LEGAL_AMAZON_FULL_STATES:
        return [(piece, True)]
    if uf != LEGAL_AMAZON_PARTIAL_STATE:
        return [(piece, False)]
    parts: list[tuple[Polygonal, bool]] = []
    try:
        west = west_of_meridian(piece, LEGAL_AMAZON_MA_MERIDIAN_DEG)
    except GeometryError:
        west = None
    if west is not None:
        parts.append((west, True))
    east = polygonal_part(shapely.difference(piece, west)) if west is not None else piece
    if east is not None:
        parts.append((east, False))
    return parts


class PropertyCharacterization:
    """Measure one CAR property: its areas, its themes and its Legal Reserve balance."""

    def __init__(self, biomes: FeatureService) -> None:
        """Keep the service that reads the IBGE biome map.

        Args:
            biomes: Feature services (the IBGE WFS, or a fake in tests).
        """
        self._biomes = biomes

    def run(self, read: CarRead, themes: CarThemes) -> PropertyOutcome:
        """Characterize the property of ``read`` with the themes of ``themes``.

        Raises:
            ValueError: If ``themes`` belongs to another property.
            DataSourceError: If the biome map cannot be read.
        """
        record = read.properties[0]
        if themes.code != record.code:
            raise ValueError(f"Themes of {themes.code} cannot characterize {record.code}")
        unit = record.unit
        lon, lat = centroid_lonlat(record.geometry, SIRGAS2000_GEOGRAPHIC)
        utm = sirgas2000_utm(lon, lat)
        perimeter = _project(record.geometry, SIRGAS2000_GEOGRAPHIC, utm)
        area_ha = _hectares(perimeter)
        cut = self._cut_themes(themes, perimeter, utm)
        groups: dict[ThemeGroup, list[BaseGeometry]] = defaultdict(list)
        for _, group, piece in cut:
            groups[group].append(piece)
        dissolved = {group: _union(parts) for group, parts in groups.items()}
        warnings = list(read.warnings)
        if record.area_ha and abs(area_ha - record.area_ha) > DECLARED_TOLERANCE * record.area_ha:
            warnings.append(
                f"Measured area {area_ha:,.4f} ha differs from the declared "
                f"{record.area_ha:,.4f} ha"
            )
        reserve, biome_warnings, biome_source = self._legal_reserve(
            unit.uf.value, record.geometry, utm, area_ha, dissolved
        )
        warnings += biome_warnings
        result = CarPropertyResult(
            unit=unit,
            registry=_registry(record, read),
            area_ha=area_ha,
            crs=crs_label(utm),
            areas=self._areas(perimeter, area_ha, dissolved),
            themes=self._themes(cut, themes),
            legal_reserve=reserve,
            themes_source=themes.source,
            provenance=_unique(read.provenance, themes.provenance, biome_source),
            warnings=tuple(warnings),
        )
        log.info(
            "%s: %.4f ha, RL required %.4f ha, declared %.4f ha (%s)",
            unit.car_code,
            area_ha,
            reserve.required_ha,
            reserve.existing_ha,
            reserve.status.value,
        )
        for warning in result.warnings:
            log.warning("%s: %s", unit.label, warning)
        pieces = PropertyPieces(
            perimeter=record.geometry,
            groups={
                group: _project(geometry, utm, SIRGAS2000_GEOGRAPHIC)
                for group, geometry in dissolved.items()
                if geometry is not None
            },
            themes=tuple(
                (name, group, _project(piece, utm, SIRGAS2000_GEOGRAPHIC), _hectares(piece))
                for name, group, piece in cut
            ),
        )
        return PropertyOutcome(result=result, pieces=pieces)

    @staticmethod
    def _cut_themes(
        themes: CarThemes, perimeter: Polygonal, utm: CRS
    ) -> list[tuple[str, ThemeGroup, Polygonal]]:
        """Every theme polygon in UTM, cut to the perimeter (empty pieces dropped)."""
        features = themes.features
        projected = project_all([feature.geometry for feature in features], utm)
        found: list[tuple[str, ThemeGroup, Polygonal]] = []
        for feature, piece in zip(features, clip_to(projected, perimeter), strict=True):
            polygonal = polygonal_part(piece)
            if polygonal is not None:
                found.append((feature.name, feature.group, polygonal))
        return found

    @staticmethod
    def _areas(
        perimeter: Polygonal, area_ha: float, dissolved: dict[ThemeGroup, Polygonal | None]
    ) -> tuple[AreaRow, ...]:
        vegetation = dissolved.get(ThemeGroup.NATIVE_VEGETATION)
        app = dissolved.get(ThemeGroup.APP)
        reserve = dissolved.get(ThemeGroup.LEGAL_RESERVE)
        cover = _union(
            [
                geometry
                for group in (
                    ThemeGroup.NATIVE_VEGETATION,
                    ThemeGroup.CONSOLIDATED,
                    ThemeGroup.FALLOW,
                    ThemeGroup.WATER,
                )
                if (geometry := dissolved.get(group)) is not None
            ]
        )
        uncovered = perimeter if cover is None else polygonal_part(perimeter.difference(cover))
        assets = _union([geometry for geometry in (app, reserve) if geometry is not None])
        values = {
            AreaKey.PROPERTY: area_ha,
            AreaKey.NATIVE_VEGETATION: _hectares(vegetation),
            AreaKey.CONSOLIDATED: _hectares(dissolved.get(ThemeGroup.CONSOLIDATED)),
            AreaKey.FALLOW: _hectares(dissolved.get(ThemeGroup.FALLOW)),
            AreaKey.NO_COVER: _hectares(uncovered),
            AreaKey.APP: _hectares(app),
            AreaKey.APP_NATIVE: _hectares(_cut(app, vegetation)),
            AreaKey.APP_TO_RESTORE: _hectares(dissolved.get(ThemeGroup.APP_TO_RESTORE)),
            AreaKey.LEGAL_RESERVE: _hectares(reserve),
            AreaKey.LEGAL_RESERVE_NATIVE: _hectares(_cut(reserve, vegetation)),
            AreaKey.ENVIRONMENTAL_ASSETS: _hectares(assets),
            AreaKey.RESTRICTED_USE: _hectares(dissolved.get(ThemeGroup.RESTRICTED_USE)),
            AreaKey.EASEMENT: _hectares(dissolved.get(ThemeGroup.EASEMENT)),
        }
        return tuple(
            AreaRow(key=key, area_ha=value, share=value / area_ha) for key, value in values.items()
        )

    @staticmethod
    def _themes(
        cut: Sequence[tuple[str, ThemeGroup, Polygonal]], themes: CarThemes
    ) -> tuple[ThemeArea, ...]:
        pieces: dict[tuple[str, ThemeGroup], list[BaseGeometry]] = defaultdict(list)
        for name, group, piece in cut:
            pieces[(name, group)].append(piece)
        declared: dict[tuple[str, ThemeGroup], list[float]] = defaultdict(list)
        for feature in themes.features:
            if feature.declared_ha is not None:
                declared[(feature.name, feature.group)].append(feature.declared_ha)
        rows = [
            ThemeArea(
                name=name,
                group=group,
                polygons=len(parts),
                area_ha=_hectares(_union(parts)),
                declared_ha=(
                    math.fsum(declared[(name, group)]) if declared.get((name, group)) else None
                ),
            )
            for (name, group), parts in pieces.items()
        ]
        rows.sort(key=lambda row: (GROUP_ORDER.index(row.group), -row.area_ha, row.name))
        return tuple(rows)

    def _legal_reserve(
        self,
        uf: str,
        geographic: Polygonal,
        utm: CRS,
        area_ha: float,
        dissolved: dict[ThemeGroup, Polygonal | None],
    ) -> tuple[LegalReserveResult, list[str], Provenance | None]:
        zones, warnings, source = self._zones(uf, geographic, utm, area_ha)
        requirement = legal_reserve_requirement(
            ReserveZone(row.area_ha, row.in_legal_amazon, row.typology) for row in zones
        )
        reserve = dissolved.get(ThemeGroup.LEGAL_RESERVE)
        existing_ha = _hectares(reserve)
        balance = requirement.balance(existing_ha)
        return (
            LegalReserveResult(
                zones=tuple(zones),
                base_area_ha=area_ha,
                required_ha=requirement.required_ha,
                effective_fraction=min(requirement.effective_fraction, 1.0),
                existing_ha=existing_ha,
                existing_native_ha=_hectares(
                    _cut(reserve, dissolved.get(ThemeGroup.NATIVE_VEGETATION))
                ),
                balance_ha=balance.balance_ha,
                status=balance.status,
            ),
            warnings,
            source,
        )

    def _zones(
        self, uf: str, geographic: Polygonal, utm: CRS, area_ha: float
    ) -> tuple[list[ReserveZoneRow], list[str], Provenance | None]:
        """Parts of the property by biome and Legal Amazon, covering its whole area."""
        features = self._biomes.features(BIOME_LIMITS, geographic, label=uf)
        source = BIOMES.source.provenance(datetime.now(UTC)) if features else None
        warnings: list[str] = []
        parts: list[tuple[Biome, Polygonal, bool, float]] = []
        unknown = 0.0
        for feature, piece in zip(
            features, clip_to([f.geometry for f in features], geographic), strict=True
        ):
            polygonal = polygonal_part(piece)
            if polygonal is None:
                continue
            name = feature.text(BIOME_FIELD) or ""
            try:
                biome = Biome.from_name(name)
            except LegalRuleError:
                unknown += _hectares(project_all([polygonal], utm)[0])
                continue
            for part, inside in _legal_amazon_parts(uf, polygonal):
                parts.append((biome, part, inside, _hectares(project_all([part], utm)[0])))
        covered = math.fsum(area for *_, area in parts)
        if not parts:
            inside = uf in LEGAL_AMAZON_FULL_STATES or uf == LEGAL_AMAZON_PARTIAL_STATE
            warnings.append(
                "The IBGE biome map does not cover the property: "
                + (
                    "the Legal Reserve share of forest (80%) was assumed"
                    if inside
                    else "the share outside the Legal Amazon (20%) was used"
                )
            )
            typology = Typology.FOREST if inside else None
            return [self._row(None, inside, typology, area_ha)], warnings, source
        if covered < MIN_BIOME_COVER * area_ha or unknown > 0:
            warnings.append(
                f"The IBGE biome map covers {covered / area_ha:.1%} of the property; "
                "the rest takes the rule of its largest part"
            )
        rest = area_ha - covered
        largest = max(range(len(parts)), key=lambda index: parts[index][3])
        rows = []
        for index, (biome, _, inside, area) in enumerate(parts):
            extra = rest if index == largest else 0.0
            typology = typology_from_biome(biome) if inside else None
            rows.append(self._row(biome.value, inside, typology, max(area + extra, 0.0)))
        return rows, warnings, source

    @staticmethod
    def _row(
        biome: str | None, inside: bool, typology: Typology | None, area_ha: float
    ) -> ReserveZoneRow:
        zone = ReserveZone(area_ha, inside, typology)
        return ReserveZoneRow(
            biome=biome,
            in_legal_amazon=inside,
            typology=typology,
            area_ha=area_ha,
            fraction=zone.fraction,
            required_ha=zone.required_ha,
        )
