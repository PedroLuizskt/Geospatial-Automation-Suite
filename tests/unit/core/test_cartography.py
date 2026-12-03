from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from geosuite.core.cartography import (
    GRATICULE_STEPS_DEG,
    MAX_TILE_ZOOM,
    ScaleBarSpec,
    fit_extent,
    format_angle,
    geodesic_extent_m,
    graticule_step,
    graticule_values,
    ground_meters_per_unit,
    nice_scale_bar,
    nominal_scale,
    tile_zoom,
    true_north_angle_deg,
)
from geosuite.exceptions import CRSError

UTM_23S = "EPSG:31983"
CENTRAL_MERIDIAN_X = 500_000.0
JUIZ_DE_FORA_Y = 7_590_000.0
PT_HEMISPHERES = ("L", "O", "N", "S")


class TestGroundScale:
    def test_utm_is_close_to_one_meter_per_unit(self) -> None:
        center = ground_meters_per_unit(UTM_23S, CENTRAL_MERIDIAN_X, JUIZ_DE_FORA_Y)
        edge = ground_meters_per_unit(UTM_23S, 820_000.0, JUIZ_DE_FORA_Y)
        assert center == pytest.approx(1 / 0.9996, rel=2e-5)  # k0 on the central meridian
        assert edge < center  # the scale factor grows away from the central meridian

    def test_geographic_crs_measures_a_degree(self) -> None:
        assert ground_meters_per_unit("EPSG:4674", -45.0, 0.0) == pytest.approx(
            111_319.49, rel=1e-6
        )

    def test_point_outside_the_domain_is_rejected(self) -> None:
        with pytest.raises(CRSError, match="outside the domain"):
            ground_meters_per_unit(UTM_23S, 1e9, 1e9)

    def test_crs_without_datum_is_rejected(self) -> None:
        with pytest.raises(CRSError, match="no geodetic datum"):
            ground_meters_per_unit("EPSG:5703", 0.0, 0.0)  # a vertical CRS


class TestTrueNorth:
    def test_zero_on_the_central_meridian(self) -> None:
        assert true_north_angle_deg(UTM_23S, CENTRAL_MERIDIAN_X, JUIZ_DE_FORA_Y) == pytest.approx(
            0.0, abs=1e-6
        )

    def test_sign_follows_the_side_of_the_central_meridian(self) -> None:
        east = true_north_angle_deg(UTM_23S, 700_000.0, JUIZ_DE_FORA_Y)
        west = true_north_angle_deg(UTM_23S, 300_000.0, JUIZ_DE_FORA_Y)
        assert east > 0 > west
        assert east == pytest.approx(-west, rel=1e-3)

    def test_northern_hemisphere_turns_the_other_way(self) -> None:
        # East of the central meridian, north of the equator: convergence = dlon * sin(lat).
        angle = true_north_angle_deg("EPSG:31976", 700_000.0, 300_000.0)  # UTM 22N, ~2.7 N
        assert -0.1 < angle < -0.07

    def test_continental_albers_leans_by_degrees(self) -> None:
        # 70 W, 9 S (Acre) in Brazil Albers, whose central meridian is 54 W.
        angle = true_north_angle_deg("EPSG:10857", 3_265_541.07, 10_287_126.13)
        assert angle == pytest.approx(-3.277, abs=1e-3)

    def test_point_outside_the_domain_is_rejected(self) -> None:
        with pytest.raises(CRSError, match="outside the domain"):
            true_north_angle_deg(UTM_23S, 1e9, 1e9)


class TestScaleBar:
    def test_ticks_split_the_length(self) -> None:
        assert ScaleBarSpec(10_000.0, 4).ticks_m == (0.0, 2_500.0, 5_000.0, 7_500.0, 10_000.0)

    @pytest.mark.parametrize(
        ("width", "fraction", "expected"),
        [
            (48_000, 0.25, ScaleBarSpec(10_000.0, 4)),
            (48_000, 0.1, ScaleBarSpec(2_500.0, 5)),
            (1_000, 0.25, ScaleBarSpec(250.0, 5)),
            (9, 0.25, ScaleBarSpec(2.0, 4)),
            (3_000_000, 0.22, ScaleBarSpec(500_000.0, 5)),
        ],
    )
    def test_round_lengths(self, width: float, fraction: float, expected: ScaleBarSpec) -> None:
        assert nice_scale_bar(width, fraction) == expected

    @given(st.floats(min_value=1.0, max_value=1e7), st.floats(min_value=0.05, max_value=1.0))
    def test_never_longer_than_asked_nor_shorter_than_a_fifth(
        self, width: float, fraction: float
    ) -> None:
        spec = nice_scale_bar(width, fraction)
        assert spec.length_m <= width * fraction * (1 + 1e-9)
        assert spec.length_m >= width * fraction / 5

    @pytest.mark.parametrize(("width", "fraction"), [(0, 0.25), (-1, 0.25), (100, 0), (100, 1.5)])
    def test_invalid_input(self, width: float, fraction: float) -> None:
        with pytest.raises(ValueError, match="positive"):
            nice_scale_bar(width, fraction)


class TestNominalScale:
    def test_three_significant_digits(self) -> None:
        assert nominal_scale(48_000, 0.29) == 166_000
        assert nominal_scale(1_234, 0.1) == 12_300

    def test_v1_bug_is_gone(self) -> None:
        # v1 divided by a fixed 0.20 m; a 24 in wide frame is 0.61 m.
        assert nominal_scale(48_000, 24 * 0.0254) == 78_700

    @pytest.mark.parametrize(("ground", "printed"), [(0, 0.2), (100, 0), (-5, 0.2)])
    def test_invalid_input(self, ground: float, printed: float) -> None:
        with pytest.raises(ValueError, match="positive"):
            nominal_scale(ground, printed)


