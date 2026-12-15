"""Statistics of continuous rasters, computed from area histograms and sums per band.

Earth Engine never ships the pixels of a statistic to the client. For a
continuous image (slope, rainfall, soil carbon...) it returns, instead, the
area of the region that falls in each value bin of a fixed :class:`Binning`:
an :class:`AreaHistogram`. Every number of a report follows from it:

* the area of each map class (the class breaks are bin edges, so the class
  areas are exact sums of bins);
* quantiles (median, P10, P90...), interpolated inside the bin, so they are
  exact to a fraction of the bin width;
* mean, standard deviation, minimum and maximum, to the bin width.

All of them weight each pixel by its true area on the ellipsoid, which a
sample of pixels in a geographic grid does not. Histograms of parts of a
region simply add up, so a state cut into many requests gives the same
histogram as one request would.

Where an exact sum matters (total soil carbon stock, number of people), a
:class:`BandIntegral` carries the area with data and the integral of the
value over it, per band of an image.

Example:
    >>> binning = Binning(origin=0.0, width=1.0, count=10)
    >>> histogram = AreaHistogram(binning=binning, areas_m2={1: 1.0, 2: 1.0, 3: 2.0})
    >>> histogram.quantile(0.5), round(histogram.mean(), 2)
    (2.0, 1.75)
    >>> histogram.class_areas((2.0,))
    {1: 2.0, 2: 2.0}
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")

MAX_BINS: Final = 100_000
EDGE_TOLERANCE: Final = 1e-9
"""Relative tolerance when checking that a class break falls on a bin edge."""
M2_PER_HA: Final = 10_000.0
QUANTILES: Final = (0.10, 0.25, 0.50, 0.75, 0.90)
MONTHS: Final = 12


class Binning(BaseModel):
    """Equal-width bins of a continuous value, numbered from 1.

    Bin ``i`` covers ``[origin + (i - 1) * width, origin + i * width)``.
    Values below the first bin count in bin 1 and values above the last in bin
    ``count`` (Earth Engine clamps them the same way), so ``origin`` should be
    the physical minimum of the variable and the last bin is open-ended.

    Attributes:
        origin: Lower edge of bin 1.
        width: Width of every bin.
        count: Number of bins.
    """

    model_config = _FROZEN

    origin: float = Field(allow_inf_nan=False)
    width: float = Field(gt=0, allow_inf_nan=False)
    count: int = Field(ge=1, le=MAX_BINS)

    @property
    def top(self) -> float:
        """Upper edge of the last bin."""
        return self.origin + self.width * self.count

    def lower(self, index: int) -> float:
        """Lower edge of bin ``index``."""
        return self.origin + (index - 1) * self.width

    def upper(self, index: int) -> float:
        """Upper edge of bin ``index``."""
        return self.origin + index * self.width

    def center(self, index: int) -> float:
        """Middle of bin ``index``."""
        return self.origin + (index - 0.5) * self.width

    def bin_of(self, value: float) -> int:
        """Bin of ``value``, clamped to ``1..count`` (the server-side rule).

        Example:
            >>> (
            ...     Binning(origin=0.0, width=0.5, count=4).bin_of(1.2),
            ...     Binning(origin=0.0, width=0.5, count=4).bin_of(9.0),
            ... )
            (3, 4)
        """
        index = math.floor((value - self.origin) / self.width) + 1
        return min(max(index, 1), self.count)

    def edge_index(self, value: float) -> int | None:
        """Number of bins below ``value`` when it falls on a bin edge, ``None`` otherwise."""
        steps = (value - self.origin) / self.width
        nearest = round(steps)
        if abs(steps - nearest) > EDGE_TOLERANCE * max(1.0, abs(steps)):
            return None
        return nearest

    def check_breaks(self, breaks: Sequence[float]) -> None:
        """Make sure class ``breaks`` fall on bin edges strictly inside the bins.

        Raises:
            ValueError: If a break is not an edge, or lies on or outside the
                first or last edge (its classes could not be told apart).
        """
        for value in breaks:
            index = self.edge_index(value)
            if index is None or not 0 < index < self.count:
                raise ValueError(
                    f"Class break {value} is not an inner edge of bins of {self.width} "
                    f"from {self.origin} to {self.top}"
                )


class AreaHistogram(BaseModel):
    """Area of a region in each value bin of a continuous raster.

    Attributes:
        binning: The bins.
        areas_m2: Area per bin (``1..count``), in square meters; empty bins may be missing.
    """

    model_config = _FROZEN

    binning: Binning
    areas_m2: dict[int, float]

    @field_validator("areas_m2")
    @classmethod
    def _non_negative(cls, areas: dict[int, float]) -> dict[int, float]:
        negative = sorted(index for index, area in areas.items() if not area >= 0)
        if negative:
            raise ValueError(f"Bin areas must be non-negative numbers: bins {negative}")
        return {index: area for index, area in sorted(areas.items()) if area > 0}

    @model_validator(mode="after")
    def _bins_in_range(self) -> Self:
        outside = sorted(i for i in self.areas_m2 if not 1 <= i <= self.binning.count)
        if outside:
            raise ValueError(f"Bins outside 1..{self.binning.count}: {outside}")
        return self

    @property
    def total_m2(self) -> float:
        """Area with a value."""
        return math.fsum(self.areas_m2.values())

    @property
    def is_empty(self) -> bool:
        """Whether no part of the region has a value."""
        return not self.areas_m2

    @property
    def open_top(self) -> bool:
        """Whether part of the area is in the last, open-ended bin (the maximum is a floor)."""
        return self.binning.count in self.areas_m2

    def _require_values(self) -> None:
        if self.is_empty:
            raise ValueError("The histogram is empty: no part of the region has a value")

    def quantile(self, q: float) -> float:
        """Value below which a fraction ``q`` of the area lies, interpolated inside its bin.

        Raises:
            ValueError: If ``q`` is outside 0-1 or the histogram is empty.
        """
        if not 0.0 <= q <= 1.0:
            raise ValueError(f"Quantile {q} is outside 0-1")
        self._require_values()
        target = q * self.total_m2
        below = 0.0
        last = 0
        for index, area in self.areas_m2.items():
            last = index
            if below + area >= target:
                fraction = min(max((target - below) / area, 0.0), 1.0)
                value = self.binning.lower(index) + fraction * self.binning.width
                return min(value, self.binning.upper(index))
            below += area
        return self.binning.upper(last)  # rounding left a sliver above the last bin

    def mean(self) -> float:
        """Area-weighted mean of the bin centers."""
        self._require_values()
        weighted = math.fsum(self.binning.center(i) * a for i, a in self.areas_m2.items())
        return weighted / self.total_m2

    def std(self) -> float:
        """Area-weighted standard deviation of the bin centers."""
        mean = self.mean()
        spread = math.fsum(
            (self.binning.center(i) - mean) ** 2 * a for i, a in self.areas_m2.items()
        )
        return math.sqrt(spread / self.total_m2)

    def minimum(self) -> float:
        """Lower edge of the first bin with area."""
        self._require_values()
        return self.binning.lower(min(self.areas_m2))

    def maximum(self) -> float:
        """Upper edge of the last bin with area (a floor when :attr:`open_top`)."""
        self._require_values()
        return self.binning.upper(max(self.areas_m2))

    def class_areas(self, breaks: Sequence[float]) -> dict[int, float]:
        """Area of each class cut by ``breaks``: class 1 below the first, then one per gap.

        Classes are numbered ``1..len(breaks) + 1`` like Earth Engine numbers
        them (one plus the number of breaks below the value); empty classes
        are left out.

        Raises:
            ValueError: If a break is not a bin edge (see :meth:`Binning.check_breaks`).
        """
        self.binning.check_breaks(breaks)
        edges = [self.binning.edge_index(value) or 0 for value in breaks]
        areas: dict[int, float] = {}
        for index, area in self.areas_m2.items():
            klass = 1 + sum(1 for edge in edges if index > edge)
            areas[klass] = areas.get(klass, 0.0) + area
        return dict(sorted(areas.items()))

    def merged(self, other: AreaHistogram) -> AreaHistogram:
        """Histogram of the union of two disjoint regions (same binning).

        Raises:
            ValueError: If the binnings differ.
        """
        if other.binning != self.binning:
            raise ValueError("Histograms with different bins cannot be merged")
        areas = dict(self.areas_m2)
        for index, area in other.areas_m2.items():
            areas[index] = areas.get(index, 0.0) + area
        return AreaHistogram(binning=self.binning, areas_m2=areas)


@dataclass(frozen=True, slots=True)
class BandIntegral:
    """Area with data and the integral of the value over it, for one band.

    Attributes:
        area_m2: Area where the band has a value, in square meters.
        integral: Sum of value times pixel area (value · m²).
    """

    area_m2: float
    integral: float

    @property
    def mean(self) -> float | None:
        """Area-weighted mean value, ``None`` without data."""
        return self.integral / self.area_m2 if self.area_m2 > 0 else None

    @property
    def per_hectare_total(self) -> float:
        """Total of a per-hectare quantity (t/ha, people/ha) over the area: value · ha."""
        return self.integral / M2_PER_HA


class VariableSummary(BaseModel):
    """Distribution of a continuous variable over the region, printed in reports.

    Attributes:
        variable: Key of the variable (``"slope"``).
        unit: Unit of the values (``"%"``).
        area_ha: Area with a value.
        mean: Area-weighted mean (exact when a sum per band was measured).
        std: Area-weighted standard deviation (to the bin width).
        minimum: Smallest value, to the bin width.
        p10: 10th percentile.
        p25: First quartile.
        median: Median.
        p75: Third quartile.
        p90: 90th percentile.
        maximum: Largest value, to the bin width (a floor when ``open_top``).
        open_top: Whether values reach the open-ended last bin.
        bin_width: Width of the bins the values were grouped in.
        total: Integral of a per-hectare variable over the region (t, people), if measured.
    """

    model_config = _FROZEN

    variable: str = Field(min_length=1)
    unit: str
    area_ha: float = Field(ge=0, allow_inf_nan=False)
    mean: float = Field(allow_inf_nan=False)
    std: float = Field(ge=0, allow_inf_nan=False)
    minimum: float = Field(allow_inf_nan=False)
    p10: float = Field(allow_inf_nan=False)
    p25: float = Field(allow_inf_nan=False)
    median: float = Field(allow_inf_nan=False)
    p75: float = Field(allow_inf_nan=False)
    p90: float = Field(allow_inf_nan=False)
    maximum: float = Field(allow_inf_nan=False)
    open_top: bool = False
    bin_width: float = Field(gt=0)
    total: float | None = Field(default=None, allow_inf_nan=False)

    @classmethod
    def from_histogram(
        cls,
        variable: str,
        unit: str,
        histogram: AreaHistogram,
        integral: BandIntegral | None = None,
    ) -> VariableSummary:
        """Summarize a histogram; ``integral`` makes the mean exact and adds the total.

        Raises:
            ValueError: If the histogram is empty.
        """
        p10, p25, median, p75, p90 = (histogram.quantile(q) for q in QUANTILES)
        mean = histogram.mean()
        total: float | None = None
        if integral is not None:
            exact = integral.mean
            mean = mean if exact is None else exact
            total = integral.per_hectare_total
        minimum, maximum = histogram.minimum(), histogram.maximum()
        return cls(
            variable=variable,
            unit=unit,
            area_ha=histogram.total_m2 / M2_PER_HA,
            mean=min(max(mean, minimum), maximum),
            std=histogram.std(),
            minimum=minimum,
            p10=p10,
            p25=p25,
            median=median,
            p75=p75,
            p90=p90,
            maximum=maximum,
            open_top=histogram.open_top,
            bin_width=histogram.binning.width,
            total=total,
        )


class SceneCount(BaseModel):
    """Satellite scenes over a region in one month, and how many are mostly clear.

    Attributes:
        month: Month (1-12).
        scenes: Scenes that touch the region.
        clear: Scenes under the cloud threshold.
    """

    model_config = _FROZEN

    month: int = Field(ge=1, le=MONTHS)
    scenes: int = Field(ge=0)
    clear: int = Field(ge=0)

    @model_validator(mode="after")
    def _clear_within_scenes(self) -> Self:
        if self.clear > self.scenes:
            raise ValueError("clear scenes cannot outnumber the scenes")
        return self

    @property
    def clear_share(self) -> float:
        """Fraction of the scenes that are clear (0 without scenes)."""
        return self.clear / self.scenes if self.scenes else 0.0


def best_month(counts: Sequence[SceneCount]) -> int | None:
    """Month with the most clear scenes; ties go to the higher clear share, then the later month.

    Returns:
        The month, or ``None`` when no month has a clear scene.

    Example:
        >>> counts = [
        ...     SceneCount(month=7, scenes=12, clear=9),
        ...     SceneCount(month=8, scenes=10, clear=9),
        ... ]
        >>> best_month(counts)
        8
    """
    candidates = [count for count in counts if count.clear > 0]
    if not candidates:
        return None
    best = max(candidates, key=lambda count: (count.clear, count.clear_share, count.month))
    return best.month


def scene_counts(raw: Mapping[int, tuple[int, int]]) -> tuple[SceneCount, ...]:
    """Scene counts of every month (missing months count zero scenes)."""
    return tuple(
        SceneCount(month=month, scenes=raw.get(month, (0, 0))[0], clear=raw.get(month, (0, 0))[1])
        for month in range(1, MONTHS + 1)
    )
