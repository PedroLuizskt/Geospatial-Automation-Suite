"""Map layers, panels and summary pages of the CAR reports, drawn from the demo world."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import numpy as np
import pytest
from matplotlib.axes import Axes
from matplotlib.collections import PatchCollection
from matplotlib.figure import Figure
from pyproj import CRS
from shapely.geometry import Polygon, box

from geosuite.analyses.car_municipal import MunicipalDossier
from geosuite.analyses.car_property import PropertyCharacterization
from geosuite.domain.aoi import AOI
from geosuite.domain.car import (
    CarProperty,
    CarRead,
    CarSource,
    CarStatus,
    CarThemeFeature,
    ThemeGroup,
)
from geosuite.domain.car_municipal import CarMunicipalResult
from geosuite.domain.car_property import CarPropertyResult
from geosuite.domain.features import Feature
from geosuite.domain.territory import UF, Municipality
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.rendering.car import (
    GROUP_STYLES,
    MAX_LARGEST,
    MAX_THEME_ROWS,
    STROKE_ZORDER,
    StatusLayer,
    ThemeLayer,
    dossier_kind_panel,
    dossier_largest_panel,
    dossier_legend_panel,
    dossier_notes_panel,
    dossier_size_panel,
    dossier_statistics_panel,
    dossier_status_panel,
    draw_conditions,
    draw_size_areas,
    draw_status_counts,
    property_areas_panel,
    property_legend_panel,
    property_notes_panel,
    property_statistics_panel,
    property_themes_panel,
    render_dossier_summary,
    render_property_summary,
    reserve_panel,
    short_code,
    theme_layers,
    two_lines,
    zone_text,
)
from geosuite.rendering.labels import Language, label
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import Symbol, TitlePanel
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.vectors import POLYGON_ZORDER
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_municipality,
    demo_property,
    demo_provenance,
)

PT, EN = Language.PT_BR, Language.EN
UTM = CRS.from_epsg(31983)
BOUNDS = (-43.95, -18.2, -43.85, -18.1)
MT_CODE = "MT-5103700-92A39DC62FDF4D88874F218D41BE1C7F"
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
TOWN = (-45.2, -17.4, -45.0, -17.2)


def biomes(name: str = "Cerrado") -> FakeFeatureService:
    return FakeFeatureService(
        {BIOME_LIMITS.name: [Feature(box(-60, -25, -38, -5), {"bioma": name})]}
    )


def characterized(  # noqa: PLR0913 - one switch per variant of the demo property
    code: str = DEMO_CODE,
    *,
    source: CarSource = CarSource.WFS,
    themes_source: CarSource = CarSource.WFS,
    modules: float | None = 12.5,
    extra: list[CarThemeFeature] | None = None,
    name: str = "Cerrado",
) -> CarPropertyResult:
    record, themes = demo_property(code, BOUNDS)
    record = CarProperty(
        code=record.code,
        geometry=record.geometry,
        status=record.status,
        kind=record.kind,
        fiscal_modules=modules,
        created_on=date(2020, 1, 9),
    )
    read = CarRead((record,), demo_provenance(source), source)
    theme_read = FakeCarThemes({code: [*themes, *(extra or [])]}, source=themes_source).themes(code)
    return PropertyCharacterization(biomes(name)).run(read, theme_read).result


def dossier(count: int = 4) -> CarMunicipalResult:
    columns = max(count, 1)
    records = demo_municipality(BURITIZEIRO, TOWN, columns=columns, rows=1)[:count]
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN))
    return (
        MunicipalDossier()
        .run(aoi, FakeCarRepository(records).municipality(BURITIZEIRO, aoi.geometry))
        .result
    )


def axes() -> Axes:
    figure = Figure()
    ax = figure.add_subplot()
    ax.set_xlim(0, 10_000)
    ax.set_ylim(0, 10_000)
    return ax


# -- map layers ----------------------------------------------------------------------------
def test_theme_layers_follow_the_drawing_order_and_hatch_the_reserve() -> None:
    groups = {
        ThemeGroup.LEGAL_RESERVE: box(0, 0, 10, 10),
        ThemeGroup.NATIVE_VEGETATION: box(0, 0, 100, 100),
        ThemeGroup.WATER: box(40, 0, 42, 100),
    }
    layers = theme_layers(groups)
    assert [layer.style for layer in layers] == [
        GROUP_STYLES[ThemeGroup.NATIVE_VEGETATION],
        GROUP_STYLES[ThemeGroup.WATER],
        GROUP_STYLES[ThemeGroup.LEGAL_RESERVE],
    ]
    ax = axes()
    for layer in layers:
        layer.draw(ax, UTM, (0, 10_000, 0, 10_000), (8.0, 8.0))
    collections = [item for item in ax.collections if isinstance(item, PatchCollection)]
    assert len(collections) == 5
    vegetation, water, water_line, hatch, reserve = collections
    assert vegetation.get_hatch() is None
    assert water.get_hatch() is None
    assert water_line.get_zorder() == pytest.approx(
        STROKE_ZORDER + GROUP_STYLES[ThemeGroup.WATER].zorder - POLYGON_ZORDER
    )
    assert water_line.get_zorder() > 4
    assert hatch.get_hatch() == "///"
    assert hatch.get_hatch_linewidth() == pytest.approx(1.4)
    assert reserve.get_hatch() is None
    assert np.asarray(reserve.get_linewidth())[0] == pytest.approx(1.4)


def test_narrow_themes_are_outlined_above_the_boundary_and_keep_their_order() -> None:
    groups = {
        ThemeGroup.APP: box(0, 0, 4, 100),
        ThemeGroup.APP_TO_RESTORE: box(4, 0, 6, 100),
        ThemeGroup.WATER: box(1, 0, 2, 100),
        ThemeGroup.CONSOLIDATED: box(10, 0, 100, 100),
    }
    ax = axes()
    for layer in theme_layers(groups):
        layer.draw(ax, UTM, (0, 10_000, 0, 10_000), (8.0, 8.0))
    lines = [item for item in ax.collections if item.get_zorder() > 4]
    assert len(lines) == 3
    zorders = [item.get_zorder() for item in lines]
    assert zorders == sorted(zorders)
    widths = [float(np.asarray(item.get_linewidth())[0]) for item in lines]
    assert widths[-1] < widths[0]
    assert all(np.asarray(item.get_facecolor())[..., 3].sum() == 0 for item in lines)


def test_a_hatch_without_a_color_of_its_own_is_drawn_with_the_edge() -> None:
    style = replace(GROUP_STYLES[ThemeGroup.LEGAL_RESERVE], hatch_color=None)
    ax = axes()
    ThemeLayer((box(0, 0, 10, 10),), style).draw(ax, UTM, (0, 10_000, 0, 10_000), (8.0, 8.0))
    (collection,) = ax.collections
    assert collection.get_hatch() == "///"


def test_a_theme_layer_without_polygons_draws_nothing() -> None:
    ax = axes()
    ThemeLayer((), GROUP_STYLES[ThemeGroup.APP]).draw(ax, UTM, (0, 1, 0, 1), (8.0, 8.0))
    ThemeLayer((Polygon(),), GROUP_STYLES[ThemeGroup.APP]).draw(
        ax, UTM, (0, 10_000, 0, 10_000), (8.0, 8.0)
    )
    assert len(ax.collections) == 0


def test_status_layer_draws_active_properties_last() -> None:
    ax = axes()
    StatusLayer(
        (box(0, 0, 10, 10), box(5, 5, 20, 20), box(30, 30, 40, 40), box(50, 50, 60, 60)),
        (CarStatus.ACTIVE, CarStatus.CANCELLED, None, CarStatus.ACTIVE),
    ).draw(ax, UTM, (0, 10_000, 0, 10_000), (8.0, 8.0))
    collections = [item for item in ax.collections if isinstance(item, PatchCollection)]
    assert len(collections) == 3
    zorders = [item.get_zorder() for item in collections]
    assert zorders == sorted(zorders)
    assert len(collections[-1].get_paths()) == 2


# -- property panels -----------------------------------------------------------------------
def test_the_property_legend_lists_the_groups_drawn_with_their_areas() -> None:
    result = characterized()
    present = [ThemeGroup.NATIVE_VEGETATION, ThemeGroup.LEGAL_RESERVE, ThemeGroup.WATER]
    legend = property_legend_panel(result, present, PT, "Sem mapa de fundo")
    assert legend.items[0].symbol is Symbol.OUTLINE
    texts = [item.label for item in legend.items[1:]]
    assert texts[0].startswith("Remanescente de vegetação nativa - ")
    assert texts[0].endswith("(60,0%)")
    assert texts[1].startswith("Reserva Legal (RL) - ")
    assert texts[2].startswith("Hidrografia e ecossistemas associados - ")
    assert legend.items[2].hatch == "///"
    reserve = GROUP_STYLES[ThemeGroup.LEGAL_RESERVE]
    assert legend.items[2].facecolor == reserve.legend_face
    assert legend.items[2].edgecolor == reserve.hatch_color
    assert legend.note == f"Sem mapa de fundo; {label('car_outlined_note', PT)}"


def test_the_outline_note_appears_only_with_outlined_themes() -> None:
    result = characterized()
    plain = [ThemeGroup.NATIVE_VEGETATION, ThemeGroup.LEGAL_RESERVE]
    assert property_legend_panel(result, plain, PT, "Sem mapa de fundo").note == (
        "Sem mapa de fundo"
    )
    assert property_legend_panel(result, plain, EN, None).note is None
    outlined = property_legend_panel(result, [ThemeGroup.APP], EN, None).note
    assert outlined == label("car_outlined_note", EN)
    assert outlined.startswith("APP and water outlined")


def test_property_statistics_show_the_registry_and_only_a_different_map_crs() -> None:
    result = characterized(modules=None)
    rows = dict(property_statistics_panel(result, PT, "EPSG:31983").rows)
    assert rows["Código CAR"] == DEMO_CODE
    assert rows["Situação"] == "Ativo"
    assert rows["Módulos fiscais"] == "sem informação"
    assert rows["Área declarada"] == "sem informação"
    assert rows["Inscrição"] == "09/01/2020"
    assert "Atualização" not in rows
    assert "CRS do mapa" not in rows
    other = dict(property_statistics_panel(result, EN, "EPSG:10857").rows)
    assert other["Map CRS"] == "EPSG:10857"
    assert other["Municipality"] == "not stated/MG"
    record, themes = demo_property(DEMO_CODE, BOUNDS)
    read = CarRead((record,), demo_provenance(CarSource.WFS), CarSource.WFS)
    full = (
        PropertyCharacterization(biomes())
        .run(read, FakeCarThemes({DEMO_CODE: themes}).themes(DEMO_CODE))
        .result
    )
    rows = dict(property_statistics_panel(full, PT).rows)
    assert rows["Município"] == "Diamantina (3121605)/MG"
    assert rows["Atualização"] == "07/03/2025"


def test_the_general_table_skips_optional_rows_the_property_lacks() -> None:
    rows = dict(property_areas_panel(characterized(), PT).rows)
    assert rows["Área do imóvel"].endswith("(100,0%)")
    assert "Área de pousio" not in rows
    assert "Uso restrito" not in rows
    assert "Servidão administrativa" in rows
    assert "  APP a recompor" in rows


def test_the_themes_table_sums_the_rows_past_its_limit() -> None:
    many = [
        CarThemeFeature(f"Tema {number:02d}", ThemeGroup.WATER, box(-43.94, -18.19, -43.93, -18.18))
        for number in range(MAX_THEME_ROWS)
    ]
    rows = property_themes_panel(characterized(extra=many), EN).rows
    assert len(rows) == MAX_THEME_ROWS
    assert rows[-1][0].startswith("Other themes (")


def test_the_themes_table_says_when_nothing_was_declared() -> None:
    record, _ = demo_property(DEMO_CODE, BOUNDS)
    read = CarRead((record,), demo_provenance(CarSource.WFS), CarSource.WFS)
    result = PropertyCharacterization(biomes()).run(read, FakeCarThemes().themes(DEMO_CODE)).result
    assert property_themes_panel(result, PT).rows == (("Nenhum tema declarado", "-"),)


def test_declared_areas_are_shown_only_when_they_differ() -> None:
    declared = CarThemeFeature(
        "Reserva Legal Averbada",
        ThemeGroup.LEGAL_RESERVE,
        box(-43.95, -18.2, -43.94, -18.19),
        declared_ha=1.0,
    )
    rows = dict(property_themes_panel(characterized(extra=[declared]), PT).rows)
    assert "(declarada 1,0000)" in rows["Reserva Legal Averbada"]
    assert "declarada" not in rows["Reserva Legal Proposta"]


def test_reserve_zones_name_their_biome_and_rule() -> None:
    result = characterized(MT_CODE, name="Amazônia")
    rows = reserve_panel(result, PT).rows
    assert rows[0][0] == "Amazônia, Amazônia Legal (floresta)"
    assert rows[0][1].endswith(f"x 80% = {rows[0][1].split(' = ')[1]}")
    assert dict(rows)["Saldo"].endswith("(déficit)")
    zone = result.legal_reserve.zones[0].model_copy(
        update={"biome": None, "in_legal_amazon": False, "typology": None}
    )
    assert zone_text(zone, EN) == "Biome not mapped, outside the Legal Amazon"


def test_property_notes_follow_the_property() -> None:
    plain = [note for _, note in property_notes_panel(characterized(), PT).rows]
    assert len(plain) == 3
    special = characterized(
        MT_CODE,
        source=CarSource.PARQUET,
        themes_source=CarSource.ARCHIVE,
        modules=2.0,
        name="Amazônia",
        extra=[
            CarThemeFeature(
                "Reserva Legal Averbada",
                ThemeGroup.LEGAL_RESERVE,
                box(-43.95, -18.2, -43.94, -18.19),
                declared_ha=1.0,
            )
        ],
    )
    notes = [note for _, note in property_notes_panel(special, EN).rows]
    assert any("formation" in note for note in notes)
    assert any("art. 67" in note and "4 fiscal modules" in note for note in notes)
    assert any("GeoParquet copy" in note for note in notes)
    assert any("downloaded from the SICAR" in note for note in notes)
    assert any("goes past the property boundary" in note for note in notes)


def test_the_property_summary_page_has_two_charts_and_the_column() -> None:
    result = characterized()
    sheet = MapSheet(PaperSize.A4, style=IEF_TR, lang=EN)
    figure, scale = render_property_summary(
        result,
        sheet,
        [
            SidePanel(TitlePanel("TITLE"), grow=1.0),
            SidePanel(property_areas_panel(result, EN), grow=1.0),
            SidePanel(reserve_panel(result, EN), grow=1.0),
        ],
    )
    charts = [ax for ax in figure.axes if ax.get_title(loc="left")]
    assert [ax.get_title(loc="left") for ax in charts] == [
        "Areas (% of the property)",
        "Legal Reserve (ha)",
    ]
    assert scale == pytest.approx(1.0)


# -- dossier panels -------------------------------------------------------------------------
def test_dossier_legend_and_tables_count_each_group() -> None:
    result = dossier(8)
    legend = dossier_legend_panel(result, PT, None)
    assert legend.items[1].label.startswith("Ativo - ")
    assert "imóveis" in legend.items[1].label
    status = dict(dossier_status_panel(result, PT).rows)
    assert status["Ativo"].startswith("5 | ")
    kinds = dict(dossier_kind_panel(result, EN).rows)
    assert set(kinds) == {"Rural property", "Agrarian reform settlement"}
    sizes = dict(dossier_size_panel(result, EN).rows)
    assert "Small (1 to 4 FM)" in sizes
    largest = dossier_largest_panel(result, PT).rows
    assert len(largest) == min(MAX_LARGEST, result.count)
    assert largest[0][0] == short_code(result.properties[0].code)


def test_dossier_statistics_and_notes() -> None:
    result = dossier(4)
    rows = dict(dossier_statistics_panel(result, PT, "EPSG:10857").rows)
    assert rows["Imóveis cadastrados"] == "4"
    assert rows["CRS do mapa"] == "EPSG:10857"
    assert "CRS do mapa" not in dict(dossier_statistics_panel(result, PT, result.crs).rows)
    notes = [note for _, note in dossier_notes_panel(result, PT).rows]
    assert "cod_municipio_ibge" in notes[0]
    copy = result.model_copy(update={"source": CarSource.PARQUET, "warnings": ("lag",)})
    notes = [note for _, note in dossier_notes_panel(copy, EN).rows]
    assert "starts with the state" in notes[0]
    assert any("GeoParquet copy" in note for note in notes)
    assert notes[-1] == "lag"


def test_registrations_without_status_kind_or_size_are_not_stated() -> None:
    (record,) = demo_municipality(BURITIZEIRO, TOWN, columns=1, rows=1)
    bare = CarProperty(code=record.code, geometry=record.geometry)
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN))
    result = (
        MunicipalDossier()
        .run(aoi, CarRead((bare,), demo_provenance(CarSource.WFS), CarSource.WFS))
        .result
    )
    assert dict(dossier_status_panel(result, EN).rows)["not stated"].startswith("1 | ")
    assert "not stated" in dict(dossier_kind_panel(result, EN).rows)
    assert "not stated" in dict(dossier_size_panel(result, EN).rows)
    assert dossier_legend_panel(result, EN, None).items[1].label.startswith("not stated - ")
    for draw in (draw_status_counts, draw_size_areas, draw_conditions):
        figure = Figure()
        draw(figure.add_subplot(), result, IEF_TR, EN)


def test_an_empty_dossier_draws_empty_charts_and_tables() -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN))
    result = (
        MunicipalDossier()
        .run(aoi, CarRead((), demo_provenance(CarSource.WFS), CarSource.WFS))
        .result
    )
    for panel in (
        dossier_status_panel,
        dossier_kind_panel,
        dossier_size_panel,
        dossier_largest_panel,
    ):
        assert panel(result, PT).rows == ((label("no_data", PT), "-"),)
    sheet = MapSheet(PaperSize.A4, style=IEF_TR, lang=PT)
    figure, _ = render_dossier_summary(result, sheet, [SidePanel(TitlePanel("T"), grow=1.0)])
    texts = [text.get_text() for ax in figure.axes for text in ax.texts]
    assert texts.count(label("no_data", PT)) == 3


def test_the_dossier_summary_page_has_three_charts() -> None:
    result = dossier(8)
    sheet = MapSheet(PaperSize.A4, style=IEF_TR, lang=PT)
    figure, _ = render_dossier_summary(result, sheet, [SidePanel(TitlePanel("T"), grow=1.0)])
    titles = [ax.get_title(loc="left") for ax in figure.axes if ax.get_title(loc="left")]
    assert titles == [
        "Imóveis por situação (número)",
        "Área declarada por tamanho (ha)",
        "Imóveis por condição (número)",
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Aguardando análise", "Aguardando análise"),
        (
            "Analisado, em conformidade com a Lei nº 12.651/2012",
            "Analisado, em conformidade com\na Lei nº 12.651/2012",
        ),
        (
            "Analisado, em conformidade com a Lei nº 12.651/2012, passível de emissão de Cota"
            " de Reserva Ambiental",
            "Analisado, em conformidade com\na Lei nº 12.651/2012, passíve…",
        ),
    ],
)
def test_condition_labels_wrap_in_two_lines(text: str, expected: str) -> None:
    assert two_lines(text) == expected
    assert all(len(line) <= 30 for line in two_lines(text).splitlines())


def test_two_conditions_with_the_same_start_stay_apart_in_the_chart() -> None:
    first = "Analisado, em conformidade com a Lei nº 12.651/2012"
    second = f"{first}, passível de emissão de Cota de Reserva Ambiental"
    assert two_lines(first) != two_lines(second)


def test_codes_are_cut_in_tables() -> None:
    assert short_code(DEMO_CODE) == "MG-3121605-0C5F...38E2"
