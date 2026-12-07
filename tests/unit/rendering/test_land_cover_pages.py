from __future__ import annotations

import pytest
from matplotlib.axes import Axes
from matplotlib.figure import Figure

from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.land_cover import LandCoverResult, TransitionArea
from geosuite.domain.mapbiomas import LEGEND_C11
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.territory import UF, Municipality
from geosuite.rendering.labels import Language
from geosuite.rendering.land_cover import (
    MAX_LABELED_YEARS,
    MAX_LEGEND_ITEMS,
    MAX_TABLE_CLASSES,
    area_unit,
    areas_panel,
    class_legend_panel,
    draw_group_shares,
    draw_net_change,
    legend_language,
    notes_panel,
    render_summary,
    statistics_panel,
    summary_boxes,
    transitions_panel,
)
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import PanelBox, TablePanel, TitlePanel
from geosuite.rendering.styles import IEF_TR, PaperSize

DATASET = land_cover_dataset()
UNIT = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
PT, EN = Language.PT_BR, Language.EN
STYLE = IEF_TR


def table(year: int, areas_ha: dict[int, float]) -> ClassAreaTable:
    return ClassAreaTable.from_areas(
        f"Land cover {year}",
        {class_id: area * 10_000 for class_id, area in areas_ha.items()},
        LEGEND_C11.names("en"),
    )


def result(
    areas: dict[int, dict[int, float]],
    transitions: tuple[TransitionArea, ...] | None = None,
    region_area_ha: float = 1000.0,
) -> LandCoverResult:
    years = tuple(sorted(areas))
    pair = (years[0], years[-1]) if transitions is not None else None
    return LandCoverResult(
        unit=UNIT,
        dataset=DATASET.key,
        edition=DATASET.edition,
        years=years,
        tables={year: table(year, values) for year, values in areas.items()},
        transitions=transitions or (),
        transition_years=pair,
        region_area_ha=region_area_ha,
    )


TWO_YEARS = result(
    {1985: {3: 500.0, 15: 400.0, 24: 100.0}, 2025: {3: 400.0, 15: 450.0, 24: 150.0}},
    (
        TransitionArea(from_id=3, to_id=3, area_ha=380.0),
        TransitionArea(from_id=3, to_id=15, area_ha=120.0),
        TransitionArea(from_id=15, to_id=24, area_ha=50.0),
    ),
)


def rows_of(panel: TablePanel | None) -> dict[str, str]:
    assert panel is not None
    return dict(panel.rows)


def test_legend_language() -> None:
    assert legend_language(PT) == "pt"
    assert legend_language(EN) == "en"


def test_class_legend_lists_large_classes_and_sums_the_rest() -> None:
    many = dict.fromkeys(list(DATASET.legend.palette())[:20], 100.0)
    many[3] = 10_000.0
    many[15] = 0.001  # under 0.05% of the mapped area
    panel = class_legend_panel(result({2025: many}), 2025, LEGEND_C11, PT, "Sem mapa de fundo")
    texts = [item.label for item in panel.items]
    assert len(panel.items) == MAX_LEGEND_ITEMS + 1
    assert texts[0].startswith("Formação Florestal - ")
    assert texts[-1].startswith("Outras classes (4) - ")
    assert panel.note == "Sem mapa de fundo"
    assert panel.heading == "CLASSES DE COBERTURA E USO"


def test_class_legend_of_an_empty_year() -> None:
    panel = class_legend_panel(result({2025: {}}), 2025, LEGEND_C11, EN, None)
    assert panel.items == ()


def test_statistics_with_and_without_change() -> None:
    last = rows_of(statistics_panel(TWO_YEARS, 2025, LEGEND_C11, PT, "EPSG:31983"))
    assert last["Ano"] == "2025 (Coleção 11)"
    assert last["Área mapeada"] == "1.000,0 ha (100,0%)"
    assert last["Floresta"] == "40,0%"
    assert last["Vegetação nativa"] == "40,0%"
    assert last["Área alterada"] == "170,0 ha desde 1985 (17,0%)"
    assert last["CRS do mapa"] == "EPSG:31983"
    first = rows_of(statistics_panel(TWO_YEARS, 1985, LEGEND_C11, EN, "EPSG:31983"))
    assert "Changed area" not in first
    assert first["Native vegetation"] == "50.0%"
    empty = rows_of(statistics_panel(result({2025: {}}), 2025, LEGEND_C11, EN, "EPSG:31983"))
    assert empty["Mapped area"] == "0.0 ha (0.0%)"
    assert empty["Forest"] == "0.0%"