class TestFitExtent:
    def test_widens_a_tall_box_to_the_frame(self) -> None:
        xmin, xmax, ymin, ymax = fit_extent((0, 0, 10, 20), aspect=2.0, pad_fraction=0.0)
        assert (xmax - xmin) / (ymax - ymin) == pytest.approx(2.0)
        assert (ymin, ymax) == (0.0, 20.0)
        assert (xmin + xmax) / 2 == pytest.approx(5.0)

    def test_heightens_a_wide_box_and_pads(self) -> None:
        xmin, xmax, ymin, ymax = fit_extent((0, 0, 100, 10), aspect=1.0, pad_fraction=0.1)
        assert (xmin, xmax) == (-10.0, 110.0)
        assert ymax - ymin == pytest.approx(120.0)

    def test_a_vertical_line_has_an_extent(self) -> None:
        xmin, xmax, ymin, ymax = fit_extent((5, 0, 5, 10), aspect=1.0)
        assert xmax - xmin == pytest.approx(ymax - ymin)

    @pytest.mark.parametrize(
        ("bounds", "aspect"), [((0, 0, 1, 1), 0.0), ((0, 0, 0, 0), 1.0), ((2, 0, 1, 1), 1.0)]
    )
    def test_invalid_input(self, bounds: tuple[float, float, float, float], aspect: float) -> None:
        with pytest.raises(ValueError, match="positive aspect"):
            fit_extent(bounds, aspect)


class TestGraticule:
    @pytest.mark.parametrize(
        ("span", "expected"),
        [(0.5, 1 / 6), (1.0, 0.25), (30.0, 10.0), (400.0, 30.0), (1e-4, 1 / 3600)],
    )
    def test_step(self, span: float, expected: float) -> None:
        assert graticule_step(span) == pytest.approx(expected)

    def test_steps_are_whole_seconds(self) -> None:
        assert all(math.isclose(step * 3600, round(step * 3600)) for step in GRATICULE_STEPS_DEG)

    @pytest.mark.parametrize(("span", "lines"), [(0, 5), (-1, 5), (1, 0)])
    def test_invalid_step_input(self, span: float, lines: int) -> None:
        with pytest.raises(ValueError, match="positive"):
            graticule_step(span, lines)

    def test_values_are_multiples_inside_the_range(self) -> None:
        values = graticule_values(-43.62, -43.08, 1 / 6)
        assert values == pytest.approx([-43.5, -43 - 1 / 3, -43 - 1 / 6])

    def test_values_include_exact_bounds(self) -> None:
        assert graticule_values(-44.0, -42.0, 1.0) == [-44.0, -43.0, -42.0]


class TestFormatAngle:
    @pytest.mark.parametrize(
        ("value", "axis", "expected"),
        [
            (-43.0, "lon", "43°W"),
            (-21.75, "lat", "21°45'S"),
            (-43.4083333, "lon", "43°24'30\"W"),
            (2.5, "lat", "2°30'N"),
            (10.0, "lon", "10°E"),
            (0.0, "lat", "0°"),
            (-0.0001, "lon", "0°W"),
        ],
    )
    def test_degrees_minutes_seconds(self, value: float, axis: str, expected: str) -> None:
        assert format_angle(value, axis, ("E", "W", "N", "S")) == expected  # type: ignore[arg-type]

    def test_portuguese_hemispheres(self) -> None:
        assert format_angle(-43.5, "lon", PT_HEMISPHERES) == "43°30'O"
        assert format_angle(12.0, "lon", PT_HEMISPHERES) == "12°L"

    def test_rounding_carries_into_minutes(self) -> None:
        assert format_angle(-21.99999, "lat") == "22°S"


class TestTileZoom:
    def test_matches_the_print_resolution(self) -> None:
        assert tile_zoom((70_000, 50_000), 11.0, -21.8) == 12
        assert tile_zoom((70_000, 50_000), 16.5, -21.8) == 13  # bigger paper, finer tiles

    def test_limits_the_number_of_tiles(self) -> None:
        assert tile_zoom((70_000, 50_000), 11.0, -21.8, max_tiles=10) < 12
        assert tile_zoom((1e8, 1e8), 10.0, 0.0, max_tiles=1) == 0

    def test_never_beyond_the_deepest_zoom(self) -> None:
        assert tile_zoom((10, 10), 10.0, 0.0) == MAX_TILE_ZOOM

    @pytest.mark.parametrize(
        ("size", "width", "dpi"), [((0, 1), 10.0, 150.0), ((1, 1), 0.0, 150.0), ((1, 1), 1.0, 0.0)]
    )
    def test_invalid_input(self, size: tuple[float, float], width: float, dpi: float) -> None:
        with pytest.raises(ValueError, match="positive"):
            tile_zoom(size, width, -20.0, dpi=dpi)


def test_geodesic_extent_shrinks_with_latitude() -> None:
    equator = geodesic_extent_m((-44.0, -0.5, -43.0, 0.5))
    south = geodesic_extent_m((-44.0, -30.5, -43.0, -29.5))
    assert equator[0] == pytest.approx(111_319, rel=1e-4)
    assert south[0] == pytest.approx(equator[0] * math.cos(math.radians(30)), rel=3e-3)
    assert south[1] == pytest.approx(equator[1], rel=3e-3)
