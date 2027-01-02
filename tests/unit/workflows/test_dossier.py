from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from matplotlib.figure import Figure
from shapely.geometry import box

from geosuite.adapters.ibge.malhas import parse_mesh
from geosuite.config import load_settings
from geosuite.core.forest_code import ReserveStatus
from geosuite.core.geometry import Polygonal
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource
from geosuite.domain.catalog import get_theme, land_cover_dataset
from geosuite.domain.features import Feature, FeatureLayer
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, Municipality, State
from geosuite.domain.vector_themes.soils import SOIL_ORDERS, SOILS
from geosuite.exceptions import AOINotFoundError, DataSourceError, ExportError
from geosuite.ports import BoundaryUnit
from geosuite.rendering import layout
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.dossier import render_contents
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.testing import FakeEarthEngineGateway, FakeFeatureService
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_municipality,
    demo_property,
)
from geosuite.testing.demo import demo_gateway
from geosuite.testing.vector_demo import demo_features
from geosuite.workflows import dossier as dossier_module
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.car import CarReportService
from geosuite.workflows.dossier import (
    DossierManifest,
    DossierOptions,
    DossierService,
    SectionStatus,
    SharedBoundaries,
    car_property_fact,
    dossier_pdf_path,
    open_dossier_service,
    run_job,
    section_source,
    section_title,
    theme_fact,
    vector_fact,
)
from geosuite.workflows.jobs import load_job, parse_job, plan_job
from geosuite.workflows.land_cover import LandCoverService
from geosuite.workflows.location_map import LocationMapService
from geosuite.workflows.themes import ThemeService
from geosuite.workflows.vectors import VectorThemeService

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures" / "ibge"
EXAMPLES = ROOT / "examples" / "jobs"
TODAY = date(2026, 12, 30)
JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
MESH = parse_mesh((FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes(), "3136702")
PROPERTY_BOUNDS = (-43.95, -18.2, -43.85, -18.1)
PROVENANCE = Provenance(
    source="IBGE - API de Malhas v3",
    dataset="Malha municipal",
    version="qualidade minima",
    uri="https://servicodados.ibge.gov.br/api/v3/malhas",
    accessed_at=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
)


class Boundaries:
    """Juiz de Fora from the fixture, boxes for the states, and every request counted."""

    def __init__(self) -> None:
        self.asked: list[BoundaryUnit] = []

    def boundary(self, unit: BoundaryUnit) -> AOI:
        self.asked.append(unit)
        if isinstance(unit, State):
            index = list(UF).index(unit.uf)
            west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
            shape = (
                box(-51, -23, -40, -14)
                if unit.uf is UF.MG
                else box(west, south, west + 4, south + 6)
            )
            return AOI(unit=unit, geometry=shape, provenance=PROVENANCE)
        return AOI(unit=unit, geometry=MESH, provenance=PROVENANCE)


class Directory:
    def gazetteer(self) -> Gazetteer:
        return Gazetteer([JUIZ_DE_FORA])


@dataclass
class FailingFeatures(FakeFeatureService):
    """The demo features, with some layers down."""

    down: frozenset[str] = frozenset()

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        if layer.name in self.down:
            raise DataSourceError(f"IBGE GeoServer: {layer.name} answered HTTP 503")
        return super().features(layer, region, label=label)


@dataclass
class World:
    service: DossierService
    boundaries: Boundaries
    gateway: FakeEarthEngineGateway
    car_sources: list[tuple[CarSource, Path | None]]


def world(*, down: frozenset[str] = frozenset()) -> World:
    boundaries = Boundaries()
    aois = AOIService(Directory(), boundaries)
    context = SharedBoundaries(boundaries)
    area_m2 = AOI(unit=JUIZ_DE_FORA, geometry=MESH).area_ha() * 10_000
    gateway = demo_gateway(area_m2)
    dataset = land_cover_dataset()
    covers = FakeEarthEngineGateway(
        areas={
            dataset.band(year): {3: 0.3 * area_m2, 15: 0.5 * area_m2, 24: 0.2 * area_m2}
            for year in range(1985, 2026)
        }
    )
    town, rural = demo_features(MESH.bounds), demo_features(PROPERTY_BOUNDS)
    layers = {name: [*town.layers[name], *rural.layers[name]] for name in town.layers}
    features = FailingFeatures(layers=layers, down=down)
    record, themes = demo_property(DEMO_CODE, PROPERTY_BOUNDS)
    registry = FakeCarRepository([record, *demo_municipality(JUIZ_DE_FORA, MESH.bounds)])
    sources: list[tuple[CarSource, Path | None]] = []

    def car(source: CarSource, archive: Path | None) -> CarReportService:
        sources.append((source, archive))
        return CarReportService(
            aois,
            context,
            registry,
            FakeCarThemes({DEMO_CODE: themes}),
            FakeFeatureService(layers),
            registry=registry,
        )

    service = DossierService(
        aois,
        context,
        LocationMapService(aois, context),
        LandCoverService(aois, context, covers, dataset),
        ThemeService(aois, context, gateway),
        VectorThemeService(aois, context, features),
        car,
    )
    return World(service, boundaries, gateway, sources)


def options_in(folder: Path, **changes: Any) -> DossierOptions:
    base = DossierOptions(
        folder=folder,
        paper=PaperSize.A4,
        basemap=Basemap.NONE,
        author="Pedro Luiz",
        today=TODAY,
        workers=1,
    )
    return replace(base, **changes)


def outline(pdf: Path) -> list[tuple[str, int, list[str]]]:
    with pikepdf.open(pdf) as document, document.open_outline() as items:

        def page(item: Any) -> int:
            return int(document.pages.index(pikepdf.Page(item.destination[0])))

        return [
            (item.title, page(item), [child.title for child in item.children])
            for item in items.root
        ]


def marks_of(pdf: Path) -> list[str]:
    return [title for title, _, _ in outline(pdf)]


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_basemap(_ax: object, _crs: object, basemap: Basemap, **_options: object) -> str | None:
        return None if basemap is Basemap.NONE else "Tiles (C) Esri"

    monkeypatch.setattr(layout, "add_basemap", fake_basemap)


def test_the_juiz_de_fora_job_makes_one_pdf_with_every_theme(tmp_path: Path) -> None:
    job = load_job(EXAMPLES / "municipio_juiz_de_fora.toml")
    plans = plan_job(job, TODAY)
    demo = world()
    options = options_in(tmp_path, workers=4, title=job.title)
    outcome = run_job(demo.service, plans, options)
    assert outcome.complete
    (dossier,) = outcome.dossiers
    assert dossier.pdf == tmp_path / "mg-3136702-juiz-de-fora_dossie.pdf"
    assert dossier.manifest_path == dossier.pdf.with_suffix(".json")
    manifest = dossier.manifest
    assert manifest.pages == 38
    assert manifest.count(SectionStatus.DONE) == 17
    assert dossier.failed == 0
    assert [section.pages for section in manifest.sections[:3]] == [(2, 2), (3, 8), (9, 10)]
    assert manifest.sections[-1].title == "CAR do município"
    assert manifest.sections[1].page_names == ("1985", "1995", "2005", "2015", "2025", "resumo")
    with pikepdf.open(dossier.pdf) as document:
        assert len(document.pages) == 38
    marks = outline(dossier.pdf)
    assert marks[:3] == [
        ("Sumário", 0, []),
        ("Localização", 1, []),
        ("Uso e cobertura da terra", 2, ["1985", "1995", "2005", "2015", "2025", "Resumo"]),
    ]
    assert marks[3] == ("Declividade", 8, ["Mapa", "Resumo"])
    assert len(marks) == 18
    data = tmp_path / "mg-3136702-juiz-de-fora_dossie"
    assert (data / "declividade.json").is_file()
    assert (data / "solos.gpkg").is_file()
    assert (data / "car_municipio.csv").is_file()
    assert not list(data.glob("*.pdf"))
    assert len(dossier.files) == 39
    restored = DossierManifest.model_validate_json(dossier.manifest_path.read_text("utf-8"))
    assert restored == manifest
    assert "mg-3136702-juiz-de-fora_dossie/declividade.csv" in manifest.sections[2].files
    assert sorted({call.method for call in demo.gateway.calls}) == [
        "band_integrals",
        "layer_pixels",
        "monthly_scenes",
        "value_areas",
    ]
    states = [unit for unit in demo.boundaries.asked if isinstance(unit, State)]
    assert len(states) == len(UF)  # the state meshes are fetched once for every service


def test_a_theme_whose_source_fails_is_left_out_with_its_reason(tmp_path: Path) -> None:
    job = parse_job(
        '[[units]]\nmunicipality = "Juiz de Fora"\nuf = "MG"\n'
        "[themes]\nlocation = true\nsoils = true\nslope = true\n"
    )
    demo = world(down=frozenset({SOIL_ORDERS.name}))
    outcome = run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path, workers=2))
    assert not outcome.complete
    (dossier,) = outcome.dossiers
    assert dossier.failed == 1
    soils = next(section for section in dossier.manifest.sections if section.key == "soils")
    assert soils.status is SectionStatus.FAILED
    assert soils.pages is None
    assert soils.reason == "IBGE GeoServer: CREN:PD_ORDEM answered HTTP 503"
    assert [section.key for section in dossier.manifest.sections] == ["location", "slope", "soils"]
    assert dossier.manifest.pages == 4
    assert [mark[0] for mark in outline(dossier.pdf)] == ["Sumário", "Localização", "Declividade"]