def test_areas_between_the_first_and_last_year() -> None:
    panel = areas_panel(TWO_YEARS, LEGEND_C11, PT)
    assert panel.heading == "ÁREAS POR CLASSE (ha) 1985 > 2025"
    assert rows_of(panel) == {
        "Pastagem": "400 > 450 (+12,5%)",
        "Formação Florestal": "500 > 400 (-20,0%)",
        "Área Urbanizada": "100 > 150 (+50,0%)",
    }


def test_areas_of_many_classes_and_new_classes() -> None:
    ids = list(DATASET.legend.palette())[: MAX_TABLE_CLASSES + 3]
    first = dict.fromkeys(ids, 10.0)
    last = dict.fromkeys(ids, 20.0) | {39: 5.0}
    first.pop(39, None)
    panel = areas_panel(result({1985: first, 2025: last}), LEGEND_C11, EN)
    rows = rows_of(panel)
    assert len(panel.rows) == MAX_TABLE_CLASSES + 1
    other = next(key for key in rows if key.startswith("Other classes"))
    assert " > " in rows[other]
    single = areas_panel(result({2025: last}), LEGEND_C11, EN)
    assert single.heading == "AREA BY CLASS (ha)"
    assert rows_of(single)["Forest Formation"] == "20"
    assert " > " not in next(value for key, value in single.rows if key.startswith("Other"))
    soybean = areas_panel(result({1985: {3: 1.0}, 2025: {3: 1.0, 39: 2.0}}), LEGEND_C11, EN)
    assert rows_of(soybean)["Soybean"] == "0 > 2"  # no percentage from zero


def test_large_units_count_thousands_of_hectares() -> None:
    state = result(
        {1985: {15: 23_299_632.0, 9: 22.0}, 2025: {15: 22_379_476.0, 9: 1_200.0}},
        (
            TransitionArea(from_id=15, to_id=15, area_ha=20_000_000.0),
            TransitionArea(from_id=4, to_id=15, area_ha=3_474_867.0),
        ),
        region_area_ha=60_000_000.0,
    )
    assert area_unit(state) == (1_000.0, "unit_thousand_ha")
    assert area_unit(TWO_YEARS) == (1.0, "unit_ha")
    panel = areas_panel(state, LEGEND_C11, PT)
    assert panel.heading == "ÁREAS POR CLASSE (mil ha) 1985 > 2025"
    assert rows_of(panel)["Pastagem"] == "23.300 > 22.379 (-3,9%)"
    assert rows_of(panel)["Silvicultura"] == "0 > 1 (>+999%)"  # 22 ha > 1.200 ha
    moved = transitions_panel(state, LEGEND_C11, EN)
    assert moved is not None
    assert moved.heading == "MAIN TRANSITIONS (thousand ha) 1985 > 2025"
    assert moved.rows == (("Savanna Formation > Pasture", "3,475"),)


def test_transitions() -> None:
    panel = transitions_panel(TWO_YEARS, LEGEND_C11, PT)
    assert panel is not None
    assert panel.heading == "PRINCIPAIS TRANSIÇÕES (ha) 1985 > 2025"
    assert panel.rows == (
        ("Formação Florestal > Pastagem", "120"),
        ("Pastagem > Área Urbanizada", "50"),
    )
    still = result(
        {1985: {3: 1.0}, 2025: {3: 1.0}}, (TransitionArea(from_id=3, to_id=3, area_ha=1.0),)
    )
    assert rows_of(transitions_panel(still, LEGEND_C11, EN)) == {"No change between the years": "-"}
    assert transitions_panel(result({2025: {3: 1.0}}), LEGEND_C11, EN) is None


