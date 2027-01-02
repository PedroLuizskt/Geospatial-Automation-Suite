from __future__ import annotations

import io
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace

import pytest
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from PIL import Image
from pyproj import CRS
from shapely.geometry import box

from geosuite.core.cartography import METERS_PER_INCH
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.layout import (
    MainMap,
    MapFrame,
    MapSheet,
    SidePanel,
    scale_text,
    share_slack,
)
from geosuite.rendering.panels import PanelBox, TablePanel, TitlePanel
from geosuite.rendering.styles import PaperSize, SheetStyle

UTM_23S = CRS.from_epsg(31983)
OUTLINE = box(650_000, 7_570_000, 690_000, 7_600_000)  # 40 x 30 km


@dataclass(frozen=True)
class FixedPanel:
    """A panel that needs a fixed height and records how it was drawn."""

    need: float
    cap: float | None = None
    shrinks: bool = False

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        del width_in, style
        return self.need * scale if self.shrinks else self.need

    def max_height(self, width_in: float, style: SheetStyle, scale: float) -> float | None:
        del width_in, style, scale
        return self.cap

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        del figure, style, scale
        ax.text(box.left, box.top, f"{box.height:.3f}")


def no_panels(_frame: MapFrame) -> Sequence[SidePanel]:
    return []


class TestShareSlack:
    def test_weights_and_caps(self) -> None:
        assert share_slack([10, 10], [1, 1], [None, 12], 10) == [18.0, 12.0]

    def test_zero_weights_share_equally(self) -> None:
        assert share_slack([10, 10], [0, 0], [None, None], 4) == [12.0, 12.0]

    def test_weighted_panels_first_then_the_others(self) -> None:
        assert share_slack([10, 10, 10], [0, 3, 0], [None, 11, None], 9) == [14.0, 11.0, 14.0]

    def test_all_capped_still_fills_the_column(self) -> None:
        heights = share_slack([10, 10], [1, 1], [11, 11], 10)
        assert sum(heights) == pytest.approx(30.0)

    def test_no_slack(self) -> None:
        assert share_slack([5, 6], [1, 1], [None, None], 0) == [5.0, 6.0]


class TestBoxes:
    @pytest.mark.parametrize("paper", list(PaperSize))
    def test_everything_inside_the_page(self, paper: PaperSize) -> None:
        width, height = paper.size_in
        boxes = MapSheet(paper).boxes()
        for item in (boxes.map_panel, boxes.map_axes, boxes.column):
            assert item.left > 0
            assert item.bottom > 0
            assert item.left + item.width < width
            assert item.top < height
        assert boxes.map_panel.left + boxes.map_panel.width < boxes.column.left
        assert boxes.map_axes.left > boxes.map_panel.left

    def test_style_follows_the_paper(self) -> None:
        a3, ief = MapSheet(PaperSize.A3), MapSheet(PaperSize.IEF_TR)
        assert ief.style.body_size > a3.style.body_size


class TestFitColumn:
    column = PanelBox(0, 0, 4, 10)  # 720 pt high

    def test_empty_column(self) -> None:
        assert MapSheet().fit_column([], self.column, 0.1) == (1.0, [])

    def test_slack_goes_to_growing_panels(self) -> None:
        panels = [SidePanel(FixedPanel(100)), SidePanel(FixedPanel(100), grow=1.0)]
        scale, heights = MapSheet().fit_column(panels, self.column, gap=0.0)
        assert scale == 1.0
        assert [round(h * 72) for h in heights] == [100, 620]

    def test_overflow_shrinks_the_fonts_quietly(self, caplog: pytest.LogCaptureFixture) -> None:
        panels = [SidePanel(FixedPanel(400, shrinks=True)) for _ in range(2)]
        with caplog.at_level(logging.INFO, logger="geosuite"):
            scale, heights = MapSheet().fit_column(panels, self.column, gap=0.0)
        assert scale == 0.9
        assert sum(heights) == pytest.approx(10.0)
        assert "[INFO]" not in caplog.text  # records, not formatted lines
        assert caplog.records[-1].levelno == logging.INFO

    def test_large_reduction_is_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        panels = [SidePanel(FixedPanel(500, shrinks=True)) for _ in range(2)]
        with caplog.at_level(logging.INFO, logger="geosuite"):
            scale, _ = MapSheet().fit_column(panels, self.column, gap=0.0)
        assert scale == pytest.approx(0.7)
        assert caplog.records[-1].levelno == logging.WARNING

    def test_impossible_fit_compresses_the_panels(self, caplog: pytest.LogCaptureFixture) -> None:
        panels = [SidePanel(FixedPanel(600)) for _ in range(2)]
        with caplog.at_level(logging.WARNING, logger="geosuite"):
            scale, heights = MapSheet().fit_column(panels, self.column, gap=0.0)
        assert scale == pytest.approx(0.6)
        assert heights == pytest.approx([5.0, 5.0])
        assert "does not fit" in caplog.text


