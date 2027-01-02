"""The CAR report service: pages, files and wiring, over the demo world and the real zip."""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import cast

import pyogrio
import pytest
from shapely.geometry import box

from geosuite.adapters.http import HttpClient
from geosuite.adapters.sicar.archive import SicarArchive
from geosuite.adapters.sicar.consulta import ConsultaThemes
from geosuite.adapters.sicar.geoserver import SicarGeoServer
from geosuite.adapters.sicar.parquet import ParquetCar
from geosuite.config import Settings
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource
from geosuite.domain.features import Feature
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, Municipality, State
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.exceptions import ConfigurationError
from geosuite.ports import BoundaryUnit
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_municipality,
    demo_property,
)
from geosuite.workflows.car import (
    CarReportOptions,
    CarReportService,
    DossierReport,
    PropertyReport,
    csv_rows,
    default_pdf_path,
    export_car_report,
    feature_tables,
    open_car_service,
    output_paths,
)

FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "sicar" / "imovel_mg_3121605_feicoes.zip"
)
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
TOWN = (-45.2, -17.4, -45.0, -17.2)
OPTIONS = CarReportOptions(paper=PaperSize.A4, basemap=Basemap.NONE, author="Pedro")
MESH = Provenance(source="IBGE", dataset="Malha", uri="https://ibge.test/malhas")


class States:
    """Boxes for every state, MG around the demo world."""

    def boundary(self, unit: BoundaryUnit) -> AOI:
        assert isinstance(unit, State)
        index = list(UF).index(unit.uf)
        west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
        shape = (
            box(-51, -23, -40, -14) if unit.uf is UF.MG else box(west, south, west + 4, south + 6)
        )
        return AOI(unit=unit, geometry=shape, provenance=MESH)


def biomes() -> FakeFeatureService:
    return FakeFeatureService(
        {BIOME_LIMITS.name: [Feature(box(-60, -25, -38, -5), {"bioma": "Cerrado"})]}
    )


def demo_service(*, registry: bool = True, count: int = 6) -> CarReportService:
    record, themes = demo_property(DEMO_CODE, (-43.95, -18.2, -43.85, -18.1))
    grid = demo_municipality(BURITIZEIRO, TOWN, columns=count, rows=1)[:count]
    repository = FakeCarRepository([record, *grid])
    return CarReportService(
        None,  # type: ignore[arg-type]
        States(),
        repository,
        FakeCarThemes({DEMO_CODE: themes}, source=CarSource.ARCHIVE),
        biomes(),
        registry=repository if registry else None,
    )


def test_a_property_report_has_a_map_and_a_summary(tmp_path: Path) -> None:
    report = demo_service().build_property(DEMO_CODE.lower(), OPTIONS)
    assert isinstance(report, PropertyReport)
    assert report.page_names == ("mapa", "resumo")
    assert len(report.pages) == 2
    assert report.aoi.unit.code == DEMO_CODE
    files = export_car_report(report, tmp_path / "imovel.pdf")
    assert [path.name for path in files] == [
        "imovel.pdf",
        "imovel_mapa.png",
        "imovel_resumo.png",
        "imovel.json",
        "imovel.csv",
        "imovel.gpkg",
    ]
    assert files == output_paths(
        report, tmp_path / "imovel.pdf", png=True, json=True, csv=True, gpkg=True
    )
    data = json.loads((tmp_path / "imovel.json").read_text(encoding="utf-8"))
    assert data["unit"]["car_code"] == DEMO_CODE
    assert data["legal_reserve"]["status"] == "surplus"
    with (tmp_path / "imovel.csv").open(encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["row", "name", "area_ha", "share"]
    assert rows[1][:2] == ["property", "Área do imóvel"]
    assert sorted(pyogrio.list_layers(tmp_path / "imovel.gpkg")[:, 0]) == ["perimeter", "themes"]


def test_the_stamp_cites_perimeter_themes_biomes_and_states() -> None:
    service = demo_service()
    report = service.build_property(DEMO_CODE, OPTIONS)
    page = service._page(report.aoi, OPTIONS, [])
    assert [row for row, _ in page.sources] == ["Situação"]
    texts = [text.get_text() for ax in report.pages[0].axes for text in ax.texts]
    joined = " ".join(texts)
    assert "Imóveis (CAR)" in joined
    assert "Temas (CAR)" in joined
    assert "Biomas" in joined


def test_the_zip_is_cited_once(tmp_path: Path) -> None:
    archive = SicarArchive(FIXTURE)
    service = CarReportService(
        None,  # type: ignore[arg-type]
        States(),
        archive,
        archive,
        biomes(),
    )
    report = service.build_property(DEMO_CODE, OPTIONS)
    texts = " ".join(text.get_text() for ax in report.pages[0].axes for text in ax.texts)
    assert "Temas (CAR)" not in texts
    assert "Imóveis (CAR)" in texts
    assert report.result.area_ha == pytest.approx(35535.1827, abs=1e-3)
    files = export_car_report(report, tmp_path / "zip.pdf", png=False, json=False, csv=False)
    assert [path.name for path in files] == ["zip.pdf", "zip.gpkg"]


def test_a_dossier_has_a_map_and_a_summary(tmp_path: Path) -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN), provenance=MESH)
    options = CarReportOptions(paper=PaperSize.A4, basemap=Basemap.NONE, lang=Language.EN)
    report = demo_service().build_municipality(aoi, options)
    assert isinstance(report, DossierReport)
    assert report.page_names == ("map", "summary")
    assert report.result.count == 6
    texts = " ".join(text.get_text() for ax in report.pages[0].axes for text in ax.texts)
    assert "Boundaries" in texts
    files = export_car_report(report, tmp_path / "town.pdf", png=False)
    assert [path.name for path in files] == ["town.pdf", "town.json", "town.csv", "town.gpkg"]
    header, rows = csv_rows(report)
    assert header[0] == "cod_imovel"
    assert len(rows) == 6
    (table,) = feature_tables(report)
    assert table.name == "properties"
    assert len(table.rows) == 6
    assert pyogrio.read_info(tmp_path / "town.gpkg", layer="properties")["features"] == 6


