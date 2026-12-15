from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import THEMES, get_theme
from geosuite.domain.periods import Period
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.statistics import AreaHistogram, Binning, SceneCount
from geosuite.domain.territory import UF, Municipality, State
from geosuite.domain.themes.results import SeriesPoint, ThemeResult, ThemeSeries
from geosuite.rendering.labels import Language
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import PanelBox, TitlePanel
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.themes import (
    DISTRIBUTION_BARS,
    chart_boxes,
    distribution_bars,
    draw_chart,
    draw_scenes,
    draw_series,
    render_theme_summary,
    scene_threshold,
    series_colors,
    share_base,
    theme_areas_panel,
    theme_legend_panel,
    theme_notes_panel,
    theme_statistics_panel,
    total_text,
    unit_suffix,
    value_text,
)
from geosuite.testing import FakeEarthEngineGateway
from geosuite.testing.demo import demo_gateway

PT, EN = Language.PT_BR, Language.EN
AOI_ = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=box(-43.6, -21.9, -43.2, -21.6),
)
AREA = AOI_.area_ha() * 10_000
TODAY = date(2026, 12, 9)


def measure(key: str, fake: FakeEarthEngineGateway | None = None) -> ThemeResult:
    theme = get_theme(key)
    return ThemeAnalysis(fake or demo_gateway(AREA), theme).run(AOI_, theme.default_period(TODAY))


def axes() -> Axes:
    return Figure(figsize=(8, 5)).add_subplot()


def all_text(ax: Axes) -> str:
    texts = [ax.get_title(loc="left"), *(item.get_text() for item in ax.texts)]
    texts += [tick.get_text() for tick in (*ax.get_xticklabels(), *ax.get_yticklabels())]
    legend = ax.get_legend()
    if legend is not None:
        texts += [item.get_text() for item in legend.get_texts()]
    return " ".join(texts)


def test_units_and_totals() -> None:
    assert unit_suffix("") == ""
    assert unit_suffix("%") == "%"
    assert unit_suffix("mm") == " mm"
    assert value_text(1450.0, 0, "mm", PT) == "1.450 mm"
    assert value_text(18.44, 1, "%", EN) == "18.4%"
    assert total_text(950_000.0, ("t", "t"), PT) == "950.000 t"


def test_legend_lists_every_class_with_area_and_share() -> None:
    result = measure("slope")
    panel = theme_legend_panel(result, get_theme("slope"), PT, "Sem mapa de fundo")
    assert panel.heading == "CLASSES DE RELEVO (EMBRAPA)"
    assert len(panel.items) == 6
    assert panel.items[0].label.startswith("Plano (0-3%) - 12,0% (")
    assert panel.note == "Sem mapa de fundo"


def test_unknown_classes_are_summed_in_the_legend_and_notes() -> None:
    texture = get_theme("soil-texture")
    fake = FakeEarthEngineGateway(
        surfaces={
            "projects/mapbiomas-public/assets/brazil/soil/collection3/"
            "mapbiomas_brazil_collection3_soil_textural_group_v1#000_030": [
                (3.0, 0.9 * AREA),
                (9.0, 0.1 * AREA),
            ]
        }
    )
    result = measure("soil-texture", fake)
    legend = theme_legend_panel(result, texture, EN, None)
    assert legend.items[-1].label.startswith("Other classes (1) - 10.0%")
    notes = theme_notes_panel(result, texture, EN)
    assert any("Classes not in the Coleção 3 beta legend: 9." in text for _, text in notes.rows)
    areas = theme_areas_panel(result, texture, EN)
    assert [name for name, _ in areas.rows] == ["Clayey", "Class 9"]


def test_statistics_of_a_continuous_theme() -> None:
    result = measure("slope")
    rows = dict(theme_statistics_panel(result, get_theme("slope"), PT, "EPSG:31983").rows)
    assert rows["Declividade"].endswith("% (média)")
    assert rows["Mediana (P10 a P90)"].count("%") == 3
    assert "m (média);" in rows["Altitude"]
    assert rows["Classe predominante"].startswith("Ondulado (8-20%)")
    assert rows["Escala de análise"] == "30 m"
    assert rows["CRS do mapa"] == "EPSG:31983"
    assert "Período" not in rows


def test_statistics_with_totals_and_a_period() -> None:
    people = dict(
        theme_statistics_panel(
            measure("tree-proximate-people"), get_theme("tree-proximate-people"), EN
        ).rows
    )
    assert "Total" not in people  # the totals list it already
    assert people["Within 1 km of farmland with trees"].endswith(" people")
    assert "CRS" not in " ".join(people)
    carbon = dict(theme_statistics_panel(measure("soil-carbon"), get_theme("soil-carbon"), PT).rows)
    assert carbon["Período"] == "1985-2024"
    assert carbon["Total"].endswith(" t") or carbon["Total"].endswith(" Mt")