class TestRender:
    def test_needs_something_to_frame(self) -> None:
        with pytest.raises(ValueError, match="at least one outline"):
            MapSheet().render(MainMap(UTM_23S, ()), no_panels)

    def test_frame_measures_the_printed_scale(self) -> None:
        sheet = MapSheet(PaperSize.A4)
        main = MainMap(UTM_23S, (OUTLINE,), context_lines=(OUTLINE,), basemap=Basemap.NONE)
        rendered = sheet.render(main, no_panels)
        frame = rendered.frame
        assert tuple(rendered.figure.get_size_inches()) == pytest.approx(PaperSize.A4.size_in)
        ground_width, ground_height = frame.ground_size_m
        printed_width, printed_height = frame.printed_size_in
        assert ground_width / ground_height == pytest.approx(printed_width / printed_height)
        expected = ground_width / (printed_width * METERS_PER_INCH)
        assert frame.scale_denominator == pytest.approx(expected, rel=5e-3)
        assert frame.attribution is None
        assert frame.tile_zoom is None
        assert 0 < frame.north_angle_deg < 1
        assert rendered.font_scale == 1.0
        assert rendered.panel_heights_in == ()

    @pytest.mark.parametrize("paper", [PaperSize.A4, PaperSize.A3, PaperSize.IEF_TR])
    def test_window_is_the_frame_drawn_later(self, paper: PaperSize) -> None:
        sheet = MapSheet(paper)
        main = MainMap(UTM_23S, (OUTLINE, box(700_000, 7_560_000, 710_000, 7_570_000)))
        window = sheet.window(main)
        rendered = sheet.render(replace(main, basemap=Basemap.NONE), no_panels)
        assert window.extent == rendered.frame.extent
        assert window.size_in == rendered.frame.printed_size_in
        xmin, xmax, ymin, ymax = window.extent
        assert xmin < 650_000
        assert xmax > 710_000
        assert ymin < 7_560_000
        assert ymax > 7_600_000

    def test_window_needs_something_to_frame(self) -> None:
        with pytest.raises(ValueError, match="at least one outline"):
            MapSheet().window(MainMap(UTM_23S, ()))

    def test_panels_receive_the_frame_and_fill_the_column(self) -> None:
        seen: list[MapFrame] = []

        def panels(frame: MapFrame) -> list[SidePanel]:
            seen.append(frame)
            return [
                SidePanel(TitlePanel("MAPA", ("Teste",)), grow=1.0),
                SidePanel(TablePanel("ESCALA", (("Escala", f"1:{frame.scale_denominator}"),))),
            ]

        sheet = MapSheet(PaperSize.A3, lang=Language.EN)
        rendered = sheet.render(MainMap(UTM_23S, (OUTLINE,), basemap=Basemap.NONE), panels)
        boxes = sheet.boxes()
        assert seen == [rendered.frame]
        total = sum(rendered.panel_heights_in) + boxes.gap
        assert total == pytest.approx(boxes.column.height)

    def test_basemap_zoom_comes_from_the_print_resolution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        requested: list[int | None] = []

        def fake_basemap(_ax: Axes, _crs: CRS, basemap: Basemap, **options: object) -> str:
            zoom = options["zoom"]
            requested.append(zoom if isinstance(zoom, int) else None)
            return f"Tiles {basemap.value}"

        monkeypatch.setattr(layout, "add_basemap", fake_basemap)
        rendered = MapSheet().render(MainMap(UTM_23S, (OUTLINE,)), no_panels)
        assert rendered.frame.attribution == "Tiles esri"
        assert rendered.frame.tile_zoom == requested[0]
        assert requested[0] is not None
        assert 11 <= requested[0] <= 13

    def test_failed_basemap_reports_no_zoom(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(layout, "add_basemap", lambda *_args, **_options: None)
        rendered = MapSheet().render(MainMap(UTM_23S, (OUTLINE,)), no_panels)
        assert rendered.frame.tile_zoom is None

    def test_png_keeps_the_exact_paper_size(self) -> None:
        rendered = MapSheet(PaperSize.A4).render(
            MainMap(UTM_23S, (OUTLINE,), basemap=Basemap.NONE), no_panels
        )
        buffer = io.BytesIO()
        rendered.figure.savefig(buffer, format="png", dpi=20)
        width, height = PaperSize.A4.size_in
        with Image.open(buffer) as image:
            assert image.size == (int(width * 20), int(height * 20))


def test_scale_text() -> None:
    frame = (
        MapSheet(PaperSize.A4)
        .render(MainMap(UTM_23S, (OUTLINE,), basemap=Basemap.NONE), no_panels)
        .frame
    )
    text = scale_text(frame, PaperSize.A4, Language.PT_BR)
    assert text.startswith("1:")
    assert text.endswith("(impresso em A4)")
    assert "." in text  # Portuguese thousands separator
