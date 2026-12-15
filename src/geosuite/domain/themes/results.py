"""What a raster theme measured over one territorial unit.

A :class:`ThemeResult` holds the area of every map class and, for continuous
themes, the distribution of the variable (its area histogram and summary),
series per year or month, totals and, for satellite indices, the scenes
counted to choose the month. It serializes to the JSON written next to the
report, and the report pages are drawn from it.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from geosuite.domain.periods import Period
from geosuite.domain.provenance import Provenance
from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.statistics import AreaHistogram, SceneCount, VariableSummary
from geosuite.domain.territory import TerritorialUnit

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")

MIN_MAPPED_SHARE: Final = 0.995
"""Below this share of the unit with a class, a theme that should cover it reports the gap."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class SeriesPoint(BaseModel):
    """One value of a series.

    Attributes:
        label_pt: Label in Portuguese (``"jan"``, ``"2020"``).
        label_en: Label in English.
        mean: Area-weighted mean over the unit, ``None`` without data.
        total: Total over the unit, for per-hectare variables.
    """

    model_config = _FROZEN

    label_pt: str
    label_en: str
    mean: float | None = Field(default=None, allow_inf_nan=False)
    total: float | None = Field(default=None, allow_inf_nan=False)


class ThemeSeries(BaseModel):
    """A variable measured once per year or per month.

    Attributes:
        key: ``"annual"``, ``"monthly"``...
        title_pt: Title in Portuguese.
        title_en: Title in English.
        unit: Unit of the means.
        decimals: Decimals printed.
        total_unit_pt: Unit of the totals in Portuguese (``None`` without totals).
        total_unit_en: Unit of the totals in English.
        points: The values, in order.
    """

    model_config = _FROZEN

    key: str = Field(min_length=1)
    title_pt: str
    title_en: str
    unit: str
    decimals: int = Field(ge=0)
    total_unit_pt: str | None = None
    total_unit_en: str | None = None
    points: tuple[SeriesPoint, ...] = Field(min_length=1)

    def means(self) -> list[float]:
        """Means of the points that have one."""
        return [point.mean for point in self.points if point.mean is not None]


class ThemeTotal(BaseModel):
    """A total over the unit (people within 1 km of trees...).

    Attributes:
        key: Band the total was measured on.
        name_pt: Name in Portuguese.
        name_en: Name in English.
        value: The total.
        unit_pt: Unit in Portuguese.
        unit_en: Unit in English.
    """

    model_config = _FROZEN

    key: str = Field(min_length=1)
    name_pt: str
    name_en: str
    value: float = Field(allow_inf_nan=False)
    unit_pt: str
    unit_en: str


class ThemeResult(BaseModel):
    """A raster theme measured over one territorial unit.

    Attributes:
        unit: The territorial unit.
        theme: Catalog key of the theme.
        edition: Edition of the data read.
        period: Period measured (``None`` for themes without one).
        classes: Area of each map class (by class number).
        statistics: Distribution of the main variable first, then of the others.
        histogram: Area histogram of the main variable, for the distribution chart.
        series: Values per year or per month.
        totals: Totals over the unit.
        scenes: Satellite scenes counted per month.
        region_area_ha: Geodesic area of the unit.
        analysis_scale_m: Pixel size the statistics were computed at.
        provenance: Boundary and theme sources.
        warnings: Caveats printed in the report.
        created_at: When the analysis finished.
    """

    model_config = _FROZEN

    unit: TerritorialUnit
    theme: str = Field(min_length=1)
    edition: str = Field(min_length=1)
    period: Period | None = None
    classes: ClassAreaTable
    statistics: tuple[VariableSummary, ...] = ()
    histogram: AreaHistogram | None = None
    series: tuple[ThemeSeries, ...] = ()
    totals: tuple[ThemeTotal, ...] = ()
    scenes: tuple[SceneCount, ...] = ()
    region_area_ha: float = Field(gt=0, allow_inf_nan=False)
    analysis_scale_m: float = Field(gt=0, allow_inf_nan=False)
    provenance: tuple[Provenance, ...] = ()
    warnings: tuple[str, ...] = ()
    created_at: AwareDatetime = Field(default_factory=_utc_now)

    @property
    def mapped_area_ha(self) -> float:
        """Area with a class."""
        return self.classes.total_area_ha

    @property
    def mapped_share(self) -> float:
        """Fraction of the unit with a class (pixel edges can push it past 1)."""
        return self.mapped_area_ha / self.region_area_ha

    def area_ha(self, class_id: int) -> float:
        """Area of a class, 0 when absent."""
        return next((row.area_ha for row in self.classes.rows if row.class_id == class_id), 0.0)

    def dominant(self) -> ClassArea | None:
        """The class with the largest area, ``None`` when nothing is mapped."""
        rows = self.classes.sorted_by_area().rows
        return rows[0] if rows and rows[0].area_ha > 0 else None

    def statistic(self, variable: str) -> VariableSummary | None:
        """Summary of a variable, ``None`` when it was not measured."""
        return next((item for item in self.statistics if item.variable == variable), None)

    def series_of(self, key: str) -> ThemeSeries | None:
        """A series by key, ``None`` when it was not measured."""
        return next((item for item in self.series if item.key == key), None)
