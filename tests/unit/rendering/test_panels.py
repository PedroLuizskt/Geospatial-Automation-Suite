from __future__ import annotations

import pytest
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from pyproj import CRS
from shapely.geometry import box

from geosuite.rendering.panels import (
    INSET_MIN_HEIGHT_PT,
    InsetMap,
    LegendItem,
    LegendPanel,
    LocatorPanel,
    PanelBox,
    Symbol,
    TablePanel,
    TitlePanel,
    draw_inset,
    wrap,
)
from geosuite.rendering.styles import IEF_TR

ALBERS = CRS.from_epsg(10857)
BOX = PanelBox(left=12.0, bottom=1.0, width=4.0, height=3.0)
STATE = box(-51.0, -23.0, -40.0, -14.0)
TOWN = box(-43.4, -21.8, -43.3, -21.7)


@pytest.fixture
def page() -> tuple[Figure, Axes]:
    figure = Figure(figsize=(16.5, 11.7))
    ax = figure.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    return figure, ax


def texts(ax: Axes) -> list[str]:
    return [text.get_text() for text in ax.texts]


class TestWrap:
    def test_splits_on_words(self) -> None:
        assert wrap("Malha municipal do IBGE", 100, 10, 0.6) == ["Malha municipal", "do IBGE"]
        assert wrap("Malha municipal do IBGE", 60, 10, 0.6) == ["Malha", "municipal", "do IBGE"]

    def test_keeps_explicit_breaks_and_empty_text(self) -> None:
        assert wrap("a\nb", 500, 10, 0.6) == ["a", "b"]
        assert wrap("", 500, 10, 0.6) == [""]

    def test_cuts_words_longer_than_a_line(self) -> None:
        assert all(len(line) <= 8 for line in wrap("x" * 20, 10, 10, 0.6))


def test_panel_box_geometry() -> None:
    assert BOX.top == 4.0
    assert (BOX.width_pt, BOX.height_pt) == (288.0, 216.0)


class TestTitlePanel:
    panel = TitlePanel("MAPA DE LOCALIZAÇÃO", ("Juiz de Fora/MG", "Município | 3136702"))

    def test_height_grows_with_the_font_scale(self) -> None:
        small = self.panel.required_height(4.0, IEF_TR, 0.6)
        normal = self.panel.required_height(4.0, IEF_TR, 1.0)
        assert 0 < small < normal
        assert self.panel.max_height(4.0, IEF_TR, 1.0) is None

    def test_draws_frame_and_centered_lines(self, page: tuple[Figure, Axes]) -> None:
        figure, ax = page
        self.panel.draw(figure, ax, BOX, IEF_TR, 1.0)
        assert texts(ax) == ["MAPA DE LOCALIZAÇÃO", "Juiz de Fora/MG", "Município | 3136702"]
        assert all(text.get_horizontalalignment() == "center" for text in ax.texts)
        assert len(ax.patches) == 1  # the frame


class TestTablePanel:
    rows = (("Área", "143.575,0 ha"), ("Limites", "IBGE - API de Malhas v3, " * 4))

    def test_rows_are_aligned_and_long_values_wrap(self, page: tuple[Figure, Axes]) -> None:
        figure, ax = page
        TablePanel("QUADRO", self.rows).draw(figure, ax, BOX, IEF_TR, 1.0)
        lines = texts(ax)
        assert lines[0] == "QUADRO"
        assert lines[1] == "Área    : 143.575,0 ha"
        assert lines[2].startswith("Limites : IBGE")
        assert len(lines) > 3
        assert all(line.startswith(" " * 10) for line in lines[3:])

    def test_more_rows_need_more_room(self) -> None:
        short = TablePanel("QUADRO", self.rows[:1]).required_height(4.0, IEF_TR, 1.0)
        long = TablePanel("QUADRO", self.rows).required_height(4.0, IEF_TR, 1.0)
        assert long > short

    def test_heading_only(self, page: tuple[Figure, Axes]) -> None:
        figure, ax = page
        TablePanel("VAZIO", ()).draw(figure, ax, BOX, IEF_TR, 1.0)
        assert texts(ax) == ["VAZIO"]


