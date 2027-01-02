from __future__ import annotations

import csv
import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from matplotlib.figure import Figure
from shapely.geometry import box

from geosuite.adapters.earthengine.client import EarthEngineClient
from geosuite.adapters.ibge.malhas import MeshQuality, parse_mesh
from geosuite.config import load_settings
from geosuite.core.raster import PixelGrid
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import get_theme
from geosuite.domain.periods import Period
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, Municipality, State
from geosuite.domain.themes.results import ThemeResult
from geosuite.exceptions import DataSourceError
from geosuite.ports import BoundaryUnit
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.testing import FakeEarthEngineGateway
from geosuite.testing.demo import demo_gateway
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.themes import (
    CSV_HEADER,
    LayerPixels,
    ThemeReportOptions,
    ThemeService,
    class_rows,
    export_theme,
    open_theme_service,
    output_paths,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
ACCESSED = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 9)
A4 = ThemeReportOptions(paper=PaperSize.A4, basemap=Basemap.NONE, today=TODAY)


def provenance(dataset: str) -> Provenance:
    return Provenance(
        source="IBGE - API de Malhas v3",
        dataset=dataset,
        version="qualidade minima",
        uri="https://servicodados.ibge.gov.br/api/v3/malhas",
        accessed_at=ACCESSED,
    )


class FakeStates:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail

    def boundary(self, unit: BoundaryUnit) -> AOI:
        if self.fail:
            raise DataSourceError("IBGE Malhas: HTTP 503")
        assert isinstance(unit, State)
        index = list(UF).index(unit.uf)
        west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
        geometry = (
            box(-51, -23, -40, -14) if unit.uf is UF.MG else box(west, south, west + 4, south + 6)
        )
        return AOI(unit=unit, geometry=geometry, provenance=provenance("Malha estadual"))


class NoDirectory:
    def gazetteer(self) -> object:
        raise AssertionError("not used")


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_basemap(_ax: object, _crs: object, basemap: Basemap, **_options: object) -> str | None:
        return None if basemap is Basemap.NONE else "Tiles (C) Esri, Maxar"

    monkeypatch.setattr(layout, "add_basemap", fake_basemap)


