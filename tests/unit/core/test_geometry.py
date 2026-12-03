from __future__ import annotations

import math

import pytest
import shapely
from hypothesis import given
from hypothesis import strategies as st
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import WEB_MERCATOR, sirgas2000_utm
from geosuite.core.geometry import (
    AreaMethod,
    area_ha,
    area_m2,
    bounds_in,
    centroid_lonlat,
    perimeter_m,
    to_polygonal,
    transform_geometry,
)
from geosuite.exceptions import CRSError, GeometryError

SIRGAS = "EPSG:4674"


def _cell(lon: float, lat: float, size: float, step: float = 0.005) -> Polygon:
    """A lon/lat square with dense vertices, like a real administrative boundary."""
    densified = shapely.segmentize(box(lon, lat, lon + size, lat + size), step)
    assert isinstance(densified, Polygon)
    return densified


# --- to_polygonal -------------------------------------------------------------
def test_valid_polygon_is_returned_unchanged() -> None:
    square = box(0, 0, 1, 1)
    assert to_polygonal(square) is square


def test_bowtie_is_repaired_into_a_multipolygon() -> None:
    bowtie = Polygon([(0, 0), (1, 1), (1, 0), (0, 1), (0, 0)])
    assert not bowtie.is_valid
    repaired = to_polygonal(bowtie)
    assert repaired.is_valid
    assert isinstance(repaired, MultiPolygon)
    assert repaired.area == pytest.approx(0.5)


def test_collection_drops_lines_and_merges_overlapping_polygons() -> None:
    collection = GeometryCollection(
        [box(0, 0, 2, 2), box(1, 1, 3, 3), LineString([(5, 5), (6, 6)]), Point(9, 9)]
    )
    merged = to_polygonal(collection)
    assert isinstance(merged, Polygon)
    assert merged.area == pytest.approx(7.0)


def test_disjoint_parts_become_a_multipolygon() -> None:
    result = to_polygonal(GeometryCollection([box(0, 0, 1, 1), box(5, 5, 6, 6)]))
    assert isinstance(result, MultiPolygon)
    assert len(result.geoms) == 2


@pytest.mark.parametrize(
    "geometry",
    [None, Polygon(), Point(0, 0), LineString([(0, 0), (1, 1)]), Polygon([(0, 0), (1, 1), (2, 2)])],
)
def test_inputs_without_area_are_rejected(geometry: BaseGeometry | None) -> None:
    with pytest.raises(GeometryError):
        to_polygonal(geometry)


# --- transform_geometry -------------------------------------------------------
def test_transform_to_same_crs_returns_the_same_object() -> None:
    square = box(-44, -22, -43, -21)
    assert transform_geometry(square, SIRGAS, "EPSG:4674") is square


def test_transform_round_trip_through_utm() -> None:
    cell = _cell(-43.5, -21.8, 0.3)
    utm = sirgas2000_utm(-43.35, -21.65)
    back = transform_geometry(transform_geometry(cell, SIRGAS, utm), utm, SIRGAS)
    assert back.equals_exact(cell, tolerance=1e-9)


def test_transform_outside_the_target_domain_raises() -> None:
    # The far side of the globe has no image in an orthographic projection centered on (0, 0).
    orthographic = "+proj=ortho +lat_0=0 +lon_0=0 +ellps=WGS84"
    with pytest.raises(CRSError, match="outside the domain"):
        transform_geometry(box(160, 0, 170, 10), "EPSG:4326", orthographic)


def test_bounds_in_reprojects_before_measuring() -> None:
    utm = sirgas2000_utm(-43.35, -21.65)
    projected = transform_geometry(box(-43.5, -21.8, -43.2, -21.5), SIRGAS, utm)
    minx, miny, maxx, maxy = bounds_in(projected, utm)
    assert (minx, miny, maxx, maxy) == pytest.approx((-43.5, -21.8, -43.2, -21.5), abs=1e-6)


