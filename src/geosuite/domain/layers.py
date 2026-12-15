"""Earth Engine image recipes: what to compute, described as data.

Analyses never build ``ee.Image`` objects. They describe the image they need
with these small immutable models, and the Earth Engine adapter compiles the
description into server-side calls
(:mod:`geosuite.adapters.earthengine.layers`). Being plain data, a recipe:

* has a canonical JSON form (:meth:`key`), which is the cache key of every
  statistic computed on it;
* can be inspected and asserted in tests without Earth Engine;
* says how heavy it is (:attr:`cost`, pixel size) so large regions are split
  before a request is sent.

The recipes:

========================= =========================================================
:class:`AssetLayer`       bands of a stored image (or one image of a collection or
                          folder, or the mosaic of a collection)
:class:`SlopeLayer`       slope in percent of a digital elevation model
:class:`CompositeLayer`   an image collection reduced over years: mean or yearly
                          total, for the whole period, per year or per month
:class:`IndexLayer`       cloud-free median NDVI or EVI of Sentinel-2 in a window
:class:`ClassifiedLayer`  a continuous band cut into classes by breaks (1..n)
:class:`BinnedLayer`      a continuous band cut into equal bins (an area histogram)
========================= =========================================================

Example:
    >>> dem = AssetLayer(asset_id="NASA/NASADEM_HGT/001", select=("elevation",), native_scale_m=30)
    >>> slope = SlopeLayer(dem=dem)
    >>> classes = ClassifiedLayer(source=slope, breaks=(3, 8, 20, 45, 75))
    >>> classes.bands, classes.class_count, classes.scale_m
    (('class',), 6, 30.0)
"""

from __future__ import annotations

import json
import math
from datetime import date
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal, area_m2
from geosuite.domain.statistics import Binning

VALUE_BAND: Final = "value"
"""Name given to the band of an asset read without naming it (its first band)."""
CLASS_BAND: Final = "class"
BIN_BAND: Final = "bin"
SLOPE_BAND: Final = "slope"
PERIOD_BAND: Final = "period"
MONTHS: Final = 12
SENTINEL2_SR: Final = "COPERNICUS/S2_SR_HARMONIZED"
CLOUD_SCORE_PLUS: Final = "GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED"
SLOPE_COST: Final = 4.0
"""A slope reads a 3x3 window of the elevation model: heavier than a stored band."""
INDEX_COST: Final = 10.0
"""A median composite reads every clear scene of the window."""
MAX_COMPOSITE_PIXELS: Final = 60_000_000
"""A composite of a large region is summarized on about this many pixels at most."""
COARSE_STEP_M: Final = 10.0
"""Coarser analysis scales are rounded up to a multiple of this, so cache keys repeat."""

type Statistic = Literal["mean", "total"]
type Grouping = Literal["period", "year", "month"]
type SpectralIndex = Literal["ndvi", "evi"]


