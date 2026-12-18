"""Map layers, panels and summary pages of the vector theme reports."""

from __future__ import annotations

import numpy as np
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection, PatchCollection, PathCollection
from matplotlib.figure import Figure
from pyproj import CRS
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon, box

from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.territory import UF, Municipality
from geosuite.domain.vector_themes.base import MAX_MAP_CLASSES, OTHER_COLOR
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY, MAX_ORDER
from geosuite.domain.vector_themes.results import (
    DomainLength,
    DrainageResult,
    OrderLength,
    RiverLength,
    VectorThemeResult,
)
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.domain.vector_themes.vegetation import BIOMES, VEGETATION
from geosuite.rendering.labels import Language
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import Symbol, TitlePanel
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.vectors import (
    MAX_KEY_CHARS,
    STRAHLER_COLORS,
    LineLayer,
    PointLayer,
    PolygonLayer,
    areas_rows,
    class_colors,
    drainage_legend_panel,
    drainage_notes_panel,
    drainage_rivers_panel,
    drainage_statistics_panel,
    draw_order_lengths,
    draw_rivers,
    draw_table_shares,
    fast_polygon_path,
    map_classes,
    render_drainage_summary,
    render_vector_summary,
    scale_text,
    short_name,
    simplify_tolerance,
    strahler_style,
    vector_areas_panel,
    vector_legend_panel,
    vector_notes_panel,
    vector_statistics_panel,
)

PT, EN = Language.PT_BR, Language.EN
JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
UTM = CRS.from_epsg(31983)
EXTENT = (0.0, 10_000.0, 0.0, 10_000.0)


def table(title: str, *areas: float) -> ClassAreaTable:
    return ClassAreaTable(
        title=title,
        rows=tuple(
            ClassArea(class_id=number, label=f"Classe {number}", area_ha=area, color="#336699")
            for number, area in enumerate(areas, start=1)
        ),
    )


def vector_result(
    *areas: float, region: float = 100.0, secondary: bool = False
) -> VectorThemeResult:
    return VectorThemeResult(
        unit=JUIZ_DE_FORA,
        theme="vegetation",
        edition="1:250.000, 2017",
        scale=250_000,
        classes=table("vegetation", *areas),
        secondary=table("vegetation-secondary", 70.0, 30.0) if secondary else None,
        features_read=7,
        region_area_ha=region,
    )


def drainage_result(**changes: object) -> DrainageResult:
    result = DrainageResult(
        unit=JUIZ_DE_FORA,
        theme="hydrography",
        edition="BHO 2017 5k",
        network="5k",
        length_km=120.0,
        springs=12,
        stretches=40,
        orders=(
            OrderLength(order=0, length_km=5.0, stretches=2),
            OrderLength(order=1, length_km=60.0, stretches=25),
            OrderLength(order=3, length_km=0.0, stretches=0),
            OrderLength(order=MAX_ORDER, length_km=55.0, stretches=13),
        ),
        rivers=(RiverLength(name="Rio Paraibuna", length_km=50.0, order=MAX_ORDER),),
        domains=(DomainLength(domain="Federal", length_km=50.0),),
        region_area_ha=14_400.0,
    )
    return result.model_copy(update=changes)


def axes() -> Axes:
    figure = Figure(figsize=(8, 6))
    ax = figure.add_subplot()
    ax.set_xlim(0, 10_000)
    ax.set_ylim(0, 10_000)
    return ax


def all_text(ax: Axes) -> str:
    texts = [ax.get_title(loc="left"), *(item.get_text() for item in ax.texts)]
    texts += [tick.get_text() for tick in (*ax.get_xticklabels(), *ax.get_yticklabels())]
    return " ".join(texts)


# --- map layers -----------------------------------------------------------------------------


def test_simplification_follows_the_print_scale() -> None:
    assert simplify_tolerance((0.0, 25_400.0, 0.0, 1.0), (10.0, 5.0)) == 10.0


def test_polygon_paths_keep_holes_and_parts() -> None:
    ring = Polygon(box(0, 0, 10, 10).exterior, [box(4, 4, 6, 6).exterior])
    two = MultiPolygon([box(0, 0, 1, 1), box(2, 2, 3, 3)])
    assert np.shape(fast_polygon_path(ring).vertices) == (10, 2)
    assert np.shape(fast_polygon_path(two).vertices) == (10, 2)