# --- area ---------------------------------------------------------------------
def _quadrangle_area_m2(lat0: float, size: float) -> float:
    """Closed-form area of a lon/lat quadrangle on the GRS80 ellipsoid (independent oracle)."""
    a, f = 6_378_137.0, 1 / 298.257222101
    b = a * (1 - f)
    e = math.sqrt(1 - (b / a) ** 2)

    def q(lat_deg: float) -> float:
        s = math.sin(math.radians(lat_deg))
        return s / (1 - (e * s) ** 2) + math.log((1 + e * s) / (1 - e * s)) / (2 * e)

    return b * b * math.radians(size) / 2 * (q(lat0 + size) - q(lat0))


@pytest.mark.parametrize(
    ("lon", "lat", "size"), [(0.0, 0.0, 1.0), (-43.5, -21.8, 0.3), (-56.0, -30.0, 4.0)]
)
def test_area_matches_the_closed_form_on_grs80(lon: float, lat: float, size: float) -> None:
    assert area_m2(_cell(lon, lat, size), SIRGAS) == pytest.approx(
        _quadrangle_area_m2(lat, size), rel=1e-8
    )


@pytest.mark.parametrize(
    ("lon", "lat", "size"),
    [(-43.5, -21.8, 0.3), (-54.0, -12.0, 1.0), (-70.0, -10.0, 2.0), (-56.0, -30.0, 4.0)],
)
def test_geodesic_and_ibge_albers_agree(lon: float, lat: float, size: float) -> None:
    cell = _cell(lon, lat, size)
    geodesic = area_m2(cell, SIRGAS)
    albers = area_m2(cell, SIRGAS, AreaMethod.EQUAL_AREA)
    assert albers == pytest.approx(geodesic, rel=1e-8)


def test_area_needs_a_crs_with_a_geodetic_datum() -> None:
    # A vertical CRS (orthometric heights) has no ellipsoid to measure areas on.
    with pytest.raises(CRSError, match="no geodetic datum"):
        area_m2(_cell(-45.0, -20.0, 1.0), "EPSG:5703")


def test_area_does_not_depend_on_the_input_crs() -> None:
    cell = _cell(-43.5, -21.8, 0.3)
    utm = sirgas2000_utm(-43.35, -21.65)
    in_utm = transform_geometry(cell, SIRGAS, utm)
    in_mercator = transform_geometry(cell, SIRGAS, WEB_MERCATOR)
    expected = area_m2(cell, SIRGAS)
    assert area_m2(in_utm, utm) == pytest.approx(expected, rel=1e-9)
    assert area_m2(in_mercator, WEB_MERCATOR) == pytest.approx(expected, rel=1e-9)


def test_naive_planar_areas_are_wrong_which_is_why_they_are_not_used() -> None:
    cell = _cell(-56.0, -30.0, 4.0)
    true_area = area_m2(cell, SIRGAS)
    mercator_planar = transform_geometry(cell, SIRGAS, WEB_MERCATOR).area
    assert mercator_planar / true_area - 1 > 0.25  # Rio Grande do Sul latitudes: about +29%


def test_holes_are_subtracted_and_multipolygons_summed() -> None:
    outer = _cell(-48.0, -16.0, 0.2)
    hole = _cell(-47.95, -15.95, 0.1)
    with_hole = Polygon(outer.exterior.coords, [hole.exterior.coords])
    assert area_m2(with_hole, SIRGAS) == pytest.approx(
        area_m2(outer, SIRGAS) - area_m2(hole, SIRGAS), rel=1e-9
    )
    other = _cell(-40.0, -10.0, 0.1)
    both = MultiPolygon([outer, other])
    assert area_m2(both, SIRGAS) == pytest.approx(
        area_m2(outer, SIRGAS) + area_m2(other, SIRGAS), rel=1e-12
    )


def test_ring_orientation_does_not_change_the_area() -> None:
    cell = _cell(-50.0, -20.0, 0.5)
    reversed_cell = Polygon(list(cell.exterior.coords)[::-1])
    assert area_m2(reversed_cell, SIRGAS) == pytest.approx(area_m2(cell, SIRGAS), rel=1e-12)


def test_area_ha_converts_units() -> None:
    cell = _cell(-50.0, -20.0, 0.1)
    assert area_ha(cell, SIRGAS) == pytest.approx(area_m2(cell, SIRGAS) / 10_000)


