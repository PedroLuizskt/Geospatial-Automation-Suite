from __future__ import annotations

import csv
import re
from dataclasses import replace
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
from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.land_cover import LandCoverResult
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, Municipality, State
from geosuite.exceptions import ConfigurationError, DataSourceError
from geosuite.ports import BoundaryUnit
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.testing import FakeEarthEngineGateway
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.land_cover import (
    CSV_COLUMNS,
    LandCoverReportOptions,
    LandCoverService,
    YearPixels,
    area_rows,
    export_land_cover,
    open_land_cover_service,
    output_paths,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
ACCESSED = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
DATASET = land_cover_dataset()
YEARS = (1985, 2025)
A4 = LandCoverReportOptions(
    years=YEARS, paper=PaperSize.A4, basemap=Basemap.NONE, today=date(2026, 12, 4)
)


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
    total = juiz_de_fora.area_ha() * 10_000
    return FakeEarthEngineGateway(
        {
            DATASET.band(1985): {3: 0.4 * total, 15: 0.5 * total, 24: 0.1 * total},
            DATASET.band(1995): {3: 0.4 * total, 15: 0.6 * total},
            DATASET.band(2005): {3: 0.4 * total, 15: 0.6 * total},
            DATASET.band(2015): {3: 0.4 * total, 15: 0.6 * total},
            DATASET.band(2025): {3: 0.3 * total, 15: 0.5 * total, 24: 0.15 * total, 99: 1.0},
        },
        {
            (DATASET.band(1985), DATASET.band(2025)): {
                (3, 3): 0.3 * total,
                (3, 15): 0.1 * total,
                (15, 24): 0.05 * total,
            }
        },
    )


def service_on(gateway: FakeEarthEngineGateway, *, fail: bool = False) -> LandCoverService:
    states = FakeStates(fail=fail)
    return LandCoverService(AOIService(NoDirectory(), states), states, gateway, DATASET)  # type: ignore[arg-type]


def page_texts(figure: Figure) -> str:
    """Every text of the page column on one line (wrapped rows joined again)."""
    return " ".join(" ".join(text.get_text().split()) for text in figure.axes[0].texts)


def test_report_has_a_map_per_year_and_a_summary(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    report = service_on(gateway).build(juiz_de_fora, A4)
    assert report.page_names == ("1985", "2025", "resumo")
    assert len(report.pages) == 3
    assert report.dataset is DATASET
    assert report.result.years == YEARS
    assert report.result.area_ha(2025, 24) == pytest.approx(0.15 * juiz_de_fora.area_ha())
    pixels = [call for call in gateway.calls if call.method == "class_pixels"]
    assert [call.bands for call in pixels] == [(DATASET.band(1985),), (DATASET.band(2025),)]
    assert [call.label for call in pixels] == ["Juiz de Fora/MG 1985", "Juiz de Fora/MG 2025"]
    first_map = page_texts(report.pages[0])
    assert "USO E COBERTURA DA TERRA" in first_map
    assert "1985 | MapBiomas Coleção 11" in first_map
    assert "Uso e cobertura" in first_map
    assert "MapBiomas, Cobertura e uso da terra (30 m) (Coleção 11)" in first_map
    assert "Sem mapa de fundo" in first_map
    summary = page_texts(report.pages[-1])
    assert "RESUMO MULTITEMPORAL" in summary
    assert "1985-2025 | MapBiomas Coleção 11" in summary
    assert "PRINCIPAIS TRANSIÇÕES (ha) 1985 > 2025" in summary
    assert "Classes fora da legenda da Coleção 11: 99." in summary
    assert "Projeção" not in summary  # no map frame on the summary page


def test_summary_only_in_english_with_a_basemap(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    options = LandCoverReportOptions(
        years=(2025,), maps=False, paper=PaperSize.A4, lang=Language.EN, author="Pedro Luiz"
    )
    report = service_on(gateway).build(juiz_de_fora, options)
    assert report.page_names == ("summary",)
    assert not any(call.method == "class_pixels" for call in gateway.calls)
    text = page_texts(report.pages[0])
    assert "MULTITEMPORAL SUMMARY" in text
    assert "2025 | MapBiomas Coleção 11" in text
    assert "MAIN TRANSITIONS" not in text
    assert "Pedro Luiz" in text


def test_map_pages_name_the_basemap(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    options = LandCoverReportOptions(years=(2025,), paper=PaperSize.A4, basemap=Basemap.ESRI)
    report = service_on(gateway).build(juiz_de_fora, options)
    text = page_texts(report.pages[0])
    assert "Tiles (C) Esri, Maxar" in text
    assert "Imagem de satélite (Esri World Imagery)" in text


def test_reports_without_state_context(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    assert "Malha estadual" in page_texts(service_on(gateway).build(juiz_de_fora, A4).pages[0])
    report = service_on(gateway, fail=True).build(juiz_de_fora, A4)
    assert "Malha estadual" not in page_texts(report.pages[0])
    assert "Malha municipal" in page_texts(report.pages[0])


def test_analyse_uses_the_default_years(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    result = service_on(gateway).analyse(juiz_de_fora)
    assert result.years == DATASET.default_years()
    assert service_on(gateway).analyse(juiz_de_fora, [2025], transitions=False).years == (2025,)


def test_year_pixels_read_the_band_of_the_year(gateway: FakeEarthEngineGateway) -> None:
    region = box(-43.6, -21.9, -43.3, -21.6)
    source = YearPixels(gateway, DATASET, 2025, region, "JF")
    grid = PixelGrid.covering("EPSG:4674", (-43.6, -43.3, -21.9, -21.6), (10, 10))
    assert source(grid).shape == (10, 10)
    assert gateway.calls[-1].bands == ("classification_2025",)
    assert gateway.calls[-1].label == "JF 2025"


def test_export_writes_every_file(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, A4)
    pdf = tmp_path / "out" / "jf.uso.pdf"
    written = export_land_cover(report, pdf)
    names = [path.name for path in written]
    assert names == [
        "jf.uso.pdf",
        "jf.uso_1985.png",
        "jf.uso_2025.png",
        "jf.uso_resumo.png",
        "jf.uso.json",
        "jf.uso.csv",
    ]
    assert written == output_paths(report, pdf, png=True, json=True, csv=True)
    assert all(path.stat().st_size > 0 for path in written)
    assert len(re.findall(rb"/Type\s*/Page[^s]", written[0].read_bytes())) == 3
    restored = LandCoverResult.model_validate_json(written[-2].read_text(encoding="utf-8"))
    assert restored == report.result
    with written[-1].open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == [*CSV_COLUMNS, "area_ha_1985", "area_ha_2025"]
    assert rows[1][:4] == ["15", "Pastagem", "14", "Agropecuária"]
    assert rows[-1][:4] == ["99", "Classe 99", "", ""]
    assert float(rows[1][5]) == pytest.approx(0.5 * juiz_de_fora.area_ha(), rel=1e-6)


def test_export_only_the_pdf(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, A4)
    written = export_land_cover(report, tmp_path / "jf.pdf", png=False, json=False, csv=False)
    assert [path.name for path in written] == ["jf.pdf"]
    assert output_paths(report, tmp_path / "jf.pdf", png=False, json=False, csv=False) == written


def test_prefetch_asks_for_the_grid_of_every_map(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI
) -> None:
    service = service_on(gateway)
    result = service.analyse(juiz_de_fora, YEARS)
    measured = len(gateway.calls)
    service.prefetch(juiz_de_fora, result, replace(A4, maps=False))
    assert len(gateway.calls) == measured
    service.prefetch(juiz_de_fora, result, A4)
    service.prefetch(juiz_de_fora, result)
    report = service.draw(juiz_de_fora, result, A4)
    pixels = gateway.calls[measured:]
    assert [call.method for call in pixels] == ["class_pixels"] * 6
    assert [call.bands for call in pixels[:2]] == [
        ("classification_1985",),
        ("classification_2025",),
    ]
    assert [call.grid for call in pixels[:2]] == [call.grid for call in pixels[4:]]
    assert pixels[2].grid != pixels[4].grid  # A3 by default
    assert report.result == result
    assert report.page_names == ("1985", "2025", "resumo")


def test_export_without_the_pdf(
    gateway: FakeEarthEngineGateway, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    report = service_on(gateway).build(juiz_de_fora, replace(A4, maps=False))
    pdf = tmp_path / "uso_solo.pdf"
    written = export_land_cover(report, pdf, document=False)
    assert [path.name for path in written] == [
        "uso_solo_resumo.png",
        "uso_solo.json",
        "uso_solo.csv",
    ]
    assert written == output_paths(report, pdf, png=True, json=True, csv=True, document=False)
    assert not pdf.exists()


def test_area_rows_in_english(gateway: FakeEarthEngineGateway, juiz_de_fora: AOI) -> None:
    result = service_on(gateway).analyse(juiz_de_fora, YEARS)
    rows = area_rows(result, DATASET, Language.EN)
    assert rows[0][:4] == [15, "Pasture", 14, "Farming"]
    assert rows[0][4] == pytest.approx(0.5 * juiz_de_fora.area_ha())


def test_open_land_cover_service_wires_ibge_and_earth_engine(tmp_path: Path) -> None:
    settings = load_settings(cache_dir=tmp_path / "cache", http_retries=0, ee_project="demo")
    with open_land_cover_service(settings, quality=MeshQuality.INTERMEDIARIA) as service:
        assert isinstance(service.aois, AOIService)
        assert service.dataset is DATASET
        assert isinstance(service._gateway, EarthEngineClient)
    with (
        pytest.raises(ConfigurationError, match="Unknown land cover dataset"),
        open_land_cover_service(settings, dataset_key="nope"),
    ):
        pass  # pragma: no cover - never reached