def test_strict_stops_at_the_first_failure_and_writes_nothing(tmp_path: Path) -> None:
    job = parse_job('[[units]]\nmunicipality = "3136702"\n[themes]\nsoils = true\nslope = true\n')
    demo = world(down=frozenset({SOIL_ORDERS.name}))
    with pytest.raises(DataSourceError, match="answered HTTP 503"):
        run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path, strict=True))
    assert list(tmp_path.iterdir()) == []


def test_a_drawing_that_fails_is_left_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object, **_kwargs: object) -> object:
        raise ValueError("no clear scene in 2025-08")

    monkeypatch.setattr(ThemeService, "draw", broken)
    job = parse_job('[[units]]\nmunicipality = "3136702"\n[themes]\nevi = true\nsoils = true\n')
    demo = world()
    (dossier,) = run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path)).dossiers
    evi = dossier.manifest.sections[0]
    assert evi.status is SectionStatus.FAILED
    assert evi.reason == "no clear scene in 2025-08"
    with pytest.raises(ValueError, match="no clear scene"):
        run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path, strict=True))


def test_themes_that_do_not_suit_the_unit_are_listed_as_skipped(tmp_path: Path) -> None:
    job = parse_job('[[units]]\nstate = "MG"\n[themes]\nlocation = true\ncar = true\n')
    demo = world()
    (dossier,) = run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path)).dossiers
    assert dossier.pdf.name == "uf-mg_dossie.pdf"
    car = dossier.manifest.sections[-1]
    assert car.status is SectionStatus.SKIPPED
    assert car.title == "CAR do município"
    assert car.reason == "não se aplica: feito para municípios e imóveis do CAR"
    assert car.source == "SICAR - Serviço Florestal Brasileiro"
    assert dossier.failed == 0
    assert dossier.manifest.pages == 2