def test_polygon_layer_fills_each_piece_with_its_color() -> None:
    ax = axes()
    PolygonLayer((), ()).draw(ax, UTM, EXTENT, (8.0, 6.0))
    assert not ax.collections
    flat = Polygon([(5000, 5000), (6000, 5000), (7000, 5000)])
    layer = PolygonLayer(
        (box(0, 0, 4000, 4000), flat, box(5000, 0, 9000, 4000)), ("#ff0000", "#00ff00", "#0000ff")
    )
    layer.draw(ax, UTM, EXTENT, (8.0, 6.0))
    (collection,) = ax.collections
    assert isinstance(collection, PatchCollection)
    assert len(collection.get_paths()) == 2  # the flat piece has no area to fill


def test_stretches_are_styled_by_order_with_a_halo() -> None:
    assert strahler_style(0) == strahler_style(1)
    assert strahler_style(20) == (STRAHLER_COLORS[-1], strahler_style(MAX_ORDER)[1])
    ax = axes()
    LineLayer((), ()).draw(ax, UTM, EXTENT, (8.0, 6.0))
    assert not ax.collections
    lines = (
        LineString([(0, 0), (5000, 5000)]),
        MultiLineString([[(0, 5000), (2000, 5000)], [(3000, 5000), (6000, 5000)]]),
        LineString([(100, 100), (100, 100)]),
    )
    LineLayer(lines, (3, 1, 2)).draw(ax, UTM, EXTENT, (8.0, 6.0))
    halo, rivers = ax.collections
    assert isinstance(rivers, LineCollection)
    assert len(rivers.get_segments()) == 3
    assert np.ravel(rivers.get_linewidth())[-1] == strahler_style(3)[1]  # highest order drawn last
    assert halo.get_zorder() < rivers.get_zorder()


def test_springs_are_points() -> None:
    ax = axes()
    PointLayer(()).draw(ax, UTM, EXTENT, (8.0, 6.0))
    assert not ax.collections
    PointLayer((Point(1, 1), Point(2, 2))).draw(ax, UTM, EXTENT, (8.0, 6.0))
    (springs,) = ax.collections
    assert isinstance(springs, PathCollection)
    assert np.shape(springs.get_offsets()) == (2, 2)


# --- polygon themes -----------------------------------------------------------------------------


def test_small_classes_share_one_color_on_the_map() -> None:
    few = vector_result(60.0, 40.0)
    assert map_classes(few)[1] == []
    assert len(vector_legend_panel(few, SOILS, EN, None).items) == 2
    many = vector_result(*range(30, 30 - MAX_MAP_CLASSES - 3, -1))
    shown, others = map_classes(many)
    assert len(shown) == MAX_MAP_CLASSES - 1
    assert len(others) == 4
    colors = class_colors(many)
    assert colors[others[0].class_id] == OTHER_COLOR
    assert colors[shown[0].class_id] == "#336699"
    legend = vector_legend_panel(many, VEGETATION, PT, "Sem mapa de fundo")
    assert legend.items[-1].label.startswith("Outras classes (4) - ")
    assert legend.heading == "TIPOS DE VEGETAÇÃO E USOS"
    assert all(item.symbol is Symbol.FILL for item in legend.items)


def test_statistics_and_scale() -> None:
    assert scale_text(250_000, PT) == "1:250.000"
    assert scale_text(250_000, EN) == "1:250,000"
    panel = vector_statistics_panel(vector_result(60.0, 30.0), SOILS, PT, "EPSG:31983")
    rows = dict(panel.rows)
    assert rows["Área mapeada"] == "90,0 ha (90,0%)"
    assert rows["Classe predominante"] == "Classe 1 (66,7%)"
    assert rows["Escala do mapeamento"] == "1:250.000"
    assert rows["Feições lidas"] == "7"
    assert rows["CRS do mapa"] == "EPSG:31983"
    empty = dict(vector_statistics_panel(vector_result(), SOILS, EN).rows)
    assert "Dominant class" not in empty
    assert "Map CRS" not in empty


def test_areas_table_cuts_long_names_and_sums_the_rest() -> None:
    long = "Re - Florestamento/Reflorestamento com Eucaliptos"
    assert short_name(long) == long[: MAX_KEY_CHARS - 1].rstrip() + "…"
    assert short_name("Latossolo") == "Latossolo"
    unit, rows = areas_rows(table("t", 2_000_000.0, 1_000_000.0, 1_000.0), PT, limit=2)
    assert unit == "mil ha"
    assert rows == (
        ("Classe 1", "2.000 (66,6%)"),
        ("Outras classes (2)", "1.001 (33,4%)"),
    )
    filled = vector_areas_panel(vector_result(60.0, 40.0), PT)
    assert filled.rows == (("Classe 1", "60 (60,0%)"), ("Classe 2", "40 (40,0%)"))
    panel = vector_areas_panel(vector_result(), EN)
    assert panel.rows == (("No data in the unit", "-"),)
    assert panel.heading == "AREA BY CLASS (ha)"


