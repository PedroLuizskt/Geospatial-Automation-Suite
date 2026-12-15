from __future__ import annotations

import math

import pytest
from shapely.geometry import MultiPolygon, box
from shapely.ops import unary_union

from geosuite.adapters.earthengine.planning import (
    MAX_PART_PIXELS,
    RequestPlan,
    estimate_pixels,
    grid_shape,
    plan_requests,
    quarter,
    split_region,
)
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import area_m2

# About 1 x 1 degree near Juiz de Fora: ~11,600 km², 12.9 million 30 m pixels.
SQUARE = box(-44.0, -22.0, -43.0, -21.0)


def test_estimate_pixels_uses_the_geodesic_area() -> None:
    expected = area_m2(SQUARE, SIRGAS2000_GEOGRAPHIC) / 900.0
    assert estimate_pixels(SQUARE, 30.0) == pytest.approx(expected)
    assert 12.5e6 < estimate_pixels(SQUARE, 30.0) < 13.5e6


@pytest.mark.parametrize(
    ("count", "width", "height", "shape"),
    [
        (1, 10.0, 5.0, (1, 1)),
        (0, 10.0, 5.0, (1, 1)),
        (4, 0.0, 5.0, (1, 1)),
        (4, 10.0, 0.0, (1, 1)),
        (12, 10.0, 5.0, (5, 3)),
        (4, 1.0, 1.0, (2, 2)),
        (3, 0.01, 10.0, (1, 3)),
    ],
)
def test_grid_shape(count: int, width: float, height: float, shape: tuple[int, int]) -> None:
    assert grid_shape(count, width, height) == shape


def test_split_region_covers_the_region_exactly() -> None:
    parts = split_region(SQUARE, 6)
    assert len(parts) == 6
    assert unary_union(parts).equals(SQUARE)
    assert math.fsum(part.area for part in parts) == pytest.approx(SQUARE.area)


def test_split_region_keeps_a_small_region_whole() -> None:
    assert split_region(SQUARE, 1) == (SQUARE,)


def test_cells_outside_the_region_are_dropped() -> None:
    islands = MultiPolygon([box(0, 0, 1, 1), box(3, 3, 4, 4)])
    parts = quarter(islands)
    assert len(parts) == 2
    assert unary_union(parts).equals(islands)


def test_plan_of_a_small_region_is_one_request() -> None:
    plan = plan_requests(SQUARE, 41, 30.0)
    assert plan.parts == (SQUARE,)
    assert plan.bands_per_request == 18  # 240 M / 12.9 M pixels per band
    assert plan.pixels == pytest.approx(estimate_pixels(SQUARE, 30.0))


def test_plan_of_a_large_region_splits_space_and_bands() -> None:
    state = box(-51.0, -23.0, -40.0, -14.0)  # about the size of Minas Gerais' bounding box
    plan = plan_requests(state, 41, 30.0)
    assert len(plan.parts) >= math.ceil(plan.pixels / MAX_PART_PIXELS)
    assert max(estimate_pixels(part, 30.0) for part in plan.parts) <= MAX_PART_PIXELS * 1.2
    assert 1 <= plan.bands_per_request <= 5
    assert unary_union(plan.parts).equals(state)


def test_plan_never_puts_more_bands_than_asked() -> None:
    assert plan_requests(SQUARE, 3, 30.0).bands_per_request == 3
    tiny = plan_requests(SQUARE, 5, 30.0, max_request_pixels=1.0)
    assert tiny.bands_per_request == 1


def test_batches_follow_the_bands_per_request() -> None:
    plan = RequestPlan(parts=(SQUARE,), bands_per_request=2, pixels=1.0)
    assert plan.batches(["a", "b", "c", "d", "e"]) == [["a", "b"], ["c", "d"], ["e"]]
    assert plan.batches([]) == []


def test_weighted_work_splits_sooner() -> None:
    light = plan_requests(SQUARE, 1, 30.0)
    heavy = plan_requests(SQUARE, 1, 30.0, weight=10.0)
    assert len(light.parts) == 1
    assert len(heavy.parts) >= math.ceil(10 * light.pixels / MAX_PART_PIXELS)
    assert heavy.pixels == light.pixels  # pixels stay unweighted
    assert plan_requests(SQUARE, 30, 30.0, weight=4.0).bands_per_request == 4