def test_a_car_property_is_framed_by_its_perimeter(tmp_path: Path) -> None:
    job = parse_job(
        f'[[units]]\ncar = "{DEMO_CODE}"\narchive = "imovel.zip"\n'
        '[themes]\nlocation = true\nsoils = true\ncar = { source = "parquet" }\n'
    )
    demo = world()
    options = options_in(tmp_path, lang=Language.EN, data=False, png=True)
    (dossier,) = run_job(demo.service, plan_job(job, TODAY), options).dossiers
    assert dossier.pdf.name == f"{DEMO_CODE.lower()}_dossier.pdf"
    assert demo.car_sources[0] == (CarSource.PARQUET, Path("imovel.zip"))
    titles = [section.title for section in dossier.manifest.sections]
    assert titles == ["Location", "Soils", "CAR of the property"]
    car = dossier.manifest.sections[-1]
    assert car.fact is not None
    assert car.fact.startswith("Legal Reserve: surplus of ")
    assert car.source == "WRI no Source Cooperative (cópia do SICAR)"
    data = tmp_path / f"{DEMO_CODE.lower()}_dossier"
    assert sorted(path.name for path in data.iterdir()) == [
        "car_property_map.png",
        "car_property_summary.png",
        "location.png",
        "soils_map.png",
        "soils_summary.png",
    ]
    assert marks_of(dossier.pdf)[0] == "Contents"


