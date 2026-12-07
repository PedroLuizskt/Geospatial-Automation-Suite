from __future__ import annotations

import pytest
from pyproj import CRS

from geosuite.core.raster import MIN_PIXELS, PixelGrid, raster_size


def test_covering_grid_of_a_projected_extent() -> None:
    grid = PixelGrid.covering(
        "EPSG:31983", (660_000.0, 670_000.0, 7_580_000.0, 7_585_000.0), (200, 100)
    )
    assert grid.crs_code == "EPSG:31983"
    assert CRS.from_wkt(grid.crs_wkt).to_epsg() == 31983
    assert (grid.pixel_width, grid.pixel_height) == (50.0, 50.0)
    assert grid.extent == (660_000.0, 670_000.0, 7_580_000.0, 7_585_000.0)
    assert grid.pixel_count == 20_000
    assert grid.affine() == {
        "scaleX": 50.0,
        "shearX": 0.0,
        "translateX": 660_000.0,
        "shearY": 0.0,
        "scaleY": -50.0,
        "translateY": 7_585_000.0,
    }
    assert grid.describe() == (
        "EPSG:31983|660000.000000,7585000.000000,50.000000,50.000000|200x100"
    )


def test_a_crs_without_code_is_described_by_its_wkt() -> None:
    custom = CRS.from_proj4("+proj=aea +lat_0=-12 +lon_0=-54 +lat_1=-2 +lat_2=-22 +ellps=GRS80")
    grid = PixelGrid.covering(custom, (0.0, 100.0, 0.0, 100.0), (10, 10))
    assert grid.crs_code is None
    assert grid.describe().startswith(grid.crs_wkt)


@pytest.mark.parametrize(
    "extent", [(0.0, 0.0, 0.0, 10.0), (10.0, 0.0, 0.0, 10.0), (0.0, 10.0, 5.0, 5.0)]
)
def test_covering_rejects_empty_extents(extent: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValueError, match="positive width and height"):
        PixelGrid.covering("EPSG:31983", extent, (10, 10))


def test_grids_need_pixels() -> None:
    wkt = CRS.from_epsg(4674).to_wkt()
    with pytest.raises(ValueError, match="at least one column"):
        PixelGrid("EPSG:4674", wkt, 0.0, 0.0, 1.0, 1.0, 0, 5)
    with pytest.raises(ValueError, match="must be positive"):
        PixelGrid("EPSG:4674", wkt, 0.0, 0.0, 1.0, -1.0, 5, 5)


@pytest.mark.parametrize(
    ("size_in", "dpi", "max_side", "expected"),
    [
        ((10.0, 5.0), 150, 1000, (1000, 500)),
        ((10.0, 5.0), 50, 1000, (500, 250)),
        ((0.01, 0.02), 200, 4096, (MIN_PIXELS, MIN_PIXELS)),
        ((5.0, 20.0), 200, 2000, (500, 2000)),
    ],
)
def test_raster_size(
    size_in: tuple[float, float], dpi: float, max_side: int, expected: tuple[int, int]
) -> None:
    assert raster_size(size_in, dpi, max_side) == expected


@pytest.mark.parametrize(
    ("size_in", "dpi", "max_side"),
    [
        ((0.0, 5.0), 100, 1000),
        ((5.0, -1.0), 100, 1000),
        ((5.0, 5.0), 0, 1000),
        ((5.0, 5.0), 100, 8),
    ],
)
def test_raster_size_rejects_bad_input(
    size_in: tuple[float, float], dpi: float, max_side: int
) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        raster_size(size_in, dpi, max_side)
