from __future__ import annotations

import json
import logging
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from matplotlib.figure import Figure
from shapely.geometry import box

from geosuite.adapters.ibge.malhas import MeshQuality, parse_mesh
from geosuite.config import load_settings
from geosuite.core.crs import crs_label
from geosuite.core.geometry import area_m2
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, MacroRegion, Municipality, Region, State
from geosuite.exceptions import DataSourceError
from geosuite.ports import BoundaryUnit
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.workflows.aoi import LEGAL_AMAZON_NAME, AOIService
from geosuite.workflows.location_map import (
    LocationMapOptions,
    LocationMapService,
    _share_text,
    export_location_map,
    open_location_service,
    output_paths,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
ACCESSED = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
TODAY = date(2026, 12, 2)
A4 = LocationMapOptions(paper=PaperSize.A4, basemap=Basemap.NONE, today=TODAY)


def provenance(dataset: str) -> Provenance:
    return Provenance(
        source="IBGE - API de Malhas v3",
        dataset=dataset,
        version="qualidade minima",
        uri="https://servicodados.ibge.gov.br/api/v3/malhas/estados",
        accessed_at=ACCESSED,
    )


def state_box(uf: UF) -> AOI:
    """A 4 x 6 degree box per state, laid out on a grid over Brazil."""
    index = list(UF).index(uf)
    west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
    return AOI(
        unit=State(uf=uf),
        geometry=box(west, south, west + 4, south + 6),
        provenance=provenance("Malha estadual"),
    )


class FakeStates:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls = 0
        self.fail = fail

    def boundary(self, unit: BoundaryUnit) -> AOI:
        self.calls += 1
        if self.fail:
            raise DataSourceError("IBGE Malhas: HTTP 503")
        assert isinstance(unit, State)
        return state_box(unit.uf)


class NoDirectory:
    def gazetteer(self) -> object:
        raise AssertionError("not used")


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    """Basemaps would download tiles; pretend they were drawn."""

    def fake_basemap(_ax: object, _crs: object, basemap: Basemap, **_options: object) -> str | None:
        return None if basemap is Basemap.NONE else "Tiles (C) Esri, Maxar"

    monkeypatch.setattr(layout, "add_basemap", fake_basemap)


@pytest.fixture
def states() -> FakeStates:
    return FakeStates()


@pytest.fixture
def service(states: FakeStates) -> LocationMapService:
    return LocationMapService(AOIService(NoDirectory(), states), states)  # type: ignore[arg-type]


@pytest.fixture
def juiz_de_fora() -> AOI:
    geometry = parse_mesh(
        (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes(), "3136702"
    )
    return AOI(
        unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
        geometry=geometry,
        provenance=provenance("Malha municipal").model_copy(update={"version": "qualidade maxima"}),
    )


def page_texts(figure: Figure) -> list[str]:
    return [text.get_text() for text in figure.axes[0].texts]


def test_municipality_sheet_and_summary(service: LocationMapService, juiz_de_fora: AOI) -> None:
    result = service.build(juiz_de_fora, A4)
    summary = result.summary
    assert summary.unit == juiz_de_fora.unit
    assert summary.area_ha == pytest.approx(juiz_de_fora.area_ha(), rel=1e-9)
    assert summary.area_km2 == pytest.approx(summary.area_ha / 100, rel=1e-6)
    assert 150 < summary.perimeter_km < 400  # the minima mesh smooths the outline
    assert summary.centroid == pytest.approx((-43.46, -21.74), abs=0.02)
    assert summary.extent_km[0] > 40
    assert summary.legal_amazon_share == 0.0
    assert summary.map_crs == "EPSG:31983"
    assert summary.paper == "A4"
    assert summary.basemap is None
    assert summary.scale_denominator == result.sheet.frame.scale_denominator
    assert [source.dataset for source in summary.sources] == ["Malha municipal", "Malha estadual"]
    figure = result.sheet.figure
    assert len(figure.axes) == 4  # page, main map, Brazil and Minas Gerais insets
    texts = page_texts(figure)
    assert "MAPA DE LOCALIZAÇÃO" in texts
    assert "Minas Gerais" in texts
    assert "Brasil" in texts
    assert any("Amazônia Legal : fora" in text for text in texts)
    assert any(text.startswith("Data") and "02/12/2026" in text for text in texts)
    assert not any("Limites estaduais" in text for text in texts)
    assert "Sem mapa de fundo" in texts


def test_state_in_english_with_basemap_and_stamp_fields(service: LocationMapService) -> None:
    options = LocationMapOptions(
        paper=PaperSize.A4,
        lang=Language.EN,
        author="Pedro Luiz",
        organization="geosuite portfolio",
        today=TODAY,
    )
    pa = state_box(UF.PA)
    result = service.build(pa, options)
    assert result.summary.legal_amazon_share == 1.0
    assert result.summary.basemap == "Tiles (C) Esri, Maxar"
    assert result.summary.map_crs == crs_label(pa.metric_crs())
    assert len(result.sheet.figure.axes) == 3  # one inset: Brazil
    texts = page_texts(result.sheet.figure)
    assert "LOCATION MAP" in texts
    assert "State boundaries (IBGE)" in texts
    assert "Satellite image (Esri)" in texts
    assert any("Legal Amazon : entirely" in text for text in texts)
    assert any("Pedro Luiz" in text for text in texts)
    assert any("geosuite portfolio" in text for text in texts)
    assert any("Tiles (C) Esri, Maxar" in text for text in texts)


def test_region_share_is_weighted_by_state_area(service: LocationMapService) -> None:
    members = [uf for uf in UF if uf.region is MacroRegion.CENTRO_OESTE]
    areas = {uf: area_m2(state_box(uf).geometry, "EPSG:4674") for uf in members}
    region = AOI(unit=Region(region=MacroRegion.CENTRO_OESTE), geometry=box(-61, -24, -45, -7))
    result = service.build(region, A4)
    expected = areas[UF.MT] / sum(areas.values())
    assert result.summary.legal_amazon_share == pytest.approx(expected, rel=1e-6)
    texts = page_texts(result.sheet.figure)
    assert any("Amazônia Legal : parcial" in text for text in texts)
    assert [source.dataset for source in result.summary.sources] == ["Malha estadual"]


def test_legal_amazon_and_other_custom_areas(service: LocationMapService) -> None:
    amazon = AOI(unit=CustomArea(name=LEGAL_AMAZON_NAME), geometry=box(-74, -18, -44, 5))
    assert service.build(amazon, A4).summary.legal_amazon_share == 1.0
    farm = service.build(AOI(unit=CustomArea(name="Fazenda"), geometry=box(-44, -20, -43, -19)), A4)
    assert farm.summary.legal_amazon_share is None
    assert not any("Amazônia Legal" in text for text in page_texts(farm.sheet.figure))


def test_state_meshes_are_fetched_once(
    service: LocationMapService, states: FakeStates, juiz_de_fora: AOI
) -> None:
    service.build(juiz_de_fora, A4)
    service.build(state_box(UF.MG), A4)
    assert states.calls == len(UF)


def test_map_is_drawn_without_context_when_states_fail(
    juiz_de_fora: AOI, caplog: pytest.LogCaptureFixture
) -> None:
    failing = FakeStates(fail=True)
    service = LocationMapService(AOIService(NoDirectory(), failing), failing)  # type: ignore[arg-type]
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        result = service.build(juiz_de_fora, A4)
        region = service.build(
            AOI(unit=Region(region=MacroRegion.SUL), geometry=box(-57, -33, -48, -22)), A4
        )
    assert "Situation maps drawn without state context" in caplog.text
    assert failing.calls == 1
    assert len(result.sheet.figure.axes) == 3  # only the Brazil inset, with the AOI
    assert region.summary.legal_amazon_share is None
    assert [source.dataset for source in result.summary.sources] == ["Malha municipal"]


def test_default_options(service: LocationMapService, juiz_de_fora: AOI) -> None:
    result = service.build(juiz_de_fora)
    assert result.options.paper is PaperSize.A3
    assert result.summary.paper == "A3"
    assert result.summary.basemap == "Tiles (C) Esri, Maxar"


@pytest.mark.parametrize(
    ("share", "lang", "expected"),
    [
        (1.0, Language.PT_BR, "integral"),
        (0.99996, Language.EN, "entirely"),
        (0.0, Language.PT_BR, "fora"),
        (0.3712, Language.PT_BR, "parcial (37,1%)"),
        (0.3712, Language.EN, "partly (37.1%)"),
    ],
)
def test_share_text(share: float, lang: Language, expected: str) -> None:
    assert _share_text(share, lang) == expected


def test_output_paths() -> None:
    names = [path.name for path in output_paths(Path("o/jf.pdf"), png=False, json=True, kmz=False)]
    assert names == ["jf.pdf", "jf.json"]


def test_export_writes_every_file(
    service: LocationMapService, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    options = LocationMapOptions(
        paper=PaperSize.A4, basemap=Basemap.NONE, author="Pedro Luiz", today=TODAY
    )
    result = service.build(juiz_de_fora, options)
    written = export_location_map(result, tmp_path / "maps" / "jf.pdf", kmz=True)
    assert [path.name for path in written] == ["jf.pdf", "jf.png", "jf.json", "jf.kmz"]
    pdf = written[0].read_bytes()
    assert pdf.startswith(b"%PDF")
    assert b"Pedro Luiz" in pdf
    summary = json.loads(written[2].read_text(encoding="utf-8"))
    assert summary["unit"]["kind"] == "municipality"
    assert summary["map_crs"] == "EPSG:31983"
    assert summary["sources"][0]["dataset"] == "Malha municipal"
    with zipfile.ZipFile(written[3]) as archive:
        assert b"Juiz de Fora/MG" in archive.read("doc.kml")


def test_export_pdf_only(service: LocationMapService, juiz_de_fora: AOI, tmp_path: Path) -> None:
    result = service.build(juiz_de_fora, A4)
    written = export_location_map(result, tmp_path / "jf.pdf", png=False, json=False)
    assert [path.name for path in written] == ["jf.pdf"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["jf.pdf"]


def test_export_without_the_pdf(
    service: LocationMapService, juiz_de_fora: AOI, tmp_path: Path
) -> None:
    result = service.build(juiz_de_fora, A4)
    pdf = tmp_path / "localizacao.pdf"
    written = export_location_map(result, pdf, png=False, document=False)
    assert [path.name for path in written] == ["localizacao.json"]
    assert written == output_paths(pdf, png=False, json=True, kmz=False, document=False)
    assert not pdf.exists()


def test_open_location_service_wires_the_ibge_adapters(tmp_path: Path) -> None:
    settings = load_settings(cache_dir=tmp_path / "cache", http_retries=0)
    with open_location_service(settings, quality=MeshQuality.INTERMEDIARIA) as service:
        assert isinstance(service.aois, AOIService)
        assert service._context.quality is MeshQuality.MINIMA  # type: ignore[attr-defined]