def test_area_of_empty_geometry_raises() -> None:
    with pytest.raises(GeometryError):
        area_m2(Polygon(), SIRGAS)


@given(
    lon=st.floats(min_value=-73.0, max_value=-36.0),
    lat=st.floats(min_value=-33.0, max_value=4.0),
    size=st.floats(min_value=0.001, max_value=0.8),
)
def test_area_is_positive_and_bounded_by_the_degree_formula(
    lon: float, lat: float, size: float
) -> None:
    cell = shapely.segmentize(box(lon, lat, lon + size, lat + size), size / 20)
    area = area_m2(cell, SIRGAS)
    # Upper bound: the cell at its widest latitude on a sphere of the equatorial radius.
    widest = math.cos(math.radians(min(abs(lat), abs(lat + size))))
    upper = (math.radians(size) * 6_378_137.0) ** 2 * widest * 1.01
    assert 0 < area <= upper


@given(
    lon=st.floats(min_value=-73.0, max_value=-36.0),
    lat=st.floats(min_value=-33.0, max_value=4.0),
    split=st.floats(min_value=0.1, max_value=0.9),
)
def test_area_is_additive(lon: float, lat: float, split: float) -> None:
    size = 0.5
    cell = shapely.segmentize(box(lon, lat, lon + size, lat + size), 0.01)
    cut = lon + size * split
    west = shapely.segmentize(box(lon, lat, cut, lat + size), 0.01)
    east = shapely.segmentize(box(cut, lat, lon + size, lat + size), 0.01)
    assert area_m2(west, SIRGAS) + area_m2(east, SIRGAS) == pytest.approx(
        area_m2(cell, SIRGAS), rel=1e-9
    )


# --- perimeter and centroid -------------------------------------------------
def test_perimeter_of_a_one_degree_cell_at_the_equator() -> None:
    # Two meridian arcs of 1 degree, the equator and the parallel at 1 degree N.
    expected = 2 * 110_574.4 + 111_319.5 + 111_302.6
    assert perimeter_m(box(0, 0, 1, 1), SIRGAS) == pytest.approx(expected, rel=1e-4)


def test_perimeter_counts_holes_and_every_part() -> None:
    outer = box(-44.0, -20.0, -43.0, -19.0)
    hole = box(-43.6, -19.6, -43.4, -19.4)
    with_hole = outer.difference(hole)
    two_parts = MultiPolygon([outer, box(-42.0, -20.0, -41.0, -19.0)])
    assert perimeter_m(with_hole, SIRGAS) == pytest.approx(
        perimeter_m(outer, SIRGAS) + perimeter_m(hole, SIRGAS)
    )
    assert perimeter_m(two_parts, SIRGAS) == pytest.approx(
        perimeter_m(outer, SIRGAS) + perimeter_m(box(-42.0, -20.0, -41.0, -19.0), SIRGAS)
    )


def test_perimeter_does_not_depend_on_the_input_crs() -> None:
    cell = box(-43.6, -21.9, -43.2, -21.6)
    projected = transform_geometry(cell, SIRGAS, "EPSG:31983")
    assert perimeter_m(projected, "EPSG:31983") == pytest.approx(
        perimeter_m(cell, SIRGAS), rel=1e-6
    )


def test_perimeter_needs_a_geodetic_datum() -> None:
    with pytest.raises(CRSError, match="no geodetic datum"):
        perimeter_m(box(0, 0, 1, 1), "EPSG:5703")


def test_centroid_of_a_symmetric_cell_is_its_center() -> None:
    lon, lat = centroid_lonlat(box(-44.0, -20.0, -43.0, -19.0), SIRGAS)
    assert lon == pytest.approx(-43.5, abs=1e-6)
    assert lat == pytest.approx(-19.5, abs=1e-3)  # equal-area weighting, not the midpoint


def test_centroid_weights_parts_by_area() -> None:
    big, small = box(-44.0, -20.0, -43.0, -19.0), box(-40.0, -20.0, -39.9, -19.9)
    lon, _ = centroid_lonlat(MultiPolygon([big, small]), SIRGAS)
    assert -43.5 < lon < -43.4