@pytest.fixture
def juiz_de_fora() -> AOI:
    geometry = parse_mesh(
        (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes(), "3136702"
    )
    return AOI(
        unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
        geometry=geometry,
        provenance=provenance("Malha municipal"),
    )


@pytest.fixture
def gateway(juiz_de_fora: AOI) -> FakeEarthEngineGateway:
    return demo_gateway(juiz_de_fora.area_ha() * 10_000)


def service_on(gateway: FakeEarthEngineGateway, *, fail: bool = False) -> ThemeService:
    states = FakeStates(fail=fail)
    return ThemeService(AOIService(NoDirectory(), states), states, gateway)  # type: ignore[arg-type]


def page_texts(figure: Figure) -> str:
    """Every text of the page column on one line (wrapped rows joined again)."""
    return " ".join(" ".join(text.get_text().split()) for text in figure.axes[0].texts)


def test_report_has_a_map_and_a_summary(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    report = service_on(gateway).build(juiz_de_fora, get_theme("slope"), A4)
    assert report.page_names == ("mapa", "resumo")
    assert len(report.pages) == 2
    assert report.theme.key == "slope"
    pixels = [call for call in gateway.calls if call.method == "layer_pixels"]
    assert len(pixels) == 1
    assert pixels[0].label == "Juiz de Fora/MG"
    first = page_texts(report.pages[0])
    assert "DECLIVIDADE" in first
    assert "NASA NASADEM_HGT v001" in first
    assert "CLASSES DE RELEVO (EMBRAPA)" in first
    assert "Relevo : NASA, NASADEM" in first
    assert "Malha estadual" in first
    assert "Sem mapa de fundo" in first
    summary = page_texts(report.pages[1])
    assert "DECLIVIDADE - RESUMO" in summary
    assert "ÁREAS POR CLASSE (ha)" in summary
    assert "OBSERVAÇÕES" in summary
    assert "Projeção" not in summary  # no map frame on the summary page


def test_periods_appear_in_the_subtitle(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    report = service_on(gateway).build(juiz_de_fora, get_theme("precipitation"), A4)
    assert report.result.period == Period.span(1996, 2025)
    assert "1996-2025 | UCSB Climate Hazards Center v3.0" in page_texts(report.pages[0])
    chosen = ThemeReportOptions(
        period=Period.span(2001, 2010), paper=PaperSize.A4, basemap=Basemap.NONE, today=TODAY
    )
    again = service_on(gateway).build(juiz_de_fora, get_theme("precipitation"), chosen)
    assert again.result.period == Period.span(2001, 2010)


def test_english_report_with_a_basemap_and_author(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    options = ThemeReportOptions(
        paper=PaperSize.A4, lang=Language.EN, author="Pedro Luiz", organization="Lab", today=TODAY
    )
    report = service_on(gateway).build(juiz_de_fora, get_theme("ndvi"), options)
    assert report.page_names == ("map", "summary")
    first = page_texts(report.pages[0])
    assert "VEGETATION INDEX (NDVI)" in first
    assert "07/2025 | ESA Copernicus S2_SR_HARMONIZED" in first
    assert "Tiles (C) Esri, Maxar" in first
    assert "Satellite image (Esri)" in first
    assert "Pedro Luiz" in first
    assert "SUMMARY" in page_texts(report.pages[1])


def test_reports_without_state_context(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    report = service_on(gateway, fail=True).build(juiz_de_fora, get_theme("forest-type"), A4)
    assert "Malha estadual" not in page_texts(report.pages[0])
    assert "Malha municipal" in page_texts(report.pages[0])


def test_analyse_uses_the_default_period(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    service = service_on(gateway)
    carbon = service.analyse(juiz_de_fora, get_theme("soil-carbon"))
    assert carbon.period == Period(years=(1985, 1995, 2005, 2015, 2024))
    slope = service.analyse(juiz_de_fora, get_theme("slope"))
    assert slope.period is None
    chosen = service.analyse(juiz_de_fora, get_theme("soil-carbon"), Period(years=(2024,)))
    assert chosen.period == Period(years=(2024,))


def test_layer_pixels_read_the_class_layer(gateway: FakeEarthEngineGateway) -> None:
    layer = get_theme("slope").plan(None).classes
    source = LayerPixels(gateway, layer, box(-43.6, -21.9, -43.3, -21.6), "JF")
    grid = PixelGrid.covering("EPSG:4674", (-43.6, -43.3, -21.9, -21.6), (10, 10))
    assert source(grid).shape == (10, 10)
    assert gateway.calls[-1].layer == layer.key()
    assert gateway.calls[-1].label == "JF"


def test_export_writes_every_file(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, get_theme("slope"), A4)
    pdf = tmp_path / "out" / "jf_declividade.pdf"
    written = export_theme(report, pdf)
    assert [path.name for path in written] == [
        "jf_declividade.pdf",
        "jf_declividade_mapa.png",
        "jf_declividade_resumo.png",
        "jf_declividade.json",
        "jf_declividade.csv",
    ]
    assert written == output_paths(report, pdf, png=True, json=True, csv=True)
    assert all(path.stat().st_size > 0 for path in written)
    assert len(re.findall(rb"/Type\s*/Page[^s]", written[0].read_bytes())) == 2
    restored = ThemeResult.model_validate_json(written[-2].read_text(encoding="utf-8"))
    assert restored == report.result
    with written[-1].open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == list(CSV_HEADER)
    assert rows[1][:2] == ["1", "Plano (0-3%)"]
    assert float(rows[1][3]) == pytest.approx(0.12, rel=1e-3)


def test_export_only_the_pdf(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, get_theme("forest-type"), A4)
    written = export_theme(report, tmp_path / "f.pdf", png=False, json=False, csv=False)
    assert [path.name for path in written] == ["f.pdf"]
    assert output_paths(report, tmp_path / "f.pdf", png=False, json=False, csv=False) == written


def test_prefetch_asks_for_the_grid_the_map_draws(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    service = service_on(gateway)
    theme = get_theme("slope")
    result = service.analyse(juiz_de_fora, theme)
    measured = len(gateway.calls)
    service.prefetch(juiz_de_fora, theme, result, A4)
    service.prefetch(juiz_de_fora, theme, result)
    report = service.draw(juiz_de_fora, theme, result, A4)
    assert len(gateway.calls) == measured + 3
    prefetched, default, drawn = gateway.calls[measured:]
    assert {prefetched.method, default.method, drawn.method} == {"layer_pixels"}
    assert prefetched.grid == drawn.grid
    assert default.grid != drawn.grid  # A3 by default: a larger frame
    assert report.result == result
    assert report.page_names == ("mapa", "resumo")


def test_export_without_the_pdf(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, get_theme("evi"), A4)
    pdf = tmp_path / "data" / "evi.pdf"
    written = export_theme(report, pdf, png=False, document=False)
    assert [path.name for path in written] == ["evi.json", "evi.csv"]
    assert written == output_paths(report, pdf, png=False, json=True, csv=True, document=False)
    assert not pdf.exists()


def test_class_rows_in_english_keep_the_legend_order(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    texture = get_theme("soil-texture")
    result = service_on(gateway).analyse(juiz_de_fora, texture)
    rows = class_rows(result, texture, Language.EN)
    assert [row[1] for row in rows] == [
        "Coarse fragments",
        "Very clayey",
        "Clayey",
        "Sandy",
        "Medium (loamy)",
    ]
    forest = get_theme("forest-type")
    shares = class_rows(service_on(gateway).analyse(juiz_de_fora, forest), forest, Language.PT_BR)
    assert shares[0][3] == pytest.approx(0.06, rel=1e-3)  # share of the unit


def test_class_rows_of_unknown_classes_and_empty_units(juiz_de_fora: AOI) -> None:
    texture = get_theme("soil-texture")
    empty = service_on(FakeEarthEngineGateway()).analyse(juiz_de_fora, texture)
    assert class_rows(empty, texture, Language.EN) == []
    area = juiz_de_fora.area_ha() * 10_000
    odd = FakeEarthEngineGateway(
        surfaces={
            "projects/mapbiomas-public/assets/brazil/soil/collection3/"
            "mapbiomas_brazil_collection3_soil_textural_group_v1#000_030": [(42.0, area)]
        }
    )
    rows = class_rows(service_on(odd).analyse(juiz_de_fora, texture), texture, Language.EN)
    assert rows[0][:2] == [42, "Class 42"]


def test_open_theme_service_wires_ibge_and_earth_engine(tmp_path: Path) -> None:
    settings = load_settings(cache_dir=tmp_path / "cache", http_retries=0, ee_project="demo")
    with open_theme_service(settings, quality=MeshQuality.INTERMEDIARIA) as service:
        assert isinstance(service.aois, AOIService)
        assert isinstance(service._gateway, EarthEngineClient)
