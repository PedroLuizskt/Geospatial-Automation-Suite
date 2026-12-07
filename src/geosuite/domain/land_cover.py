"""Results of a land use and land cover analysis over several years.

A :class:`LandCoverResult` holds, for one area of interest, the area of every
class in every requested year and, when asked, the area that changed from each
class to each other between the first and the last year. It serializes to the
JSON written next to the report, and it is what the report pages are drawn
from.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Final, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from geosuite.domain.datasets import ClassLegend
from geosuite.domain.provenance import Provenance
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.territory import TerritorialUnit

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")

MIN_MAPPED_SHARE: Final = 0.995
"""Below this share of the region with a class, a year is reported as poorly mapped."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class TransitionArea(BaseModel):
    """Area that was class ``from_id`` in one year and class ``to_id`` in another.

    Attributes:
        from_id: Class in the first year.
        to_id: Class in the last year.
        area_ha: Area in hectares.
    """

    model_config = _FROZEN

    from_id: int
    to_id: int
    area_ha: float = Field(ge=0, allow_inf_nan=False)

    @property
    def changed(self) -> bool:
        """Whether the class changed (``False`` for persistence)."""
        return self.from_id != self.to_id


class LandCoverResult(BaseModel):
    """Land cover of one area of interest in several years.

    Attributes:
        unit: The territorial unit analysed.
        dataset: Catalog key of the edition read, e.g. ``"mapbiomas-brazil-lulc-c11"``.
        edition: Human-readable edition, e.g. ``"Coleção 11"``.
        years: Years analysed, ascending.
        tables: Area per class, one table per year.
        transitions: Changes between ``transition_years`` (persistence included).
        transition_years: First and last year of the transitions, when computed.
        region_area_ha: Geodesic area of the area of interest.
        provenance: Boundary and land cover sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: TerritorialUnit
    dataset: str = Field(min_length=1)
    edition: str = Field(min_length=1)
    years: tuple[int, ...] = Field(min_length=1)
    tables: dict[int, ClassAreaTable]
    transitions: tuple[TransitionArea, ...] = ()
    transition_years: tuple[int, int] | None = None
    region_area_ha: float = Field(gt=0, allow_inf_nan=False)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if list(self.years) != sorted(set(self.years)):
            raise ValueError("years must be ascending and unique")
        if set(self.tables) != set(self.years):
            raise ValueError("tables must have exactly one entry per year")
        if self.transitions and self.transition_years is None:
            raise ValueError("transitions need transition_years")
        return self

    def table(self, year: int) -> ClassAreaTable:
        """Areas per class in ``year``.

        Raises:
            KeyError: If the year was not analysed.
        """
        return self.tables[year]

    def area_ha(self, year: int, class_id: int) -> float:
        """Area of a class in a year, 0 when absent."""
        return next(
            (row.area_ha for row in self.tables[year].rows if row.class_id == class_id), 0.0
        )

    def class_ids(self) -> list[int]:
        """Every class present in any year, largest in the last year first."""
        present = {row.class_id for table in self.tables.values() for row in table.rows}
        last = self.years[-1]
        return sorted(present, key=lambda class_id: (-self.area_ha(last, class_id), class_id))

    def series(self, class_id: int) -> dict[int, float]:
        """Area of a class in every year, in hectares."""
        return {year: self.area_ha(year, class_id) for year in self.years}

    def mapped_area_ha(self, year: int) -> float:
        """Area with a class in ``year`` (the rest of the region is not mapped)."""
        return self.tables[year].total_area_ha

    def mapped_share(self, year: int) -> float:
        """Fraction of the region with a class in ``year`` (pixel edges can push it past 1)."""
        return self.mapped_area_ha(year) / self.region_area_ha

    def poorly_mapped_years(self, min_share: float = MIN_MAPPED_SHARE) -> list[int]:
        """Years in which less than ``min_share`` of the region has a class."""
        return [year for year in self.years if self.mapped_share(year) < min_share]

    def unknown_classes(self, legend: ClassLegend) -> list[int]:
        """Class values found in any year that ``legend`` does not describe, ascending."""
        found = {row.class_id for table in self.tables.values() for row in table.rows}
        return sorted(class_id for class_id in found if class_id not in legend)

    def group_areas(self, year: int, legend: ClassLegend) -> dict[int, float]:
        """Area per level-1 group in ``year``; classes outside the legend are left out."""
        totals: dict[int, float] = {group.id: 0.0 for group in legend.groups}
        for row in self.tables[year].rows:
            group = legend.group_of(row.class_id)
            if group is not None:
                totals[group.id] += row.area_ha
        return totals

    def group_share(self, year: int, legend: ClassLegend, groups: frozenset[int]) -> float:
        """Share of the mapped area held by ``groups`` in ``year`` (0 when nothing is mapped)."""
        mapped = self.mapped_area_ha(year)
        if mapped <= 0:
            return 0.0
        areas = self.group_areas(year, legend)
        return math.fsum(areas[group] for group in groups if group in areas) / mapped

    def changes(self, limit: int | None = None) -> list[TransitionArea]:
        """Transitions where the class changed, largest first (at most ``limit``)."""
        changed = sorted(
            (item for item in self.transitions if item.changed),
            key=lambda item: (-item.area_ha, item.from_id, item.to_id),
        )
        return changed[:limit] if limit is not None else changed

    def changed_area_ha(self) -> float:
        """Total area that changed class between the transition years."""
        return math.fsum(item.area_ha for item in self.transitions if item.changed)
