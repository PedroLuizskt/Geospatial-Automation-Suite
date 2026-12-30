"""What the characterization of one CAR property measured.

:class:`CarPropertyResult` is the general table of areas of v1 ("Quadro Geral
de Áreas"), the detail of every declared theme and the Legal Reserve balance,
all measured in the SIRGAS 2000 / UTM zone of the property, the convention of
the SICAR (so the measured area of the property equals its declared area).

The Legal Reserve requirement is weighted by area (Lei 12.651/2012, art. 12,
paragraph 2): each part of the property under one biome, inside or outside
the Legal Amazon, keeps its own share, which fixes the v1 shortcut of one
share picked for the whole property.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from geosuite.core.forest_code import ReserveStatus, Typology
from geosuite.domain.car import CarKind, CarSource, CarStatus, SizeClass, ThemeGroup, Words
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import RuralProperty

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AreaKey(StrEnum):
    """Rows of the general table of areas of a property."""

    PROPERTY = "property"
    NATIVE_VEGETATION = "native_vegetation"
    CONSOLIDATED = "consolidated"
    FALLOW = "fallow"
    NO_COVER = "no_cover"
    APP = "app"
    APP_NATIVE = "app_native"
    APP_TO_RESTORE = "app_to_restore"
    LEGAL_RESERVE = "legal_reserve"
    LEGAL_RESERVE_NATIVE = "legal_reserve_native"
    ENVIRONMENTAL_ASSETS = "environmental_assets"
    RESTRICTED_USE = "restricted_use"
    EASEMENT = "easement"

    @property
    def words(self) -> Words:
        """Name of the row, e.g. ``("Reserva Legal (RL)", "Legal Reserve (RL)")``."""
        return _AREA_WORDS[self]

    @property
    def group(self) -> ThemeGroup | None:
        """The theme group drawn with this row's color, ``None`` for derived rows."""
        return _AREA_GROUPS.get(self)


_AREA_WORDS: Final[dict[AreaKey, Words]] = {
    AreaKey.PROPERTY: ("Área do imóvel", "Property area"),
    AreaKey.NATIVE_VEGETATION: ThemeGroup.NATIVE_VEGETATION.words,
    AreaKey.CONSOLIDATED: ThemeGroup.CONSOLIDATED.words,
    AreaKey.FALLOW: ThemeGroup.FALLOW.words,
    AreaKey.NO_COVER: ("Sem cobertura do solo declarada", "No land cover declared"),
    AreaKey.APP: ThemeGroup.APP.words,
    AreaKey.APP_NATIVE: ("APP com vegetação nativa", "APP with native vegetation"),
    AreaKey.APP_TO_RESTORE: ThemeGroup.APP_TO_RESTORE.words,
    AreaKey.LEGAL_RESERVE: ThemeGroup.LEGAL_RESERVE.words,
    AreaKey.LEGAL_RESERVE_NATIVE: ("RL com vegetação nativa", "RL with native vegetation"),
    AreaKey.ENVIRONMENTAL_ASSETS: (
        "Ativos ambientais (APP + RL, sem sobreposição)",
        "Environmental assets (APP + RL, no overlap)",
    ),
    AreaKey.RESTRICTED_USE: ThemeGroup.RESTRICTED_USE.words,
    AreaKey.EASEMENT: ThemeGroup.EASEMENT.words,
}
_AREA_GROUPS: Final[dict[AreaKey, ThemeGroup]] = {
    key: ThemeGroup(key.value) for key in AreaKey if key.value in set(ThemeGroup)
}


class AreaRow(BaseModel):
    """One row of the general table: an area and its share of the property.

    Attributes:
        key: What the row measures.
        area_ha: Area in the UTM zone of the property.
        share: Fraction of the property area.
    """

    model_config = _FROZEN

    key: AreaKey
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    share: float = Field(ge=0, allow_inf_nan=False)


class ThemeArea(BaseModel):
    """A declared theme of the property, measured.

    Attributes:
        name: SICAR theme name.
        group: What the theme means.
        polygons: How many polygons it has.
        area_ha: Area of their union, cut to the perimeter.
        declared_ha: Sum of the areas declared for its polygons, when the source has them.
    """

    model_config = _FROZEN

    name: str = Field(min_length=1)
    group: ThemeGroup
    polygons: int = Field(ge=1)
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    declared_ha: float | None = Field(default=None, ge=0, allow_inf_nan=False)


