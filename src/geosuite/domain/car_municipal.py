"""What the CAR dossier of a municipality measured.

v1 read a state CSV and a GeoPackage exported by hand and printed one table
page per 25 properties (107 pages for Buritizeiro/MG). :class:`CarMunicipalResult`
keeps what the dossier needs: counts and declared areas by status, type,
condition and size class, how much of the municipality the active properties
cover once their overlaps are counted once, and one row per property (written
as CSV and GeoPackage instead of table pages).
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from geosuite.domain.car import CarKind, CarSource, CarStatus, SizeClass
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class PropertyRow(BaseModel):
    """One registration of the municipality.

    Attributes:
        code: CAR code.
        status: Registration status.
        kind: Type of registration.
        condition: Stage of the analysis by the state agency.
        area_ha: Declared area (the measured one when the registry has none).
        measured_ha: Area of the perimeter in the CRS of the dossier.
        fiscal_modules: Size in fiscal modules.
        size_class: Size class (Lei 8.629/1993, art. 4).
        created_on: Date of registration.
        updated_on: Date of the last change.
        lon: Longitude of the centroid (SIRGAS 2000).
        lat: Latitude of the centroid (SIRGAS 2000).
    """

    model_config = _FROZEN

    code: str = Field(min_length=1)
    status: CarStatus | None = None
    kind: CarKind | None = None
    condition: str | None = None
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    measured_ha: float = Field(ge=0, allow_inf_nan=False)
    fiscal_modules: float | None = None
    size_class: SizeClass | None = None
    created_on: date | None = None
    updated_on: date | None = None
    lon: float
    lat: float


class GroupRow(BaseModel):
    """How many properties fall in one group and their declared area.

    Attributes:
        key: The group (a status, a type or a size class code, or a condition);
            ``None`` collects the properties without one.
        count: Number of properties.
        area_ha: Sum of their declared areas.
    """

    model_config = _FROZEN

    key: str | None = None
    count: int = Field(ge=0)
    area_ha: float = Field(ge=0, allow_inf_nan=False)


class CarMunicipalResult(BaseModel):
    """The CAR dossier of one municipality.

    Attributes:
        unit: The municipality.
        source: Kind of source of the perimeters.
        region_area_ha: Area of the municipality in ``crs``.
        crs: CRS where every area was measured (UTM of the municipality, or
            Brazil Albers when it is too wide for one zone).
        properties: Every registration, largest declared area first.
        by_status: Count and area by status, in the order of :class:`CarStatus`.
        by_kind: The same by type of registration.
        by_size: The same by size class, smallest first.
        by_condition: The same by condition, most frequent first.
        active_covered_ha: Area of the municipality inside active properties,
            overlaps counted once.
        active_overlap_ha: Area where active properties overlap one another.
        provenance: Boundary and perimeter sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: Municipality
    source: CarSource
    region_area_ha: float = Field(gt=0, allow_inf_nan=False)
    crs: str = Field(min_length=1)
    properties: tuple[PropertyRow, ...] = ()
    by_status: tuple[GroupRow, ...] = ()
    by_kind: tuple[GroupRow, ...] = ()
    by_size: tuple[GroupRow, ...] = ()
    by_condition: tuple[GroupRow, ...] = ()
    active_covered_ha: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    active_overlap_ha: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    @property
    def count(self) -> int:
        """Number of registrations."""
        return len(self.properties)

    @property
    def declared_area_ha(self) -> float:
        """Sum of the declared areas of every registration."""
        return math.fsum(row.area_ha for row in self.properties)

    def status_row(self, status: CarStatus) -> GroupRow:
        """Count and area of one status (zero when absent)."""
        for row in self.by_status:
            if row.key == status.value:
                return row
        return GroupRow(key=status.value, count=0, area_ha=0.0)

    @property
    def active_covered_share(self) -> float:
        """Fraction of the municipality inside active properties."""
        return self.active_covered_ha / self.region_area_ha