def test_legend_draws_every_symbol_and_the_note(page: tuple[Figure, Axes]) -> None:
    figure, ax = page
    items = (
        LegendItem("Limite", Symbol.OUTLINE),
        LegendItem("Limites estaduais", Symbol.LINE, edgecolor="#f2c14e"),
        LegendItem("Coordenadas", Symbol.DOTTED),
        LegendItem("Unidades da Federação", Symbol.FILL, facecolor="#d9d9d9"),
    )
    panel = LegendPanel("CONVENÇÕES", items, note="Sem mapa de fundo")
    panel.draw(figure, ax, BOX, IEF_TR, 1.0)
    assert texts(ax) == [
        "CONVENÇÕES",
        "Limite",
        "Limites estaduais",
        "Coordenadas",
        "Unidades da Federação",
        "Sem mapa de fundo",
    ]
    assert ax.texts[-1].get_fontstyle() == "italic"
    # frame + 3 rectangles (outline) + background (line) + background (dotted) + fill
    assert len(ax.patches) == 7
    # heading rule + solid line + dotted line
    assert len([line for line in ax.lines if isinstance(line, Line2D)]) == 3
    assert panel.required_height(4.0, IEF_TR, 1.0) < BOX.height_pt


def test_legend_draws_rivers_by_width_and_points(page: tuple[Figure, Axes]) -> None:
    figure, ax = page
    items = (
        LegendItem("Ordem 1", Symbol.LINE, edgecolor="#9ecae1", linewidth=0.5),
        LegendItem("Ordem 4", Symbol.LINE, edgecolor="#2171b5", linewidth=1.1),
        LegendItem("Nascente", Symbol.POINT, facecolor="#41b6c4", edgecolor="#08306b"),
    )
    LegendPanel("REDE", items).draw(figure, ax, BOX, IEF_TR, 1.0)
    widths = [line.get_linewidth() for line in ax.lines if isinstance(line, Line2D)]
    assert widths[1:3] == [0.5, 1.1]
    (marker,) = [line for line in ax.lines if line.get_marker() == "o"]
    assert marker.get_markerfacecolor() == "#41b6c4"


def test_legend_without_note(page: tuple[Figure, Axes]) -> None:
    figure, ax = page
    LegendPanel("LEGEND", (LegendItem("Area", Symbol.FILL),)).draw(figure, ax, BOX, IEF_TR, 1.0)
    assert texts(ax) == ["LEGEND", "Area"]


class TestLocatorPanel:
    def maps(self) -> tuple[InsetMap, ...]:
        brazil = InsetMap("Brasil", ALBERS, (STATE, box(-60, -10, -50, 0)), (STATE,))
        state = InsetMap("Minas Gerais", ALBERS, (STATE,), (TOWN,), frame=(STATE,))
        return (brazil, state)

    def test_one_axes_per_map_with_captions(self, page: tuple[Figure, Axes]) -> None:
        figure, ax = page
        LocatorPanel("SITUAÇÃO", self.maps()).draw(figure, ax, BOX, IEF_TR, 1.0)
        assert len(figure.axes) == 3
        assert texts(ax) == ["SITUAÇÃO", "Brasil", "Minas Gerais"]

    def test_heading_only_without_maps(self, page: tuple[Figure, Axes]) -> None:
        figure, ax = page
        LocatorPanel("SITUAÇÃO", ()).draw(figure, ax, BOX, IEF_TR, 1.0)
        assert len(figure.axes) == 1

    def test_height_limits(self) -> None:
        panel = LocatorPanel("SITUAÇÃO", self.maps())
        minimum = panel.required_height(4.0, IEF_TR, 1.0)
        maximum = panel.max_height(4.0, IEF_TR, 1.0)
        assert maximum is not None
        assert minimum > INSET_MIN_HEIGHT_PT
        assert maximum > minimum


class TestInset:
    def test_small_highlight_gets_a_dot(self) -> None:
        ax = Figure().add_subplot()
        draw_inset(ax, InsetMap("MG", ALBERS, (STATE,), (TOWN,), frame=(STATE,)), IEF_TR, 1.0)
        assert len(ax.patches) == 2
        assert [line.get_marker() for line in ax.lines] == ["o"]
        assert ax.get_xticks().size == 0

    def test_large_highlight_has_no_dot_and_frames_the_context(self) -> None:
        ax = Figure().add_subplot()
        draw_inset(ax, InsetMap("Brasil", ALBERS, (STATE,), (STATE,)), IEF_TR, 0.5)
        assert not ax.lines
        xmin, xmax = ax.get_xlim()
        ymin, ymax = ax.get_ylim()
        assert (xmax - xmin) / (ymax - ymin) == pytest.approx(0.5)

    def test_highlight_alone_frames_itself(self) -> None:
        ax = Figure().add_subplot()
        draw_inset(ax, InsetMap("Área", ALBERS, (), (STATE,)), IEF_TR, 1.0)
        assert len(ax.patches) == 1

    def test_nothing_to_draw(self) -> None:
        ax = Figure().add_subplot()
        draw_inset(ax, InsetMap("Vazio", ALBERS), IEF_TR, 1.0)
        assert not ax.patches
        assert ax.get_xlim() == (0.0, 1.0)
