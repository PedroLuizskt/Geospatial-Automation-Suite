from __future__ import annotations

import numpy as np
import pytest
from matplotlib.axes import Axes
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from matplotlib.patches import Polygon as PolygonPatch
from matplotlib.path import Path
from pyproj import CRS
from shapely.geometry import MultiPolygon, Polygon, box

from geosuite.core.cartography import ScaleBarSpec
from geosuite.rendering.cartography import (
    Extent,
    _axes_size_in,
    _crossing,
    draw_graticule,
    draw_north_arrow,
    draw_outline,
    draw_polygons,
    draw_scale_bar,
    polygon_path,
    scale_bar_labels,
)
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import IEF_TR

UTM_23S = CRS.from_epsg(31983)
# About 60 x 45 km around Juiz de Fora, east of the zone's central meridian.
EXTENT: Extent = (640_000.0, 700_000.0, 7_565_000.0, 7_610_000.0)


@pytest.fixture
def ax() -> Axes:
    figure = Figure(figsize=(8, 6))
    axes = figure.add_axes((0.1, 0.1, 0.8, 0.8))
    axes.set_xlim(EXTENT[0], EXTENT[1])
    axes.set_ylim(EXTENT[2], EXTENT[3])
    return axes


def test_path_holds_every_ring() -> None:
    with_hole = Polygon(box(0, 0, 10, 10).exterior, [box(4, 4, 6, 6).exterior])
    path = polygon_path(MultiPolygon([with_hole, box(20, 0, 21, 1)]))
    codes = np.asarray(path.codes).tolist()
    assert codes.count(Path.MOVETO) == 3
    assert codes.count(Path.CLOSEPOLY) == 3
    assert np.asarray(path.vertices).shape == (15, 2)


def test_outline_is_a_white_line_over_a_black_halo(ax: Axes) -> None:
    draw_outline(ax, box(650_000, 7_570_000, 690_000, 7_600_000), IEF_TR)
    (patch,) = ax.patches
    assert isinstance(patch, PathPatch)
    assert to_rgba(patch.get_facecolor())[3] == 0  # no fill
    assert patch.get_edgecolor()[:3] == (1.0, 1.0, 1.0)
    assert patch.get_joinstyle() == "round"
    assert len(patch.get_path_effects()) == 2


def test_polygons_are_filled(ax: Axes) -> None:
    draw_polygons(ax, [box(0, 0, 1, 1), box(2, 2, 3, 3)], "#d9d9d9", "#7f7f7f", linewidth=0.8)
    assert len(ax.patches) == 2
    assert ax.patches[0].get_linewidth() == pytest.approx(0.8)


class TestCrossing:
    xs = np.array([0.0, 10.0, 20.0])
    ys = np.array([0.0, 10.0, 30.0])

    def test_horizontal_level(self) -> None:
        assert _crossing(self.xs, self.ys, 20.0, "y") == pytest.approx(15.0)

    def test_vertical_level(self) -> None:
        assert _crossing(self.xs, self.ys, 5.0, "x") == pytest.approx(5.0)

    def test_no_crossing(self) -> None:
        assert _crossing(self.xs, self.ys, 99.0, "y") is None

    def test_flat_segment_is_skipped(self) -> None:
        assert _crossing(np.array([0.0, 1.0]), np.array([5.0, 5.0]), 5.0, "y") is None


def test_graticule_labels_meridians_and_parallels(ax: Axes) -> None:
    lons, lats = draw_graticule(ax, UTM_23S, EXTENT, IEF_TR, Language.PT_BR)
    assert lons
    assert lats
    xlabels = [label.get_text() for label in ax.get_xticklabels()]
    ylabels = [label.get_text() for label in ax.get_yticklabels()]
    assert xlabels
    assert all(text.endswith("O") for text in xlabels)
    assert all(text.endswith("S") for text in ylabels)
    assert len(ax.lines) == len(lons) + len(lats)
    assert ax.get_xlim() == (EXTENT[0], EXTENT[1])


@pytest.mark.parametrize(("width", "height"), [(60e3, 400e3), (400e3, 60e3)])
def test_tilted_lines_are_labeled_only_where_they_cross_the_frame(
    width: float, height: float
) -> None:
    # Acre (72 W, 9 S) in Brazil Albers: the graticule leans about 3 degrees, so on a
    # long narrow frame some meridians (or parallels) leave through the other edge.
    x, y = 2_996_000.0, 10_310_000.0
    extent = (x - width / 2, x + width / 2, y - height / 2, y + height / 2)
    axes = Figure().add_subplot()
    lons, lats = draw_graticule(axes, CRS.from_epsg(10857), extent, IEF_TR, Language.PT_BR)
    assert len(axes.get_xticks()) + len(axes.get_yticks()) < len(lons) + len(lats)


def test_graticule_in_english(ax: Axes) -> None:
    draw_graticule(ax, UTM_23S, EXTENT, IEF_TR, Language.EN)
    assert all(label.get_text().endswith("W") for label in ax.get_xticklabels())


@pytest.mark.parametrize(
    ("spec", "lang", "expected"),
    [
        (ScaleBarSpec(10_000.0, 4), Language.PT_BR, {0: "0", 2: "5", 4: "10 km"}),
        (ScaleBarSpec(2_500.0, 5), Language.PT_BR, {0: "0", 5: "2,5 km"}),
        (ScaleBarSpec(2_500.0, 5), Language.EN, {0: "0", 5: "2.5 km"}),
        (ScaleBarSpec(500.0, 4), Language.PT_BR, {0: "0", 2: "250", 4: "500 m"}),
    ],
)
def test_scale_bar_labels(spec: ScaleBarSpec, lang: Language, expected: dict[int, str]) -> None:
    assert scale_bar_labels(spec, lang) == expected


def test_scale_bar_measures_ground_distance(ax: Axes) -> None:
    spec, meters_per_unit = draw_scale_bar(ax, UTM_23S, EXTENT, IEF_TR, Language.PT_BR)
    assert spec == ScaleBarSpec(10_000.0, 4)
    assert meters_per_unit == pytest.approx(1.0, abs=1e-3)
    texts = [text.get_text() for text in ax.texts]
    assert texts == ["0", "5", "10 km"]
    assert len(ax.patches) == 1 + spec.segments


def test_scale_bar_caption(ax: Axes) -> None:
    draw_scale_bar(ax, UTM_23S, EXTENT, IEF_TR, Language.PT_BR, caption="1:166.000")
    assert "1:166.000" in [text.get_text() for text in ax.texts]


def test_north_arrow_follows_meridian_convergence(ax: Axes) -> None:
    angle = draw_north_arrow(ax, UTM_23S, EXTENT, IEF_TR)
    assert 0.5 < angle < 0.8  # east of 45 W in the southern hemisphere
    assert sum(isinstance(patch, PolygonPatch) for patch in ax.patches) == 2
    assert [text.get_text() for text in ax.texts] == ["N"]


def test_axes_size_in_inches(ax: Axes) -> None:
    assert _axes_size_in(ax) == pytest.approx((6.4, 4.8))