class ReserveZoneRow(BaseModel):
    """A part of the property with one Legal Reserve rule.

    Attributes:
        biome: IBGE biome of the part (``None`` when the biome map does not cover it).
        in_legal_amazon: Whether the part lies inside the Legal Amazon.
        typology: Formation used for the share inside the Legal Amazon.
        area_ha: Area of the part.
        fraction: Minimum Legal Reserve share of the part.
        required_ha: Legal Reserve the part requires.
    """

    model_config = _FROZEN

    biome: str | None = None
    in_legal_amazon: bool
    typology: Typology | None = None
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    fraction: float = Field(ge=0, le=1)
    required_ha: float = Field(ge=0, allow_inf_nan=False)


class LegalReserveResult(BaseModel):
    """Legal Reserve required (art. 12, weighted by area) against the declared one.

    Attributes:
        zones: Parts of the property, each with its share.
        base_area_ha: Area the shares apply to (the property area).
        required_ha: Minimum Legal Reserve, summed zone by zone.
        effective_fraction: ``required_ha / base_area_ha``.
        existing_ha: Legal Reserve declared (proposed, registered or approved), measured.
        existing_native_ha: The part of it with native vegetation declared.
        balance_ha: ``existing_ha - required_ha`` (negative is a deficit).
        status: Surplus, compliant or deficit.
    """

    model_config = _FROZEN

    zones: tuple[ReserveZoneRow, ...]
    base_area_ha: float = Field(gt=0, allow_inf_nan=False)
    required_ha: float = Field(ge=0, allow_inf_nan=False)
    effective_fraction: float = Field(ge=0, le=1)
    existing_ha: float = Field(ge=0, allow_inf_nan=False)
    existing_native_ha: float = Field(ge=0, allow_inf_nan=False)
    balance_ha: float = Field(allow_inf_nan=False)
    status: ReserveStatus


class CarRegistry(BaseModel):
    """The registry attributes of the property, as the source gave them.

    Attributes:
        status: Registration status.
        kind: Type of registration.
        condition: Stage of the analysis by the state agency.
        declared_area_ha: Area declared in the registry.
        fiscal_modules: Size in fiscal modules.
        size_class: Size class (Lei 8.629/1993, art. 4).
        municipality: Municipality of registration.
        municipality_code: Its IBGE geocode.
        created_on: Date of registration.
        updated_on: Date of the last change.
        source: Kind of source of the perimeter.
    """

    model_config = _FROZEN

    status: CarStatus | None = None
    kind: CarKind | None = None
    condition: str | None = None
    declared_area_ha: float | None = None
    fiscal_modules: float | None = None
    size_class: SizeClass | None = None
    municipality: str | None = None
    municipality_code: str | None = None
    created_on: date | None = None
    updated_on: date | None = None
    source: CarSource


class CarPropertyResult(BaseModel):
    """The characterization of one CAR property.

    Attributes:
        unit: The property.
        registry: Its registry attributes.
        area_ha: Area of the perimeter in ``crs``.
        crs: SIRGAS 2000 / UTM zone where every area was measured.
        areas: The general table, one row per :class:`AreaKey`, in that order.
        themes: Every declared theme, by group and then by area.
        legal_reserve: The Legal Reserve balance.
        themes_source: Kind of source of the themes.
        provenance: Perimeter, themes and biome sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: RuralProperty
    registry: CarRegistry
    area_ha: float = Field(gt=0, allow_inf_nan=False)
    crs: str = Field(min_length=1)
    areas: tuple[AreaRow, ...]
    themes: tuple[ThemeArea, ...] = ()
    legal_reserve: LegalReserveResult
    themes_source: CarSource
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    def area(self, key: AreaKey) -> AreaRow:
        """The row of ``key`` in the general table.

        Raises:
            KeyError: If the table has no such row.
        """
        for row in self.areas:
            if row.key is key:
                return row
        raise KeyError(key)

    def themes_of(self, group: ThemeGroup) -> tuple[ThemeArea, ...]:
        """The declared themes of one group."""
        return tuple(theme for theme in self.themes if theme.group is group)