def test_open_tops_and_gaps_are_noted() -> None:
    slope = get_theme("slope")
    fake = FakeEarthEngineGateway(
        surfaces={
            "slope:NASA/NASADEM_HGT/001": [(250.0, 0.5 * AREA), (10.0, 0.4 * AREA)],
            "NASA/NASADEM_HGT/001": [(900.0, 0.9 * AREA)],
        }
    )
    result = measure("slope", fake)
    notes = " ".join(text for _, text in theme_notes_panel(result, slope, PT).rows)
    assert "Apenas 90,0% da unidade tem valor" in notes
    assert "Parte da unidade passa de 200,0%" in notes
    rows = dict(theme_statistics_panel(result, slope, PT).rows)
    assert rows["Mínimo a máximo"].endswith("200,0%+")


def test_empty_results_draw_placeholders() -> None:
    slope = get_theme("slope")
    result = measure("slope", FakeEarthEngineGateway())
    assert theme_areas_panel(result, slope, PT).rows == (("Sem dados na unidade", "-"),)
    rows = dict(theme_statistics_panel(result, slope, PT).rows)
    assert "Classe predominante" not in rows
    assert "Declividade" not in rows
    assert theme_notes_panel(result, slope, PT).rows[-1][1].startswith("Áreas e estatísticas")
    for name in ("classes", "distribution", "series:missing"):
        ax = axes()
        draw_chart(name, ax, result, slope, IEF_TR, EN)
        assert "No data in the unit" in all_text(ax)
    ax = axes()
    draw_chart("totals", ax, result, slope, IEF_TR, EN)
    assert "No data" in all_text(ax)
    ax = axes()
    draw_chart("scenes", ax, result, slope, IEF_TR, EN)
    assert "No data" in all_text(ax)


def test_statistics_of_unknown_variables_are_skipped() -> None:
    result = measure("slope")
    renamed = result.model_copy(
        update={"statistics": (result.statistics[0].model_copy(update={"variable": "x"}),)}
    )
    rows = dict(theme_statistics_panel(renamed, get_theme("slope"), PT).rows)
    assert "Declividade" not in rows
    notes = theme_notes_panel(renamed, get_theme("slope"), PT)
    assert notes.rows


def test_share_base_depends_on_coverage() -> None:
    forest = measure("forest-type")
    assert share_base(forest, get_theme("forest-type")) == forest.region_area_ha
    slope = measure("slope")
    assert share_base(slope, get_theme("slope")) == slope.mapped_area_ha


def test_distribution_bars_cover_the_bulk_of_the_area() -> None:
    histogram = AreaHistogram(
        binning=Binning(origin=0.0, width=1.0, count=1000),
        areas_m2={1: 1.0, **dict.fromkeys(range(100, 400), 10.0), 999: 1.0},
    )
    bars = distribution_bars(histogram)
    assert len(bars) <= DISTRIBUTION_BARS
    assert bars[0][0] <= 100.0
    assert bars[-1][1] >= 398.0
    assert sum(share for _, _, share in bars) == pytest.approx(100.0)
    single = AreaHistogram(binning=Binning(origin=0.0, width=1.0, count=10), areas_m2={4: 5.0})
    assert distribution_bars(single) == [(3.0, 4.0, 100.0)]


def test_class_and_distribution_charts() -> None:
    result = measure("slope")
    ax = axes()
    draw_chart("classes", ax, result, get_theme("slope"), IEF_TR, PT)
    assert "Plano (0-3%)" in all_text(ax)
    assert "12,0%" in all_text(ax)
    ax = axes()
    draw_chart("distribution", ax, result, get_theme("slope"), IEF_TR, EN)
    assert "Slope: distribution" in all_text(ax)
    assert "median" in all_text(ax)


def test_series_charts_color_the_main_variable_by_class() -> None:
    rain = get_theme("precipitation")
    result = measure("precipitation")
    plan = rain.plan(result.period)
    assert series_colors(rain, plan, "monthly") is None
    annual = series_colors(rain, plan, "annual")
    assert annual is not None
    assert annual(1_500.0) == rain.legend.color(5)
    assert series_colors(rain, plan, "missing") is None
    assert series_colors(get_theme("slope"), get_theme("slope").plan(None), "annual") is None
    ax = axes()
    draw_chart("series:annual", ax, result, rain, IEF_TR, PT)
    assert "Precipitação total de cada ano (mm)" in all_text(ax)
    assert "média" in all_text(ax)
    ax = axes()
    draw_chart("series:monthly", ax, result, rain, IEF_TR, EN)
    assert "Jan" in all_text(ax)
    assert "290" in all_text(ax)


