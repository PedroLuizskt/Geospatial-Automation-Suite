from __future__ import annotations

import csv
import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest
from matplotlib.figure import Figure
from shapely.geometry import box

from geosuite.adapters.features import FeatureClient
from geosuite.adapters.ibge.malhas import MeshQuality, parse_mesh
from geosuite.config import load_settings
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import get_vector_theme
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, Municipality, State
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY, DrainageNetwork, DrainageTheme
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.domain.vector_themes.vegetation import VEGETATION
from geosuite.ports import BoundaryUnit
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.testing import FakeFeatureService
from geosuite.testing.vector_demo import demo_features
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.vectors import (
    CLASS_CSV_HEADER,
    ORDER_CSV_HEADER,
    DrainageReport,
    VectorReport,
    VectorReportOptions,
    VectorThemeService,
    csv_rows,
    export_vector_report,
    feature_tables,
    open_vector_service,
    output_paths,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
ACCESSED = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
TODAY = date(2026, 12, 17)
A4 = VectorReportOptions(paper=PaperSize.A4, basemap=Basemap.NONE, today=TODAY)


def provenance(dataset: str) -> Provenance:
    return Provenance(
        source="IBGE - API de Malhas v3",
        dataset=dataset,
        version="qualidade minima",
        uri="https://servicodados.ibge.gov.br/api/v3/malhas",
        accessed_at=ACCESSED,
    )


class FakeStates:
    def boundary(self, unit: BoundaryUnit) -> AOI:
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


def service_on(features: FakeFeatureService) -> VectorThemeService:
    states = FakeStates()
    return VectorThemeService(AOIService(NoDirectory(), states), states, features)  # type: ignore[arg-type]


def page_texts(figure: Figure) -> str:
    """Every text of the page column on one line (wrapped rows joined again)."""
    return " ".join(" ".join(text.get_text().split()) for text in figure.axes[0].texts)


def polygon_report(aoi: AOI, theme: VectorTheme, options: VectorReportOptions = A4) -> VectorReport:
    return service_on(demo_features(aoi.geometry.bounds)).build(aoi, theme, options)


def test_soils_report_has_a_map_and_a_summary(juiz_de_fora: AOI) -> None:
    features = demo_features(juiz_de_fora.geometry.bounds)
    report = service_on(features).build(juiz_de_fora, SOILS, A4)
    assert report.page_names == ("mapa", "resumo")
    assert len(report.pages) == 2
    assert features.calls[0].label == "Juiz de Fora/MG"
    assert len(report.pieces.geometries) == len(report.pieces.class_ids)
    first = page_texts(report.pages[0])
    assert "SOLOS" in first
    assert "IBGE | Pedologia" in first
    assert "Latossolo" in first
    assert "Escala do mapeamento : 1:250.000" in first
    assert "Sem mapa de fundo" in first
    assert "Malha estadual" in first
    summary = page_texts(report.pages[1])
    assert "SOLOS - RESUMO" in summary
    assert "ÁREAS POR CLASSE (ha)" in summary
    assert "OBSERVAÇÕES" in summary
    assert "1:5.000.000" in summary  # the note on the scale of the v1 soils
    assert "CRS do mapa" not in summary


def test_english_report_names_classes_as_published(juiz_de_fora: AOI) -> None:
    options = VectorReportOptions(
        paper=PaperSize.A4, basemap=Basemap.ESRI, lang=Language.EN, today=TODAY
    )
    report = polygon_report(juiz_de_fora, VEGETATION, options)
    assert report.page_names == ("map", "summary")
    assert "Tiles (C) Esri" in page_texts(report.pages[0])
    assert "Class names as IBGE publishes them" in page_texts(report.pages[1])


def test_drainage_report_chooses_the_network(juiz_de_fora: AOI) -> None:
    features = demo_features(juiz_de_fora.geometry.bounds)
    report = service_on(features).build_drainage(juiz_de_fora, HYDROGRAPHY, A4)
    assert report.result.network == "5k"
    assert report.result.springs == 6
    first = page_texts(report.pages[0])
    assert "HIDROGRAFIA" in first
    assert "BHO 2017 5k" in first
    assert "Nascente (6)" in first
    summary = page_texts(report.pages[1])
    assert "RIOS PRINCIPAIS (km)" in summary
    assert "Rede 5k escolhida pela área da unidade" in summary
    forced = VectorReportOptions(
        paper=PaperSize.A4, basemap=Basemap.NONE, today=TODAY, network=DrainageNetwork.COARSE
    )
    coarse = service_on(features).build_drainage(juiz_de_fora, HYDROGRAPHY, forced)
    assert coarse.result.edition == "BHO 2017 50k"
    assert "Rede 50k pedida com --network." in page_texts(coarse.pages[1])


def test_measure_then_draw_is_build(juiz_de_fora: AOI, tmp_path: Path) -> None:
    features = demo_features(juiz_de_fora.geometry.bounds)
    service = service_on(features)
    outcome = service.measure(juiz_de_fora, SOILS)
    report = service.draw(juiz_de_fora, SOILS, outcome, A4)
    assert report.result == outcome.result
    assert report.pieces is outcome.pieces
    assert report.result.classes == polygon_report(juiz_de_fora, SOILS).result.classes
    network = service.measure_drainage(juiz_de_fora, HYDROGRAPHY, DrainageNetwork.COARSE)
    assert network.result.network == "50k"
    drawn = service.draw_drainage(juiz_de_fora, HYDROGRAPHY, network)
    assert drawn.result == network.result
    pdf = tmp_path / "solos.pdf"
    written = export_vector_report(report, pdf, png=False, document=False)
    assert [path.name for path in written] == ["solos.json", "solos.csv", "solos.gpkg"]
    assert written == output_paths(
        report, pdf, png=False, json=True, csv=True, gpkg=True, document=False
    )
    assert not pdf.exists()


def test_csv_rows_and_layers(juiz_de_fora: AOI) -> None:
    report = polygon_report(juiz_de_fora, VEGETATION)
    header, rows = csv_rows(report)
    assert header == CLASS_CSV_HEADER
    assert sum(float(str(row[3])) for row in rows) == pytest.approx(1.0)
    (layer,) = feature_tables(report)
    assert layer.name == "classes"
    assert set(layer.rows[0]) == {"class_id", "class_name", "area_ha", "grouping"}
    plain = polygon_report(juiz_de_fora, SOILS)
    assert "grouping" not in feature_tables(plain)[0].rows[0]
    drainage = service_on(demo_features(juiz_de_fora.geometry.bounds)).build_drainage(
        juiz_de_fora, HYDROGRAPHY, A4
    )
    header, rows = csv_rows(drainage)
    assert header == ORDER_CSV_HEADER
    assert [row[0] for row in rows] == [1, 2, 3, 4]
    stretches, springs = feature_tables(drainage)
    assert stretches.rows[0].keys() == {"cotrecho", "river", "strahler", "length_km"}
    assert len(springs.rows) == 6


def test_export_writes_every_file(juiz_de_fora: AOI, tmp_path: Path) -> None:
    report = polygon_report(juiz_de_fora, GEOMORPHOLOGY)
    pdf = tmp_path / "out" / "jf_geomorfologia.pdf"
    written = export_vector_report(report, pdf)
    expected = output_paths(report, pdf, png=True, json=True, csv=True, gpkg=True)
    assert written == expected
    assert [path.name for path in written] == [
        "jf_geomorfologia.pdf",
        "jf_geomorfologia_mapa.png",
        "jf_geomorfologia_resumo.png",
        "jf_geomorfologia.json",
        "jf_geomorfologia.csv",
        "jf_geomorfologia.gpkg",
    ]
    assert all(path.stat().st_size > 0 for path in written)
    assert json.loads(written[3].read_text(encoding="utf-8"))["theme"] == "geomorphology"
    with written[4].open(encoding="utf-8") as handle:
        assert next(csv.reader(handle)) == list(CLASS_CSV_HEADER)
    assert [name for name, _ in pyogrio.list_layers(written[5])] == ["classes"]
    frame = gpd.read_file(written[5])
    assert frame.crs.to_epsg() == 4674
    only_pdf = export_vector_report(report, pdf, png=False, json=False, csv=False, gpkg=False)
    assert only_pdf == [pdf]


def test_export_of_drainage_and_of_an_empty_unit(
    juiz_de_fora: AOI, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    drainage = service_on(demo_features(juiz_de_fora.geometry.bounds)).build_drainage(
        juiz_de_fora, HYDROGRAPHY, A4
    )
    written = export_vector_report(drainage, tmp_path / "jf_hidrografia.pdf", png=False)
    layers = {name for name, _ in pyogrio.list_layers(written[-1])}
    assert layers == {"stretches", "springs"}
    empty: DrainageReport = service_on(FakeFeatureService()).build_drainage(
        juiz_de_fora, HYDROGRAPHY, A4
    )
    pdf = tmp_path / "vazio.pdf"
    assert output_paths(empty, pdf, png=False, json=False, csv=False, gpkg=True) == [pdf]
    with caplog.at_level(logging.WARNING):
        assert export_vector_report(empty, pdf, png=False, json=False, csv=False) == [pdf]
    assert "no GeoPackage written" in caplog.text
    nothing = service_on(FakeFeatureService()).build(juiz_de_fora, SOILS, A4)
    assert output_paths(nothing, pdf, png=False, json=False, csv=False, gpkg=True) == [pdf]


def test_default_options(juiz_de_fora: AOI) -> None:
    report = polygon_report(juiz_de_fora, get_vector_theme("biomes"), None)  # type: ignore[arg-type]
    assert report.options.paper is PaperSize.A3
    theme = get_vector_theme("hydrography")
    assert isinstance(theme, DrainageTheme)
    drainage = service_on(demo_features(juiz_de_fora.geometry.bounds)).build_drainage(
        juiz_de_fora, theme
    )
    assert drainage.options.network is None


def test_open_vector_service_wires_ibge_and_ana(tmp_path: Path) -> None:
    settings = load_settings(cache_dir=tmp_path / "cache", http_retries=0)
    with open_vector_service(settings, quality=MeshQuality.INTERMEDIARIA) as service:
        assert isinstance(service.aois, AOIService)
        assert isinstance(service._features, FeatureClient)