def test_notes_explain_the_method_and_the_caveats() -> None:
    plain = notes_panel(TWO_YEARS, DATASET, PT)
    assert plain.heading == "OBSERVAÇÕES"
    assert plain.rows == (
        (
            "1",
            "Áreas somadas no Google Earth Engine com a área real de cada pixel "
            "(ee.Image.pixelArea), na grade nativa de 30 m.",
        ),
    )
    gaps = result({2025: {3: 900.0, 99: 1.0}})
    notes = notes_panel(gaps, DATASET, EN).rows
    assert notes[1] == (
        "2",
        "2025: only 90.1% of the unit has a class (coast, border or no observation).",
    )
    assert notes[2] == ("3", "Classes not in the Coleção 11 legend: 99.")


def new_axes() -> Axes:
    figure = Figure(figsize=(8, 6))
    return figure.add_axes((0.1, 0.2, 0.8, 0.7))


def values_of(ax: Axes) -> list[str]:
    """Value labels written on the bars (tick labels and titles are not in ``ax.texts``)."""
    return [text.get_text() for text in ax.texts]


def test_group_shares_label_large_segments() -> None:
    ax = new_axes()
    draw_group_shares(ax, TWO_YEARS, LEGEND_C11, STYLE, EN, legend_offset=0.1)
    assert "50%" in values_of(ax)  # forest in 1985
    assert [tick.get_text() for tick in ax.get_xticklabels()] == ["1985", "2025"]
    legend = ax.get_legend()
    assert legend is not None
    assert legend.get_texts()[0].get_text() == "Forest"


def test_group_shares_of_many_years_skip_labels() -> None:
    years = range(1985, 1985 + MAX_LABELED_YEARS + 4)
    many = result({year: {3: 50.0, 15: 50.0} for year in years} | {2025: {}})
    ax = new_axes()
    draw_group_shares(ax, many, LEGEND_C11, STYLE, PT)
    assert values_of(ax) == []
    ticks = [tick.get_text() for tick in ax.get_xticklabels()]
    assert ticks[:2] == ["1985", "1987"]


def test_net_change_bars() -> None:
    ax = new_axes()
    draw_net_change(ax, TWO_YEARS, LEGEND_C11, STYLE, EN)
    assert values_of(ax) == ["-100", "+50", "+50"]
    names = [tick.get_text() for tick in ax.get_yticklabels()]
    assert names == ["Forest Formation", "Pasture", "Urban Area"]
    assert ax.get_title(loc="left") == "Net change by class (ha), 1985 > 2025"


def test_net_change_of_a_single_year_shows_areas() -> None:
    ax = new_axes()
    draw_net_change(ax, result({2025: {3: 10.0, 15: 30.0}}), LEGEND_C11, STYLE, PT)
    assert ax.get_title(loc="left") == "Área por classe (ha), 2025"
    assert values_of(ax) == ["10", "30"]
    assert ax.get_xlim()[0] < 0


def test_net_change_without_change() -> None:
    ax = new_axes()
    same = result({1985: {3: 10.0}, 2025: {3: 10.0}})
    draw_net_change(ax, same, LEGEND_C11, STYLE, EN)
    assert values_of(ax) == ["No change between the years"]


def test_summary_boxes_leave_room_for_titles_ticks_and_legend() -> None:
    panel = PanelBox(0.5, 0.5, 12.0, 10.0)
    layout = summary_boxes(panel, STYLE, 1.0)
    assert layout.shares.top < panel.top
    assert layout.changes.top < layout.shares.bottom
    assert layout.changes.bottom > panel.bottom
    assert layout.changes.left > layout.shares.left  # room for class names
    assert 0 < layout.legend_offset < 1


def test_render_summary_draws_both_charts_and_the_column() -> None:
    sheet = MapSheet(PaperSize.A4, style=STYLE, lang=Language.EN)
    title = SidePanel(TitlePanel(title="SUMMARY", subtitles=("Juiz de Fora/MG",)))
    figure, scale = render_summary(TWO_YEARS, LEGEND_C11, sheet, [title])
    assert 0 < scale <= 1
    titles = [ax.get_title(loc="left") for ax in figure.axes]
    assert "Share of the level-1 classes (% of the mapped area)" in titles
    assert "Net change by class (ha), 1985 > 2025" in titles


@pytest.mark.parametrize("lang", [PT, EN])
def test_every_language_has_every_label(lang: Language) -> None:
    for year in TWO_YEARS.years:
        assert class_legend_panel(TWO_YEARS, year, LEGEND_C11, lang, None).items