def test_long_series_skip_labels_and_negative_values_fit() -> None:
    points = tuple(
        SeriesPoint(label_pt=str(year), label_en=str(year), mean=-1.0 + (year % 3))
        for year in range(1990, 2030)
    )
    series = ThemeSeries(
        key="annual", title_pt="Série", title_en="Series", unit="°C", decimals=1, points=points
    )
    ax = axes()
    draw_series(ax, series, IEF_TR, PT)
    assert ax.get_ylim()[0] < -1.0
    assert len(ax.get_xticks()) <= 16
    assert not any(text.get_text() == "-1,0" for text in ax.texts)  # too many bars to label
    empty = series.model_copy(update={"points": (SeriesPoint(label_pt="a", label_en="a"),)})
    ax = axes()
    draw_series(ax, empty, IEF_TR, EN)
    assert "No data" in all_text(ax)


def test_scene_and_total_charts() -> None:
    ndvi = get_theme("ndvi")
    result = measure("ndvi")
    assert result.period == Period(years=(2025,), month=7)
    ax = axes()
    draw_chart("scenes", ax, result, ndvi, IEF_TR, PT)
    texts = all_text(ax)
    assert "Cenas Sentinel-2 sobre a unidade em 2025" in texts
    assert "mês do mapa" in texts
    assert "Menos de 20% de nuvens" in texts
    no_month = result.model_copy(update={"period": None})
    ax = axes()
    draw_chart("scenes", ax, no_month, ndvi, IEF_TR, EN)
    assert "month mapped" not in all_text(ax)
    assert scene_threshold(get_theme("slope")) == 0.0
    people = measure("tree-proximate-people")
    ax = axes()
    draw_chart("totals", ax, people, get_theme("tree-proximate-people"), IEF_TR, EN)
    assert "Totals (people)" in all_text(ax)
    with pytest.raises(ValueError, match="Unknown summary chart 'pie'"):
        draw_chart("pie", axes(), people, get_theme("slope"), IEF_TR, EN)


def test_scene_counts_have_whole_ticks() -> None:
    # Juiz de Fora in 2025: a top of 16 scenes made the default locator tick at 2.5, 7.5...
    tops = (10, 12, 12, 16, 16, 16, 16, 16, 13, 13, 16, 13)
    scenes = [SceneCount(month=month, scenes=top, clear=1) for month, top in enumerate(tops, 1)]
    ax = axes()
    draw_scenes(ax, scenes, IEF_TR, PT, year=2025, month=8, max_cloud=20.0)
    ticks = list(ax.get_yticks())
    assert len(ticks) > 2
    assert all(tick == round(tick) for tick in ticks)


def test_chart_boxes_stack_inside_the_panel() -> None:
    panel = PanelBox(0.5, 0.5, 11.0, 10.0)
    boxes = chart_boxes(panel, ["classes", "scenes"], IEF_TR, 1.0)
    assert len(boxes) == 2
    assert boxes[0].bottom > boxes[1].top
    assert boxes[0].left > boxes[1].left  # class names need more room than numbers
    assert boxes[1].bottom > panel.bottom
    assert boxes[0].top < panel.top
    one = chart_boxes(panel, ["series:annual"], IEF_TR, 1.0)
    assert one[0].height > boxes[0].height


@pytest.mark.parametrize("key", list(THEMES))
def test_every_summary_page_renders(key: str) -> None:
    theme = get_theme(key)
    result = measure(key)
    sheet = MapSheet(PaperSize.A4, lang=EN)
    panels = [
        SidePanel(TitlePanel(title="T"), grow=1.0),
        SidePanel(theme_notes_panel(result, theme, EN), grow=1.0),
    ]
    figure, scale = render_theme_summary(result, theme, sheet, panels)
    assert isinstance(figure, Figure)
    assert 0 < scale <= 1
    assert len(figure.axes) == 1 + len(theme.summary_charts)


def test_a_theme_without_charts_draws_the_class_shares() -> None:
    theme = get_theme("forest-type")
    plain = replace(theme, summary_charts=())
    result = measure("forest-type")
    figure, _ = render_theme_summary(result, plain, MapSheet(PaperSize.A4), [])
    assert len(figure.axes) == 2


def test_areas_in_thousand_hectares_for_states() -> None:
    table = ClassAreaTable.from_areas("Slope", {1: 2.0e10, 3: 1.0e10}, {1: "Flat", 3: "Undulating"})
    result = ThemeResult(
        unit=State(uf=UF.MG),
        theme="slope",
        edition="v001",
        classes=table,
        region_area_ha=3.0e6,
        analysis_scale_m=30.0,
    )
    panel = theme_areas_panel(result, get_theme("slope"), PT)
    assert panel.heading == "ÁREAS POR CLASSE (mil ha)"
    assert panel.rows[0] == ("Plano (0-3%)", "2.000 (66,7%)")