def test_a_dossier_without_properties_has_no_geopackage(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    aoi = AOI(
        unit=Municipality(geocode="3106200", name="Belo Horizonte", uf=UF.MG), geometry=box(*TOWN)
    )
    report = demo_service().build_municipality(aoi, OPTIONS)
    assert report.result.count == 0
    _, rows = csv_rows(report)
    assert rows == []
    assert output_paths(
        report, tmp_path / "x.pdf", png=False, json=False, csv=False, gpkg=True
    ) == [tmp_path / "x.pdf"]
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        files = export_car_report(report, tmp_path / "x.pdf", png=False, json=False, csv=False)
    assert files == [tmp_path / "x.pdf"]
    assert "no property to write" in caplog.text


def test_measure_then_draw_a_property_and_a_dossier(tmp_path: Path) -> None:
    service = demo_service()
    measure = service.measure_property(DEMO_CODE)
    assert measure.aoi.unit.code == DEMO_CODE
    assert measure.aoi.provenance == measure.read.provenance
    assert measure.aoi.geometry.equals(measure.outcome.pieces.perimeter)
    report = service.draw_property(measure, OPTIONS)
    assert report.result == measure.outcome.result
    assert report.aoi == measure.aoi
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN), provenance=MESH)
    measured = service.measure_municipality(aoi)
    assert measured.outcome.result.count == 6
    dossier = service.draw_municipality(aoi, measured, OPTIONS)
    assert dossier.result == measured.outcome.result
    pdf = tmp_path / "car.pdf"
    written = export_car_report(dossier, pdf, png=False, gpkg=False, document=False)
    assert [path.name for path in written] == ["car.json", "car.csv"]
    assert written == output_paths(
        dossier, pdf, png=False, json=True, csv=True, gpkg=False, document=False
    )
    assert not pdf.exists()


def test_a_dossier_needs_a_registry_and_a_municipality() -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*TOWN))
    with pytest.raises(ConfigurationError, match="not a property zip"):
        demo_service(registry=False).build_municipality(aoi, OPTIONS)
    custom = AOI(unit=CustomArea(name="Gleba"), geometry=box(*TOWN))
    with pytest.raises(ValueError, match="made for a municipality"):
        demo_service().build_municipality(custom)
    with pytest.raises(ConfigurationError, match="not a property zip"):
        demo_service(registry=False).measure_municipality(aoi)


def test_default_file_names_follow_the_language() -> None:
    assert default_pdf_path("property", "mg-3121605-x", Language.PT_BR) == Path(
        "outputs/mg-3121605-x_car_imovel.pdf"
    )
    assert default_pdf_path("municipality", "mg-3109402-buritizeiro", Language.EN) == Path(
        "outputs/mg-3109402-buritizeiro_car_municipality.pdf"
    )


@pytest.mark.parametrize(
    ("source", "archive", "kind"),
    [
        (CarSource.WFS, None, SicarGeoServer),
        (CarSource.PARQUET, None, ParquetCar),
        (CarSource.WFS, FIXTURE, SicarArchive),
    ],
)
def test_the_service_is_wired_to_the_chosen_source(
    tmp_path: Path, source: CarSource, archive: Path | None, kind: type
) -> None:
    settings = Settings(cache_dir=tmp_path / "cache")
    with open_car_service(settings, source=source, archive=archive) as service:
        assert isinstance(service._perimeters, kind)
        if archive is None:
            assert isinstance(service._themes, ConsultaThemes)
            assert service._registry is service._perimeters
        else:
            assert service._themes is cast(object, service._perimeters)
            assert service._registry is None


def test_the_service_mounts_the_sicar_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[object] = []
    real = HttpClient

    def recording(**options: object) -> object:
        seen.append(options.get("mounts"))
        return real(**options)  # type: ignore[arg-type]

    monkeypatch.setattr("geosuite.workflows.car.HttpClient", recording)
    with open_car_service(Settings(cache_dir=tmp_path / "cache")):
        pass
    assert list(seen[0]) == ["https://geoserver.car.gov.br"]  # type: ignore[call-overload]


def test_without_state_sources_or_a_geopackage(tmp_path: Path) -> None:
    class BareStates(States):
        def boundary(self, unit: BoundaryUnit) -> AOI:
            return super().boundary(unit).model_copy(update={"provenance": None})

    record, themes = demo_property(DEMO_CODE, (-43.95, -18.2, -43.85, -18.1))
    service = CarReportService(
        None,  # type: ignore[arg-type]
        BareStates(),
        FakeCarRepository([record]),
        FakeCarThemes({DEMO_CODE: themes}),
        biomes(),
    )
    report = service.build_property(DEMO_CODE, OPTIONS)
    assert service._page(report.aoi, OPTIONS, []).sources == ()
    files = export_car_report(report, tmp_path / "p.pdf", png=False, json=False, gpkg=False)
    assert [path.name for path in files] == ["p.pdf", "p.csv"]
