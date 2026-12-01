"""Typed analysis results: class-area tables, zonal statistics and their envelope.

Analyses return these models instead of loose DataFrames, so rendering and
exporting (PDF, JSON, CSV) work on one validated structure.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from geosuite.domain.provenance import Provenance

_FROZEN = ConfigDict(frozen=True, extra="forbid")


class ClassArea(BaseModel):
    """Area of one thematic class inside an area of interest.

    Attributes:
        class_id: Numeric code of the class in its legend (e.g. MapBiomas 15).
        label: Human-readable class name.
        area_ha: Area in hectares.
        color: Display color as ``#RRGGBB``, when the legend defines one.
    """

    model_config = _FROZEN

    class_id: int
    label: str = Field(min_length=1)
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")


class ClassAreaTable(BaseModel):
    """Areas per class for one theme and one moment (e.g. land cover in 2024).

    Attributes:
        title: What the table measures, e.g. ``"Land cover 2024"``.
        rows: One row per class, with unique ``class_id`` values.
    """

    model_config = _FROZEN

    title: str = Field(min_length=1)
    rows: tuple[ClassArea, ...]

    @model_validator(mode="after")
    def _unique_classes(self) -> Self:
        ids = [row.class_id for row in self.rows]
        duplicated = sorted({i for i in ids if ids.count(i) > 1})
        if duplicated:
            raise ValueError(f"Duplicated class_id values: {duplicated}")
        return self

    @property
    def total_area_ha(self) -> float:
        """Sum of the areas of every class."""
        return math.fsum(row.area_ha for row in self.rows)

    def fraction(self, class_id: int) -> float:
        """Share of the total area held by ``class_id`` (0 when the table is empty).

        Raises:
            KeyError: If the class is not in the table.
        """
        row = next((r for r in self.rows if r.class_id == class_id), None)
        if row is None:
            raise KeyError(class_id)
        total = self.total_area_ha
        return row.area_ha / total if total > 0 else 0.0

    def sorted_by_area(self) -> ClassAreaTable:
        """Return a copy with the largest classes first (ties by ``class_id``)."""
        rows = sorted(self.rows, key=lambda r: (-r.area_ha, r.class_id))
        return self.model_copy(update={"rows": tuple(rows)})

    @classmethod
    def from_areas(
        cls,
        title: str,
        areas_m2: Mapping[int, float],
        labels: Mapping[int, str],
        colors: Mapping[int, str] | None = None,
    ) -> ClassAreaTable:
        """Build a table from class areas in square meters (e.g. an Earth Engine histogram).

        Args:
            title: Table title.
            areas_m2: Area per class id, in square meters.
            labels: Name of each class id. Classes missing here are labeled
                ``"Class <id>"`` instead of being dropped.
            colors: Optional ``#RRGGBB`` color per class id.

        Returns:
            The table, ordered by class id.
        """
        colors = colors or {}
        rows = tuple(
            ClassArea(
                class_id=class_id,
                label=labels.get(class_id, f"Class {class_id}"),
                area_ha=area / 10_000.0,
                color=colors.get(class_id),
            )
            for class_id, area in sorted(areas_m2.items())
        )
        return cls(title=title, rows=rows)


class ZonalStats(BaseModel):
    """Summary statistics of a continuous variable inside an area of interest.

    Attributes:
        variable: What was measured, e.g. ``"slope"``.
        unit: Unit of the values, e.g. ``"%"`` or ``"mm/year"``.
        count: Number of valid pixels or samples.
        minimum: Smallest value.
        p25: First quartile.
        median: Median.
        p75: Third quartile.
        maximum: Largest value.
        mean: Arithmetic mean.
        std: Standard deviation.
    """

    model_config = _FROZEN

    variable: str = Field(min_length=1)
    unit: str
    count: int = Field(ge=1)
    minimum: float = Field(allow_inf_nan=False)
    p25: float = Field(allow_inf_nan=False)
    median: float = Field(allow_inf_nan=False)
    p75: float = Field(allow_inf_nan=False)
    maximum: float = Field(allow_inf_nan=False)
    mean: float = Field(allow_inf_nan=False)
    std: float = Field(ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.minimum <= self.p25 <= self.median <= self.p75 <= self.maximum:
            raise ValueError("Expected minimum <= p25 <= median <= p75 <= maximum")
        if not self.minimum <= self.mean <= self.maximum:
            raise ValueError("Expected minimum <= mean <= maximum")
        return self


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AnalysisResult(BaseModel):
    """Everything one analysis produced for one area of interest.

    Attributes:
        analysis: Registry key of the analysis, e.g. ``"land_cover"``.
        unit_label: Display label of the territorial unit analysed.
        tables: Class-area tables keyed by a short name (e.g. ``"1985"``).
        stats: Zonal statistics keyed by variable.
        provenance: Every dataset read, in the order it was used.
        warnings: Caveats to print in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    analysis: str = Field(min_length=1)
    unit_label: str = Field(min_length=1)
    tables: dict[str, ClassAreaTable] = Field(default_factory=dict)
    stats: dict[str, ZonalStats] = Field(default_factory=dict)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)