def test_notes_explain_gaps_grouped_classes_and_names() -> None:
    gap = vector_notes_panel(vector_result(50.0, region=100.0), SOILS, PT)
    assert any("50,0%" in note for _, note in gap.rows)
    full = vector_notes_panel(vector_result(100.0), SOILS, PT)
    assert len(full.rows) == len(gap.rows) - 1
    many = vector_result(*range(30, 30 - MAX_MAP_CLASSES - 3, -1), region=10.0)
    english = vector_notes_panel(many, BIOMES, EN)
    assert any("4 smaller classes" in note for _, note in english.rows)
    assert "IBGE publishes" in english.rows[-1][1]


def test_share_charts() -> None:
    ax = axes()
    draw_table_shares(ax, None, "Vazio", IEF_TR, PT)
    assert "Sem dados" in all_text(ax)
    ax = axes()
    draw_table_shares(ax, table("t", *range(20, 5, -1)), "Classes", IEF_TR, EN, max_bars=5)
    assert "Other classes (11)" in all_text(ax)
    assert len(ax.patches) == 5


def test_vector_summary_pages() -> None:
    sheet = MapSheet(PaperSize.A4, style=IEF_TR, lang=PT)
    panels = [SidePanel(TitlePanel("VEGETAÇÃO - RESUMO"), grow=1.0)]
    figure, scale = render_vector_summary(
        vector_result(60.0, 40.0, secondary=True), VEGETATION, sheet, panels
    )
    titles = [ax.get_title(loc="left") for ax in figure.axes]
    assert "Vegetação pretérita (% da área mapeada)" in titles
    assert scale > 0
    figure, _ = render_vector_summary(vector_result(60.0, 40.0), SOILS, sheet, panels)
    assert len([ax for ax in figure.axes if ax.get_title(loc="left")]) == 1


# --- drainage -------------------------------------------------------------------------------------


def test_drainage_legend_lists_orders_and_springs() -> None:
    legend = drainage_legend_panel(drainage_result(), PT, None)
    labels = [item.label for item in legend.items]
    assert labels[0].startswith("Sem ordem - 5,0 km")
    assert labels[1].startswith("Ordem 1 - 60,0 km (50,0%)")
    assert labels[2].startswith(f"Ordem {MAX_ORDER} ou maior")
    assert labels[-1] == "Nascente (12)"
    assert legend.items[-1].symbol is Symbol.POINT
    assert len(labels) == 4  # order 3 has no length


def test_drainage_tables() -> None:
    rows = dict(drainage_statistics_panel(drainage_result(), PT, "EPSG:31983").rows)
    assert rows["Densidade de drenagem"] == "0,83 km/km²"
    assert rows["Densidade de nascentes"] == "0,083 /km²"
    assert rows["Domínio Federal"] == "50,0 km (41,7%)"
    assert rows["CRS do mapa"] == "EPSG:31983"
    assert "Map CRS" not in dict(drainage_statistics_panel(drainage_result(), EN).rows)
    rivers = drainage_rivers_panel(drainage_result(), EN)
    assert rivers.rows == (("Rio Paraibuna", f"50.0 (Order {MAX_ORDER})"),)
    assert drainage_rivers_panel(drainage_result(rivers=()), PT).rows == (
        ("Sem dados na unidade", "-"),
    )


def test_drainage_notes_say_why_the_network_was_read() -> None:
    chosen = drainage_notes_panel(drainage_result(), HYDROGRAPHY, PT, chosen=True)
    assert "5k escolhida pela área da unidade (5k até 20.000 km², 50k acima)" in chosen.rows[-1][1]
    forced = drainage_notes_panel(drainage_result(network="50k"), HYDROGRAPHY, EN, chosen=False)
    assert forced.rows[-1][1] == "50k network asked with --network."
    assert len(forced.rows) == len(chosen.rows)
    assert "pelo menos 5 km²" in chosen.rows[-2][1]
    assert "at least 50 km²" in forced.rows[-2][1]


def test_drainage_charts_and_summary() -> None:
    ax = axes()
    draw_order_lengths(ax, drainage_result(orders=()), IEF_TR, PT)
    assert "Sem dados" in all_text(ax)
    ax = axes()
    draw_rivers(ax, drainage_result(rivers=()), IEF_TR, PT)
    assert "Sem dados" in all_text(ax)
    sheet = MapSheet(PaperSize.A4, style=IEF_TR, lang=EN)
    figure, _ = render_drainage_summary(
        drainage_result(), sheet, [SidePanel(TitlePanel("HYDROGRAPHY"), grow=1.0)]
    )
    titles = [ax.get_title(loc="left") for ax in figure.axes]
    assert "Length by Strahler order (km)" in titles
    assert "Longest rivers in the unit (km)" in titles
