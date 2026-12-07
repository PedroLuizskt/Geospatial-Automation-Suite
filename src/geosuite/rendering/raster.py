"""Classified rasters on the main map: one value per pixel, one color per value.

:class:`ClassRasterLayer` is a :class:`~geosuite.rendering.layout.MapLayer`.
When the sheet draws it, the layer knows the final extent and printed size of
the map frame, asks its source for class values on a grid of that size (at
the print resolution, not the native 30 m) and paints them with the legend
colors. Value 0 (not mapped, or outside the area of interest) is transparent,
so the basemap shows around the area.

Rendering never talks to Earth Engine: the source is a plain callable that
the workflow builds on the gateway.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np
from matplotlib.axes import Axes
from matplotlib.colors import to_rgba
from numpy.typing import NDArray
from pyproj import CRS

from geosuite.core.raster import PixelGrid, raster_size
from geosuite.rendering.cartography import Extent

type PixelSource = Callable[[PixelGrid], NDArray[np.uint8]]
"""Returns class values on a grid (rows by columns), 0 where there is no class."""

RASTER_DPI: Final = 200.0
MAX_RASTER_SIDE: Final = 4096
"""Longest side of the requested image (16 MB of class values at most)."""
UNKNOWN_COLOR: Final = "#bdbdbd"
RASTER_ZORDER: Final = 1.5
"""Over the basemap (1) and under context lines (2) and the outline (4)."""
CLASS_VALUES: Final = 256


def classes_to_rgba(
    values: NDArray[np.uint8], palette: Mapping[int, str], *, alpha: float = 1.0
) -> NDArray[np.uint8]:
    """Color an array of class values; 0 becomes transparent, unknown values grey.

    Args:
        values: Class values (0-255), rows by columns.
        palette: ``#rrggbb`` per class value.
        alpha: Opacity of the colored pixels.

    Returns:
        An RGBA array (rows by columns by 4), ``uint8``.

    Example:
        >>> import numpy as np
        >>> classes_to_rgba(np.array([[0, 3]], dtype=np.uint8), {3: "#1f8d49"}).tolist()
        [[[0, 0, 0, 0], [31, 141, 73, 255]]]
    """
    lookup = np.zeros((CLASS_VALUES, 4), dtype=np.uint8)
    unknown = np.array([round(channel * 255) for channel in to_rgba(UNKNOWN_COLOR, alpha)])
    lookup[1:] = unknown
    for value, color in palette.items():
        if 0 < value < CLASS_VALUES:
            lookup[value] = [round(channel * 255) for channel in to_rgba(color, alpha)]
    return lookup[np.asarray(values, dtype=np.uint8)]


@dataclass(frozen=True, slots=True)
class ClassRasterLayer:
    """A classified image fetched for the map frame and painted with legend colors.

    Attributes:
        source: Class values for a grid (Earth Engine in reports, arrays in tests).
        palette: ``#rrggbb`` per class value.
        dpi: Pixels per printed inch requested from the source.
        max_side: Cap on the longest side of the requested image, in pixels.
    """

    source: PixelSource
    palette: Mapping[int, str]
    dpi: float = RASTER_DPI
    max_side: int = MAX_RASTER_SIDE

    def grid(self, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> PixelGrid:
        """The grid requested for a frame of ``size_in`` inches showing ``extent``."""
        return PixelGrid.covering(crs, extent, raster_size(size_in, self.dpi, self.max_side))

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Fetch the class values for the frame and paint them, pixel for pixel."""
        grid = self.grid(crs, extent, size_in)
        values = self.source(grid)
        ax.imshow(
            classes_to_rgba(values, self.palette),
            extent=grid.extent,
            origin="upper",
            interpolation="none",
            aspect="auto",
            zorder=RASTER_ZORDER,
        )
