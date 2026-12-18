"""What a vector theme measured over one territorial unit.

* :class:`VectorThemeResult`: the area of every class found (largest first)
  and, for themes with a second grouping, the area of each of its values;
* :class:`DrainageResult`: lengths, density, springs, lengths by Strahler
  order, by river and by domain.

Both serialize to the JSON written next to the report, and the report pages
are drawn from them.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from geosuite.domain.provenance import Provenance
from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.territory import TerritorialUnit

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")
HECTARES_PER_KM2: Final = 100.0


def _utc_now() -> datetime:
    return datetime.now(UTC)


class VectorThemeResult(BaseModel):
    """A polygon theme measured over one territorial unit.

    Attributes:
        unit: The territorial unit.
        theme: Catalog key of the theme.
        edition: Edition of the data read.
        scale: Denominator of the mapping scale.
        classes: Area of each class, ids from 1 in order of area.
        secondary: Area of each value of the second grouping, if the theme has one.
        features_read: Features the service returned for the unit's box.
        region_area_ha: Geodesic area of the unit.
        provenance: Boundary and theme sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: TerritorialUnit
    theme: str = Field(min_length=1)
    edition: str = Field(min_length=1)
    scale: int = Field(gt=0)
    classes: ClassAreaTable
    secondary: ClassAreaTable | None = None
    features_read: int = Field(ge=0)
    region_area_ha: float = Field(gt=0, allow_inf_nan=False)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    @property
    def mapped_area_ha(self) -> float:
        """Area with a class."""
        return self.classes.total_area_ha

    @property
    def mapped_share(self) -> float:
        """Fraction of the unit with a class."""
        return self.mapped_area_ha / self.region_area_ha

    def dominant(self) -> ClassArea | None:
        """The class with the largest area, ``None`` when nothing is mapped."""
        rows = self.classes.sorted_by_area().rows
        return rows[0] if rows else None


class OrderLength(BaseModel):
    """Length of the stretches of one Strahler order inside the unit.

    Attributes:
        order: Strahler order (0 when the stretch has none).
        length_km: Length inside the unit.
        stretches: Stretches with some length inside the unit.
    """

    model_config = _FROZEN

    order: int = Field(ge=0)
    length_km: float = Field(ge=0, allow_inf_nan=False)
    stretches: int = Field(ge=0)


class RiverLength(BaseModel):
    """Length of one named river inside the unit.

    Attributes:
        name: Name as the ANA writes it (``"Rio Paraibuna"``).
        length_km: Length inside the unit.
        order: Highest Strahler order of its stretches inside the unit.
    """

    model_config = _FROZEN

    name: str = Field(min_length=1)
    length_km: float = Field(ge=0, allow_inf_nan=False)
    order: int = Field(ge=0)


class DomainLength(BaseModel):
    """Length of the stretches of one domain (federal, state) inside the unit."""

    model_config = _FROZEN

    domain: str = Field(min_length=1)
    length_km: float = Field(ge=0, allow_inf_nan=False)


class DrainageResult(BaseModel):
    """The drainage network measured over one territorial unit.

    Attributes:
        unit: The territorial unit.
        theme: Catalog key of the theme.
        edition: Edition of the network read (``"BHO 2017 5k"``).
        network: ``"5k"`` or ``"50k"``.
        length_km: Length of every stretch inside the unit.
        springs: Springs inside the unit.
        stretches: Stretches with some length inside the unit.
        orders: Length by Strahler order, lowest first.
        rivers: Longest named rivers, longest first.
        domains: Length by domain, longest first.
        region_area_ha: Geodesic area of the unit.
        provenance: Boundary and network sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: TerritorialUnit
    theme: str = Field(min_length=1)
    edition: str = Field(min_length=1)
    network: str = Field(min_length=1)
    length_km: float = Field(ge=0, allow_inf_nan=False)
    springs: int = Field(ge=0)
    stretches: int = Field(ge=0)
    orders: tuple[OrderLength, ...] = ()
    rivers: tuple[RiverLength, ...] = ()
    domains: tuple[DomainLength, ...] = ()
    region_area_ha: float = Field(gt=0, allow_inf_nan=False)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    @property
    def area_km2(self) -> float:
        """Area of the unit in km²."""
        return self.region_area_ha / HECTARES_PER_KM2

    @property
    def density_km_per_km2(self) -> float:
        """Drainage density: length over area."""
        return self.length_km / self.area_km2

    @property
    def springs_per_km2(self) -> float:
        """Springs per km²."""
        return self.springs / self.area_km2

    @property
    def max_order(self) -> int:
        """Highest Strahler order inside the unit, 0 without stretches."""
        return max((item.order for item in self.orders if item.length_km > 0), default=0)

    def order_share(self, order: int) -> float:
        """Share of the length in ``order`` (0 when there is no length)."""
        length = math.fsum(item.length_km for item in self.orders if item.order == order)
        return length / self.length_km if self.length_km > 0 else 0.0
