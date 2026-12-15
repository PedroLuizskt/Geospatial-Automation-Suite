"""How to cut a large Earth Engine statistic into requests that finish.

An interactive Earth Engine request (``getInfo``) must finish in a few minutes
and within a memory budget. Area per class of a municipality over 41 years is
one small request; the same for Minas Gerais (650 million pixels a year at
30 m) is not. The planner estimates the work as pixels times bands and splits
it two ways:

* **in space:** the region is cut by a regular longitude/latitude grid into
  parts of at most :data:`MAX_PART_PIXELS` pixels; partial pixels on the cuts
  are weighted by Earth Engine, so the parts add up to the whole;
* **in time:** each request carries as many bands (years) as fit in
  :data:`MAX_REQUEST_PIXELS`.

When Earth Engine still gives up, the client halves the bands and then
quarters the part (:func:`quarter`), up to a fixed depth.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from shapely.geometry import box

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal, area_m2, to_polygonal
from geosuite.exceptions import GeometryError

MAX_PART_PIXELS: Final = 60_000_000
"""About 54,000 km² at 30 m: one part of a state."""
MAX_REQUEST_PIXELS: Final = 240_000_000
"""Pixels times bands in one request: all 41 years of a municipality, 4 of a part."""


@dataclass(frozen=True, slots=True)
class RequestPlan:
    """Parts of the region and how many bands go in each request.

    Attributes:
        parts: Pieces of the region, together covering all of it.
        bands_per_request: Maximum number of bands summarized per request.
        pixels: Estimated pixels per band in the whole region.
    """

    parts: tuple[Polygonal, ...]
    bands_per_request: int
    pixels: float

    def batches[T](self, items: Sequence[T]) -> list[list[T]]:
        """Split ``items`` (bands) into the groups sent together."""
        size = self.bands_per_request
        return [list(items[start : start + size]) for start in range(0, len(items), size)]


def estimate_pixels(region: Polygonal, scale_m: float) -> float:
    """Pixels of ``scale_m`` meters inside a longitude/latitude region (geodesic area / pixel)."""
    return area_m2(region, SIRGAS2000_GEOGRAPHIC) / (scale_m * scale_m)


def grid_shape(count: int, width: float, height: float) -> tuple[int, int]:
    """Columns and rows of a grid of about ``count`` cells matching a ``width``-by-``height`` box.

    Example:
        >>> grid_shape(12, 10.0, 5.0)
        (5, 3)
    """
    if count <= 1 or width <= 0 or height <= 0:
        return (1, 1)
    columns = max(1, round(math.sqrt(count * width / height)))
    rows = max(1, math.ceil(count / columns))
    return (columns, rows)


def _cells(region: Polygonal, columns: int, rows: int) -> Iterator[Polygonal]:
    minx, miny, maxx, maxy = region.bounds
    step_x, step_y = (maxx - minx) / columns, (maxy - miny) / rows
    for column in range(columns):
        for row in range(rows):
            cell = box(
                minx + column * step_x,
                miny + row * step_y,
                minx + (column + 1) * step_x,
                miny + (row + 1) * step_y,
            )
            try:
                yield to_polygonal(region.intersection(cell))
            except GeometryError:  # the cell misses the region (a bay, a gap between islands)
                continue


def split_region(region: Polygonal, count: int) -> tuple[Polygonal, ...]:
    """Cut ``region`` by a regular grid into about ``count`` non-empty parts.

    Example:
        >>> from shapely.geometry import box
        >>> len(split_region(box(0, 0, 4, 2), 8))
        8
    """
    minx, miny, maxx, maxy = region.bounds
    columns, rows = grid_shape(count, maxx - minx, maxy - miny)
    if columns * rows == 1:
        return (region,)
    return tuple(_cells(region, columns, rows))


def quarter(region: Polygonal) -> tuple[Polygonal, ...]:
    """Cut ``region`` in four by its middle meridian and parallel (fewer parts at the edges)."""
    return tuple(_cells(region, 2, 2))


def plan_requests(  # noqa: PLR0913 - the limits are keyword-only tuning knobs
    region: Polygonal,
    band_count: int,
    scale_m: float,
    *,
    weight: float = 1.0,
    max_part_pixels: float = MAX_PART_PIXELS,
    max_request_pixels: float = MAX_REQUEST_PIXELS,
) -> RequestPlan:
    """Decide the parts and the bands per request for a statistic over ``band_count`` bands.

    Args:
        region: Region, longitude/latitude.
        band_count: Number of bands to summarize.
        scale_m: Pixel size the statistic is computed at, in meters.
        weight: Work per pixel and band relative to reading a stored band
            (a slope reads a neighbourhood, a composite many scenes).
        max_part_pixels: Largest part, in weighted pixels per band.
        max_request_pixels: Largest request, in weighted pixels times bands.
    """
    pixels = estimate_pixels(region, scale_m)
    count = max(1, math.ceil(pixels * weight / max_part_pixels))
    parts = split_region(region, count) if count > 1 else (region,)
    largest = max(estimate_pixels(part, scale_m) for part in parts) * weight
    per_request = max(1, math.floor(max_request_pixels / max(largest, 1.0)))
    return RequestPlan(
        parts=parts,
        bands_per_request=max(1, min(band_count, per_request)),
        pixels=pixels,
    )