class _Recipe(BaseModel):
    """What every recipe offers: its bands, pixel size, weight and cache key."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    def key(self) -> str:
        """Canonical JSON of the recipe: equal recipes, equal keys."""
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    @property
    def bands(self) -> tuple[str, ...]:
        """Names of the bands of the compiled image, in order."""
        raise NotImplementedError

    @property
    def scale_m(self) -> float:
        """Native pixel size, in meters."""
        raise NotImplementedError

    @property
    def cost(self) -> float:
        """Work per pixel and band, relative to reading a stored band (1)."""
        raise NotImplementedError

    @property
    def coarsen(self) -> bool:
        """Whether statistics of large regions may be computed on coarser pixels.

        Only true for satellite composites, whose cost grows with every scene;
        stored and derived layers are always read at their native size.
        """
        return False


class AssetLayer(_Recipe):
    """Bands of a stored Earth Engine image.

    Attributes:
        asset_id: Image, image collection or folder.
        select: Bands to read; empty reads the first band (named ``value``).
        pick: Text that identifies one image of a collection or folder, or
            one band of a multi-band image (``"000_030"``); the adapter looks
            the asset up and picks the first match.
        mosaic: Read the mosaic of an image collection (tiled datasets).
        native_scale_m: Pixel size of the data, in meters.
        multiply: Scale factor applied to the values.
        add: Offset applied after the scale factor.
    """

    kind: Literal["asset"] = "asset"
    asset_id: str = Field(min_length=1)
    select: tuple[str, ...] = ()
    pick: str | None = Field(default=None, min_length=1)
    mosaic: bool = False
    native_scale_m: float = Field(gt=0)
    multiply: float = 1.0
    add: float = 0.0

    @model_validator(mode="after")
    def _one_way_to_choose(self) -> Self:
        if self.mosaic and self.pick is not None:
            raise ValueError("Choose an image with pick or read the mosaic, not both")
        if len(set(self.select)) != len(self.select):
            raise ValueError("Selected bands must be unique")
        return self

    @property
    def bands(self) -> tuple[str, ...]:
        """The selected bands, or ``("value",)``."""
        return self.select or (VALUE_BAND,)

    @property
    def scale_m(self) -> float:
        """Native pixel size."""
        return self.native_scale_m

    @property
    def cost(self) -> float:
        """A stored band: 1."""
        return 1.0


class SlopeLayer(_Recipe):
    """Slope of an elevation model, in percent (100 x rise / run).

    Attributes:
        dem: One band of elevation in meters.
    """

    kind: Literal["slope"] = "slope"
    dem: AssetLayer

    @model_validator(mode="after")
    def _one_band(self) -> Self:
        if len(self.dem.bands) != 1:
            raise ValueError("The elevation model must have exactly one band")
        return self

    @property
    def bands(self) -> tuple[str, ...]:
        """``("slope",)``."""
        return (SLOPE_BAND,)

    @property
    def scale_m(self) -> float:
        """Pixel size of the elevation model."""
        return self.dem.native_scale_m

    @property
    def cost(self) -> float:
        """A 3x3 neighbourhood per pixel."""
        return SLOPE_COST


class CompositeLayer(_Recipe):
    """One band of an image collection reduced over whole years.

    ``statistic`` says how the images of a year combine: ``"mean"`` (land
    surface temperature) or ``"total"`` (rainfall, summing every image of the
    year). ``grouping`` says what each output band holds:

    ``period``  one band: the mean, or the mean yearly total, of the period
    ``year``    one band per year (``y1996``...): that year's mean or total
    ``month``   twelve bands (``m01``...): that month's mean, or its mean
                total over the years
    Attributes:
        collection_id: Image collection.
        band: Band read from each image.
        first_year: First year of the period.
        last_year: Last year of the period.
        statistic: ``"mean"`` or ``"total"``.
        grouping: ``"period"``, ``"year"`` or ``"month"``.
        multiply: Scale factor of the values (applied after the reduction,
            which gives the same result for a mean and for a total).
        add: Offset of the values (means only: offsets do not add up over a total).
        native_scale_m: Pixel size of the collection, in meters.
        images_per_year: About how many images a year has (for planning).
    """

    kind: Literal["composite"] = "composite"
    collection_id: str = Field(min_length=1)
    band: str = Field(min_length=1)
    first_year: int
    last_year: int
    statistic: Statistic
    grouping: Grouping
    multiply: float = 1.0
    add: float = 0.0
    native_scale_m: float = Field(gt=0)
    images_per_year: int = Field(ge=1)

    @model_validator(mode="after")
    def _years_in_order(self) -> Self:
        if self.first_year > self.last_year:
            raise ValueError("first_year must not be after last_year")
        if self.statistic == "total" and self.add != 0.0:
            raise ValueError("An offset does not add up over a total: use add only with 'mean'")
        return self

    @property
    def years(self) -> range:
        """Every year of the period."""
        return range(self.first_year, self.last_year + 1)

    @property
    def bands(self) -> tuple[str, ...]:
        """``("period",)``, ``("y1996", ...)`` or ``("m01", ..., "m12")``."""
        if self.grouping == "year":
            return tuple(f"y{year}" for year in self.years)
        if self.grouping == "month":
            return tuple(f"m{month:02d}" for month in range(1, MONTHS + 1))
        return (PERIOD_BAND,)

    @property
    def scale_m(self) -> float:
        """Pixel size of the collection."""
        return self.native_scale_m

    @property
    def cost(self) -> float:
        """Images read per output band."""
        years = len(self.years)
        if self.grouping == "year":
            return float(self.images_per_year)
        if self.grouping == "month":
            return max(1.0, years * self.images_per_year / MONTHS)
        return float(years * self.images_per_year)


class IndexLayer(_Recipe):
    """Median NDVI or EVI of the clear Sentinel-2 pixels in a time window.

    Clouds and their shadows are masked with Cloud Score+ (``cs_cdf`` at or
    above ``clear_threshold`` is kept), and the median of what is left is the
    composite.

    Attributes:
        index: ``"ndvi"`` or ``"evi"``.
        start: First day of the window.
        end: Day after the window (exclusive).
        collection_id: Surface reflectance collection.
        cloud_collection_id: Cloud Score+ collection matching it.
        cloud_band: Cloud Score+ band (``cs_cdf`` or ``cs``).
        clear_threshold: Lowest clear score kept (0-1).
        native_scale_m: Pixel size of the bands used, in meters.
    """

    kind: Literal["index"] = "index"
    index: SpectralIndex
    start: date
    end: date
    collection_id: str = SENTINEL2_SR
    cloud_collection_id: str = CLOUD_SCORE_PLUS
    cloud_band: str = "cs_cdf"
    clear_threshold: float = Field(default=0.6, ge=0, le=1)
    native_scale_m: float = Field(default=10.0, gt=0)

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.end <= self.start:
            raise ValueError("The window must end after it starts")
        return self

    @property
    def bands(self) -> tuple[str, ...]:
        """``("ndvi",)`` or ``("evi",)``."""
        return (self.index,)

    @property
    def scale_m(self) -> float:
        """Pixel size of the reflectance bands."""
        return self.native_scale_m

    @property
    def cost(self) -> float:
        """Every clear scene of the window."""
        return INDEX_COST

    @property
    def coarsen(self) -> bool:
        """Composites of a whole state are summarized on coarser pixels."""
        return True


type Source = Annotated[
    AssetLayer | SlopeLayer | CompositeLayer | IndexLayer, Field(discriminator="kind")
]
"""A layer with continuous values (or class values read as they are)."""


class _Derived(_Recipe):
    """A layer computed from one band of a source layer."""

    source: Source
    band: str | None = None

    @model_validator(mode="after")
    def _source_band(self) -> Self:
        if self.band is None and len(self.source.bands) != 1:
            raise ValueError(f"Name the band to use among {list(self.source.bands)}")
        if self.band is not None and self.band not in self.source.bands:
            raise ValueError(f"Band {self.band!r} is not in {list(self.source.bands)}")
        return self

    @property
    def source_band(self) -> str:
        """Band of the source that is classified or binned."""
        return self.band or self.source.bands[0]

    @property
    def scale_m(self) -> float:
        """Pixel size of the source."""
        return self.source.scale_m

    @property
    def cost(self) -> float:
        """Cost of the source."""
        return self.source.cost

    @property
    def coarsen(self) -> bool:
        """As the source."""
        return self.source.coarsen


class ClassifiedLayer(_Derived):
    """A continuous band cut into classes: 1 below the first break, one more per break passed.

    Attributes:
        source: Layer with the continuous band.
        breaks: Class limits, strictly ascending; a value equal to a break goes to the class above.
        band: Band of the source (needed when it has several).
    """

    kind: Literal["classified"] = "classified"
    breaks: tuple[float, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _ascending(self) -> Self:
        if any(low >= high for low, high in zip(self.breaks, self.breaks[1:], strict=False)):
            raise ValueError("Class breaks must be strictly ascending")
        return self

    @property
    def bands(self) -> tuple[str, ...]:
        """``("class",)``."""
        return (CLASS_BAND,)

    @property
    def class_count(self) -> int:
        """Number of classes."""
        return len(self.breaks) + 1


class BinnedLayer(_Derived):
    """A continuous band cut into the equal bins of a :class:`Binning` (1..count).

    Attributes:
        source: Layer with the continuous band.
        binning: The bins; values outside them are clamped to the first or last bin.
        band: Band of the source (needed when it has several).
    """

    kind: Literal["binned"] = "binned"
    binning: Binning

    @property
    def bands(self) -> tuple[str, ...]:
        """``("bin",)``."""
        return (BIN_BAND,)


type Layer = Annotated[
    AssetLayer | SlopeLayer | CompositeLayer | IndexLayer | ClassifiedLayer | BinnedLayer,
    Field(discriminator="kind"),
]
"""Any recipe."""


def class_of(value: float, breaks: tuple[float, ...]) -> int:
    """Class of ``value`` for ``breaks`` (the rule Earth Engine applies on the server).

    Example:
        >>> class_of(2.9, (3.0, 8.0)), class_of(3.0, (3.0, 8.0)), class_of(99.0, (3.0, 8.0))
        (1, 2, 3)
    """
    return 1 + sum(1 for limit in breaks if value >= limit)


def analysis_scale(
    layer: Layer, region: Polygonal, *, max_pixels: float = MAX_COMPOSITE_PIXELS
) -> float:
    """Pixel size statistics of ``layer`` over ``region`` are computed at, in meters.

    Stored and derived layers are always read at their native size. A
    satellite composite (:attr:`IndexLayer.coarsen`) of a large region is
    summarized on coarser pixels, so the region fits in about ``max_pixels``:
    a state at 10 m would be billions of pixels for a mean that 100 m gives
    as well.

    Example:
        >>> from shapely.geometry import box
        >>> ndvi = IndexLayer(index="ndvi", start=date(2025, 8, 1), end=date(2025, 9, 1))
        >>> analysis_scale(ndvi, box(-44, -21, -43.9, -20.9))
        10.0
        >>> analysis_scale(ndvi, box(-51, -23, -40, -14))
        140.0
    """
    native = layer.scale_m
    if not layer.coarsen:
        return native
    needed = math.sqrt(area_m2(region, SIRGAS2000_GEOGRAPHIC) / max_pixels)
    if needed <= native:
        return native
    return math.ceil(needed / COARSE_STEP_M) * COARSE_STEP_M
