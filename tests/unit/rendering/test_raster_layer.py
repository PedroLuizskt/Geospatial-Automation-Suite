from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.image import AxesImage
from numpy.typing import NDArray
from pyproj import CRS
from shapely.geometry import box

from geosuite.core.raster import PixelGrid
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.cartography import Extent
from geosuite.rendering.layout import MainMap, MapFrame, MapSheet, SidePanel
from geosuite.rendering.raster import (
    MAX_RASTER_SIDE,
    RASTER_DPI,
    RASTER_ZORDER,
    ClassRasterLayer,
    classes_to_rgba,
)
from geosuite.rendering.styles import PaperSize

UTM_23S = CRS.from_epsg(31983)
OUTLINE = box(650_000, 7_570_000, 690_000, 7_600_000)


def test_classes_to_rgba_with_unknown_values_and_alpha() -> None:
    values = np.array([[0, 3, 200]], dtype=np.uint8)
    palette = {3: "#1f8d49", 0: "#ffffff", 300: "#000000"}  # 0 and 300 are ignored
    rgba = classes_to_rgba(values, palette, alpha=0.5)
    assert rgba.dtype == np.uint8
    assert rgba.tolist() == [[[0, 0, 0, 0], [31, 141, 73, 128], [189, 189, 189, 128]]]


class Recorder:
    """A pixel source that records the grids it is asked for."""

    def __init__(self) -> None:
        self.grids: list[PixelGrid] = []

    def __call__(self, grid: PixelGrid) -> NDArray[np.uint8]:
        self.grids.append(grid)
        values = np.zeros((grid.height, grid.width), dtype=np.uint8)
        values[:, : grid.width // 2] = 3
        return values


def test_layer_requests_the_frame_grid_and_paints_it() -> None:
    source = Recorder()
    layer = ClassRasterLayer(source=source, palette={3: "#1f8d49"}, dpi=20, max_side=100)
    figure = Figure(figsize=(4, 3))
    ax = figure.add_axes((0, 0, 1, 1))
    extent: Extent = (0.0, 4000.0, 0.0, 3000.0)
    layer.draw(ax, UTM_23S, extent, (4.0, 3.0))
    (grid,) = source.grids
    assert (grid.width, grid.height) == (80, 60)
    assert grid.extent == extent
    assert grid.crs_code == "EPSG:31983"
    (image,) = [artist for artist in ax.get_children() if isinstance(artist, AxesImage)]
    assert list(image.get_extent()) == [0.0, 4000.0, 0.0, 3000.0]
    assert image.get_zorder() == RASTER_ZORDER
    data = np.asarray(image.get_array())
    assert data.shape == (60, 80, 4)
    assert data[0, 0].tolist() == [31, 141, 73, 255]
    assert data[0, -1].tolist() == [0, 0, 0, 0]


def test_defaults() -> None:
    layer = ClassRasterLayer(source=Recorder(), palette={})
    assert (layer.dpi, layer.max_side) == (RASTER_DPI, MAX_RASTER_SIDE)
    grid = layer.grid(UTM_23S, (0.0, 1000.0, 0.0, 500.0), (10.0, 5.0))
    assert (grid.width, grid.height) == (2000, 1000)


def no_panels(_frame: MapFrame) -> Sequence[SidePanel]:
    return []


def test_map_layers_are_drawn_inside_the_frame_without_moving_it() -> None:
    source = Recorder()

    class Spill:
        """A layer that draws far outside the frame; the sheet restores the limits."""

        def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
            del crs, size_in
            xmin, xmax, ymin, ymax = extent
            ax.plot([xmin - 1e6, xmax + 1e6], [ymin - 1e6, ymax + 1e6])

    main = MainMap(
        crs=UTM_23S,
        outlines=(OUTLINE,),
        basemap=Basemap.NONE,
        layers=(ClassRasterLayer(source=source, palette={3: "#1f8d49"}, dpi=10), Spill()),
    )
    sheet = MapSheet(PaperSize.A4).render(main, no_panels)
    (grid,) = source.grids
    ax = next(a for a in sheet.figure.axes if a.get_xlim() == (grid.extent[0], grid.extent[1]))
    assert ax.get_ylim() == (grid.extent[2], grid.extent[3])
    assert sheet.frame.scale_denominator > 0
