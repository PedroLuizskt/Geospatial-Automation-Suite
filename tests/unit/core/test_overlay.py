"""Cutting features by a unit and measuring the pieces."""

from __future__ import annotations

import subprocess
import sys
from typing import Final

import pytest
import shapely
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)

from geosuite.core.overlay import (
    clip_to,
    equal_area_m2,
    geodesic_length_m,
    linear_part,
    polygonal_part,
    project_all,
)

REGION = box(0, 0, 10, 10)
RACE: Final = """
import threading

import numpy as np
import shapely

from geosuite.core.overlay import clip_to

rng = np.random.default_rng(7)
points = list(shapely.points(rng.uniform(-1.4, 1.4, (500, 2))))
for _ in range(20):
    angles = np.sort(rng.uniform(0, 2 * np.pi, 2000))
    radius = 1 + 0.3 * rng.uniform(size=angles.size)
    region = shapely.Polygon(np.column_stack([radius * np.cos(angles), radius * np.sin(angles)]))
    start = threading.Barrier(8)

    def clip() -> None:
        start.wait()
        clip_to(points, region)

    threads = [threading.Thread(target=clip) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
"""
"""Eight threads clipping against one fresh boundary, twenty times.

With the boundary itself prepared, the threads race to build its GEOS indexes
and the process dies (double free on Linux, access violation on Windows), so
the race runs in a child process.
"""


def test_clip_keeps_inner_features_whole_and_cuts_the_crossing_ones() -> None:
    inner = box(2, 2, 3, 3)
    crossing = box(8, 8, 12, 12)
    outside = box(20, 20, 21, 21)
    touching = box(10, 0, 11, 1)
    pieces = clip_to([inner, crossing, outside, touching], REGION)
    assert pieces[0] is inner
    assert pieces[1] is not None
    assert pieces[1].equals(box(8, 8, 10, 10))
    assert pieces[2] is None
    assert polygonal_part(pieces[3]) is None
    assert clip_to([], REGION) == []


def test_clip_repairs_invalid_polygons() -> None:
    bowtie = Polygon([(1, 1), (3, 3), (3, 1), (1, 3)])
    assert not bowtie.is_valid
    (piece,) = clip_to([bowtie], REGION)
    assert piece is not None
    assert piece.is_valid
    assert piece.area == pytest.approx(2.0)


def test_clip_of_features_that_all_miss() -> None:
    assert clip_to([box(20, 20, 21, 21), Point(30, 30)], REGION) == [None, None]


def test_polygonal_part_drops_lines_and_points() -> None:
    mixed = GeometryCollection(
        [box(0, 0, 1, 1), LineString([(1, 0), (2, 0)]), MultiPolygon([box(2, 2, 3, 3)])]
    )
    part = polygonal_part(mixed)
    assert isinstance(part, MultiPolygon)
    assert part.area == pytest.approx(2.0)
    assert polygonal_part(None) is None
    assert polygonal_part(LineString([(0, 0), (1, 1)])) is None
    assert polygonal_part(box(0, 0, 1, 1)) == box(0, 0, 1, 1)


def test_linear_part_drops_points() -> None:
    cut = GeometryCollection([LineString([(0, 0), (1, 0)]), Point(5, 5)])
    assert linear_part(cut) == LineString([(0, 0), (1, 0)])
    lines = linear_part(
        MultiLineString([[(0, 0), (1, 0)], [(2, 0), (3, 0)]]),
    )
    assert isinstance(lines, MultiLineString)
    assert linear_part(None) is None
    assert linear_part(Point(0, 0)) is None
    assert linear_part(LineString([(0, 0), (0, 0)])) is None


def test_lines_are_cut_too() -> None:
    (piece,) = clip_to([LineString([(5, 5), (15, 5)])], REGION)
    assert linear_part(piece) == LineString([(5, 5), (10, 5)])


def test_areas_in_albers_match_the_ellipsoid() -> None:
    one_degree = box(-44, -22, -43, -21)
    (area,) = equal_area_m2([one_degree])
    assert area / 1e6 == pytest.approx(11_484, rel=0.01)
    assert equal_area_m2([]).shape == (0,)


def test_geodesic_lengths_and_projection() -> None:
    lengths = geodesic_length_m([LineString([(-43, -21), (-43, -22)]), Point(0, 0)])
    assert lengths[0] == pytest.approx(110_724, abs=1)
    assert lengths[1] == 0
    assert geodesic_length_m([]).shape == (0,)
    (projected,) = project_all([Point(-45, 0)], "EPSG:31983")
    assert projected.bounds[0] == pytest.approx(500_000)
    assert project_all([], "EPSG:31983") == []


def test_clip_leaves_the_region_unprepared() -> None:
    region = box(0, 0, 10, 10)
    clip_to([box(5, 5, 15, 15)], region)
    assert not shapely.is_prepared(region)


def test_threads_can_clip_against_one_region() -> None:
    child = subprocess.run(  # noqa: S603 - the running interpreter and a constant script
        [sys.executable, "-X", "faulthandler", "-c", RACE],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert child.returncode == 0, child.stderr[:3000]