def test_without_data_or_pngs_there_is_no_data_folder(tmp_path: Path) -> None:
    job = parse_job('[[units]]\nmunicipality = "3136702"\n[themes]\nlocation = { kmz = true }\n')
    demo = world()
    (dossier,) = run_job(
        demo.service, plan_job(job, TODAY), options_in(tmp_path, data=False)
    ).dossiers
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "mg-3136702-juiz-de-fora_dossie.json",
        "mg-3136702-juiz-de-fora_dossie.pdf",
    ]
    assert dossier.files == ()
    (dossier,) = run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path)).dossiers
    assert [path.name for path in dossier.files] == ["localizacao.json", "localizacao.kmz"]


def test_a_unit_that_cannot_be_found_is_reported_and_the_others_go_on(tmp_path: Path) -> None:
    job = parse_job(
        '[[units]]\nmunicipality = "Atlântida"\n[[units]]\nmunicipality = "3136702"\n'
        "[themes]\nlocation = true\n"
    )
    demo = world()
    outcome = run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path))
    assert len(outcome.dossiers) == 1
    ((unit, reason),) = outcome.failures
    assert unit.municipality == "Atlântida"
    assert "Atlântida" in reason
    assert not outcome.complete
    with pytest.raises(AOINotFoundError):
        run_job(demo.service, plan_job(job, TODAY), options_in(tmp_path, strict=True))


