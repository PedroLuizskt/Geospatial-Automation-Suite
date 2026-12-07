"""Pixel grids: where each pixel of a fetched image lands on the map.

A map shows a classified image (land cover, slope classes...) at the size it
is printed, not at the native 30 m of the data: a state at 30 m would be tens
of thousands of pixels across, far more than a printer can show. A
:class:`PixelGrid` describes the image to request instead: the map CRS, the
upper-left corner, the pixel size and the number of columns and rows. Earth
Engine resamples the data onto that grid, so the image lines up exactly with
the map frame.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from pyproj.enums import WktVersion

from geosuite.core.crs import CRSLike, normalize_crs

MIN_PIXELS: Final = 16
"""Smallest side of a grid; keeps tiny frames from collapsing to a point."""


@dataclass(frozen=True, slots=True)
class PixelGrid:
    """A north-up grid of pixels in a projected or geographic CRS.

    Attributes:
        crs_code: ``"AUTHORITY:CODE"`` of the CRS, ``None`` when it has none.
        crs_wkt: The CRS as WKT1 (GDAL flavour), for services that need text.
        x_min: Left edge, in CRS units.
        y_max: Top edge, in CRS units.
        pixel_width: Width of a pixel, in CRS units.
        pixel_height: Height of a pixel, in CRS units (positive).
        width: Number of columns.
        height: Number of rows.
    """

    crs_code: str | None
    crs_wkt: str
    x_min: float
    y_max: float
    pixel_width: float
    pixel_height: float
    width: int
    height: int

    def __post_init__(self) -> None:
        """Reject empty grids and non-positive pixel sizes."""
        if self.width < 1 or self.height < 1:
            raise ValueError("A pixel grid needs at least one column and one row")
        if self.pixel_width <= 0 or self.pixel_height <= 0:
            raise ValueError("Pixel sizes must be positive")

    @classmethod
    def covering(
        cls, crs: CRSLike, extent: tuple[float, float, float, float], size: tuple[int, int]
    ) -> PixelGrid:
        """Grid of ``size`` (columns, rows) that exactly covers ``extent``.

        Args:
            crs: CRS of the extent.
            extent: ``(xmin, xmax, ymin, ymax)``, as matplotlib axes limits.
            size: Number of columns and rows.

        Example:
            >>> grid = PixelGrid.covering("EPSG:31983", (0, 1000, 0, 500), (100, 50))
            >>> grid.crs_code, grid.pixel_width, grid.pixel_height
            ('EPSG:31983', 10.0, 10.0)
        """
        xmin, xmax, ymin, ymax = extent
        width, height = size
        if xmax <= xmin or ymax <= ymin:
            raise ValueError("The extent must have a positive width and height")
        target = normalize_crs(crs)
        authority = target.to_authority()
        return cls(
            crs_code=f"{authority[0]}:{authority[1]}" if authority else None,
            crs_wkt=target.to_wkt(WktVersion.WKT1_GDAL),
            x_min=xmin,
            y_max=ymax,
            pixel_width=(xmax - xmin) / width,
            pixel_height=(ymax - ymin) / height,
            width=width,
            height=height,
        )

    @property
    def extent(self) -> tuple[float, float, float, float]:
        """``(xmin, xmax, ymin, ymax)``, the order of ``imshow(extent=...)``."""
        return (
            self.x_min,
            self.x_min + self.pixel_width * self.width,
            self.y_max - self.pixel_height * self.height,
            self.y_max,
        )

    @property
    def pixel_count(self) -> int:
        """Number of pixels."""
        return self.width * self.height

    def affine(self) -> dict[str, float]:
        """The grid's affine transform, in Earth Engine's ``affineTransform`` field names."""
        return {
            "scaleX": self.pixel_width,
            "shearX": 0.0,
            "translateX": self.x_min,
            "shearY": 0.0,
            "scaleY": -self.pixel_height,
            "translateY": self.y_max,
        }

    def describe(self) -> str:
        """Compact, stable text form (used in cache keys)."""
        values = (self.x_min, self.y_max, self.pixel_width, self.pixel_height)
        numbers = ",".join(f"{value:.6f}" for value in values)
        return f"{self.crs_code or self.crs_wkt}|{numbers}|{self.width}x{self.height}"


def raster_size(size_in: tuple[float, float], dpi: float, max_side: int) -> tuple[int, int]:
    """Columns and rows for an image printed at ``size_in`` inches and ``dpi``.

    The longer side is capped at ``max_side`` pixels, keeping the aspect ratio.

    Example:
        >>> raster_size((10.0, 5.0), 150, 1000)
        (1000, 500)
    """
    width_in, height_in = size_in
    if width_in <= 0 or height_in <= 0 or dpi <= 0 or max_side < MIN_PIXELS:
        raise ValueError("Sizes, resolution and the pixel cap must be positive")
    scale = min(dpi, max_side / max(width_in, height_in))
    return (
        max(MIN_PIXELS, math.floor(width_in * scale)),
        max(MIN_PIXELS, math.floor(height_in * scale)),
    )