def test_files_that_cannot_be_written_stop_the_job(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder", encoding="utf-8")
    job = parse_job('[[units]]\nmunicipality = "3136702"\n[themes]\nlocation = true\n')
    with pytest.raises(ExportError):
        run_job(world().service, plan_job(job, TODAY), options_in(blocked / "out"))


def test_every_unit_kind_resolves(tmp_path: Path) -> None:
    job = parse_job(
        '[[units]]\nregion = "SE"\n[[units]]\nlegal-amazon = true\n[themes]\nlocation = true\n'
    )
    outcome = run_job(world().service, plan_job(job, TODAY), options_in(tmp_path))
    assert [dossier.pdf.name for dossier in outcome.dossiers] == [
        "regiao-sudeste_dossie.pdf",
        "amazonia-legal_dossie.pdf",
    ]


def test_options_come_from_the_job_and_the_settings(tmp_path: Path) -> None:
    job = parse_job(
        'title = "Lote"\n[output]\nfolder = "saida"\nlang = "en"\npaper = "a4"\npng = true\n'
        'organization = "IEF"\n[run]\nworkers = 2\nstrict = true\ndate = 2026-01-15\n'
        '[[units]]\nstate = "MG"\n'
    )
    settings = load_settings(cache_dir=tmp_path, author="Pedro", organization="UFV")
    options = DossierOptions.of(job, settings)
    assert options.folder == Path("saida")
    assert options.lang is Language.EN
    assert options.paper is PaperSize.A4
    assert options.author == "Pedro"
    assert options.organization == "IEF"
    assert options.tile_cache == tmp_path / "tiles"
    assert options.today == date(2026, 1, 15)
    assert options.day == date(2026, 1, 15)
    assert (options.workers, options.strict, options.png, options.title) == (2, True, True, "Lote")
    assert DossierOptions().day == date.today()


def test_names_and_sources() -> None:
    assert dossier_pdf_path(Path("o"), "uf-mg", Language.PT_BR) == Path("o/uf-mg_dossie.pdf")
    assert section_title("car", Language.PT_BR) == "CAR do município"
    assert section_title("land-cover", Language.EN) == "Land use and land cover"
    assert section_source("location") == "IBGE"
    assert section_source("land-cover") == "MapBiomas Coleção 11"
    assert (
        section_source("hydrography")
        == "ANA, Base Hidrográfica Ottocodificada, trechos de drenagem"
    )
    assert section_source("car", car_source="parquet").startswith("WRI")
    assert dossier_module._short("a  b\n c") == "a b c"
    assert len(dossier_module._short("x" * 500)) == dossier_module.MAX_REASON_CHARS
    assert dossier_module._relative(Path("/elsewhere/f.csv"), Path("outputs")) == "/elsewhere/f.csv"
    assert [dossier_module._decimals(value) for value in (0.62, 29.4, 1540.0)] == [2, 1, 0]


def test_facts_of_every_kind_of_result() -> None:
    demo = world()
    aoi = AOI(unit=JUIZ_DE_FORA, geometry=MESH, provenance=PROVENANCE)
    themes = ThemeService(demo.service.aois, Boundaries(), demo.gateway)
    people = get_theme("tree-proximate-people")
    result = themes.analyse(aoi, people)
    assert theme_fact(result, people, Language.EN).endswith(" people")
    texture = get_theme("soil-texture")
    textured = themes.analyse(aoi, texture)
    assert theme_fact(textured, texture, Language.PT_BR).startswith("predomina ")
    empty = textured.model_copy(
        update={"classes": textured.classes.model_copy(update={"rows": ()})}
    )
    assert theme_fact(empty, texture, Language.EN) == "no data in the unit"
    slope = get_theme("slope")
    assert theme_fact(themes.analyse(aoi, slope), slope, Language.PT_BR).startswith("média de ")
    soils = demo.service._vectors.measure(aoi, SOILS)
    nothing = soils.result.model_copy(
        update={"classes": soils.result.classes.model_copy(update={"rows": ()})}
    )
    assert vector_fact(nothing, Language.EN) == "no data in the unit"
    car = demo.service._car(CarSource.WFS, None).measure_property(DEMO_CODE)
    result_car = car.outcome.result
    reserve = result_car.legal_reserve
    compliant = result_car.model_copy(
        update={"legal_reserve": reserve.model_copy(update={"status": ReserveStatus.COMPLIANT})}
    )
    assert car_property_fact(compliant, Language.PT_BR) == "Reserva Legal: atende ao mínimo"
    deficit = result_car.model_copy(
        update={
            "legal_reserve": reserve.model_copy(
                update={"status": ReserveStatus.DEFICIT, "balance_ha": -12.5}
            )
        }
    )
    assert car_property_fact(deficit, Language.EN) == "Legal Reserve: deficit of 12.50 ha"


def test_shared_boundaries_fetch_each_unit_once() -> None:
    boundaries = Boundaries()
    shared = SharedBoundaries(boundaries)
    first = shared.boundary(State(uf=UF.MG))
    assert shared.boundary(State(uf=UF.MG)) is first
    shared.boundary(State(uf=UF.SP))
    assert boundaries.asked == [State(uf=UF.MG), State(uf=UF.SP)]


def test_open_dossier_service_wires_every_source(tmp_path: Path) -> None:
    settings = load_settings(cache_dir=tmp_path, ee_project="demo-project")
    with open_dossier_service(settings) as service:
        assert isinstance(service, DossierService)
        archive = ROOT / "tests" / "fixtures" / "sicar" / "imovel_mg_3121605_feicoes.zip"
        for source, zipped in (
            (CarSource.WFS, None),
            (CarSource.PARQUET, None),
            (CarSource.WFS, archive),
        ):
            assert isinstance(service._car(source, zipped), CarReportService)


def test_the_contents_page_is_drawn_last_with_the_page_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = parse_job('[[units]]\nmunicipality = "3136702"\n[themes]\nlocation = true\nevi = true\n')
    drawn: list[Figure] = []
    original = render_contents

    def spy(*args: Any, **kwargs: Any) -> Any:
        figure, fitted = original(*args, **kwargs)
        drawn.append(figure)
        return figure, fitted

    monkeypatch.setattr(dossier_module, "render_contents", spy)
    run_job(world().service, plan_job(job, TODAY), options_in(tmp_path))
    texts = [text.get_text() for text in drawn[0].axes[0].texts]
    assert texts[6:8] == ["2", "Localização"]
    assert "3-4" in texts
    assert "1 de 1" not in texts
    summary = json.loads((tmp_path / "mg-3136702-juiz-de-fora_dossie.json").read_text("utf-8"))
    assert summary["pages"] == 4
    assert summary["generator"].startswith("geosuite ")
