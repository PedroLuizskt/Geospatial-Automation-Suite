"""End-to-end tests of ``geosuite dossier``, ``geosuite cache`` and ``geosuite doctor``.

``open_dossier_service`` is replaced by a service over the demo world, so the
dossier runs offline; its real wiring is tested in
``tests/unit/workflows/test_dossier.py``. The cache commands run on a real
cache in a temporary folder, and ``run_doctor`` is replaced to test the
output and the exit codes of ``doctor`` without the network.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final

import pytest
import typer
from shapely.geometry import box

from geosuite import cli
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.cache_inventory import TILES_FOLDER
from geosuite.adapters.ibge.malhas import MeshQuality, parse_mesh
from geosuite.config import Settings
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource
from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.territory import UF, Municipality, State
from geosuite.ports import BoundaryUnit, CacheKey, CachePolicy
from geosuite.rendering import layout
from geosuite.testing import FakeEarthEngineGateway
from geosuite.testing.car_demo import FakeCarRepository, FakeCarThemes, demo_municipality
from geosuite.testing.demo import demo_gateway
from geosuite.testing.vector_demo import demo_features
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.car import CarReportService
from geosuite.workflows.doctor import Check, Status
from geosuite.workflows.dossier import DossierService, SharedBoundaries
from geosuite.workflows.land_cover import LandCoverService
from geosuite.workflows.location_map import LocationMapService
from geosuite.workflows.themes import ThemeService
from geosuite.workflows.vectors import VectorThemeService

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MESH = parse_mesh((FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes(), "3136702")
JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
JOB: Final = """
title = "Teste"
[output]
paper = "a4"
basemap = "none"
[run]
workers = 2
date = 2026-12-30
[[units]]
municipality = "Juiz de Fora"
uf = "MG"
[themes]
location = true
slope = true
soils = true
"""


def plain(text: str) -> str:
    """Terminal text without colors, box borders or line wraps (the CI forces colors)."""
    return " ".join(ANSI.sub("", text).replace("│", " ").split())


class Boundaries:
    def boundary(self, unit: BoundaryUnit) -> AOI:
        if isinstance(unit, State):
            index = list(UF).index(unit.uf)
            west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
            return AOI(unit=unit, geometry=box(west, south, west + 4, south + 6))
        return AOI(unit=unit, geometry=MESH)


class Directory:
    def gazetteer(self) -> Gazetteer:
        return Gazetteer([JUIZ_DE_FORA])


OPENED: list[dict[str, Any]] = []


@contextmanager
def demo_service(settings: Settings, **options: Any) -> Iterator[DossierService]:
    OPENED.append({"settings": settings, **options})
    boundaries = Boundaries()
    aois = AOIService(Directory(), boundaries)
    context = SharedBoundaries(boundaries)
    area = AOI(unit=JUIZ_DE_FORA, geometry=MESH).area_ha() * 10_000
    features = demo_features(MESH.bounds)
    registry = FakeCarRepository(demo_municipality(JUIZ_DE_FORA, MESH.bounds))

    def car(source: CarSource, archive: Path | None) -> CarReportService:
        del source, archive
        return CarReportService(
            aois, context, registry, FakeCarThemes(), features, registry=registry
        )

    yield DossierService(
        aois,
        context,
        LocationMapService(aois, context),
        LandCoverService(aois, context, FakeEarthEngineGateway(), land_cover_dataset()),
        ThemeService(aois, context, demo_gateway(area)),
        VectorThemeService(aois, context, features),
        car,
    )


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in (
        "GEOSUITE_EE_PROJECT",
        "GEOSUITE_EE_SERVICE_ACCOUNT_KEY",
        "GEOSUITE_LOG_LEVEL",
        "GEOSUITE_CACHE_TTL_DAYS",
        "GEOSUITE_AUTHOR",
        "GEOSUITE_ORGANIZATION",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEOSUITE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "open_dossier_service", demo_service)
    monkeypatch.setattr(layout, "add_basemap", lambda *_args, **_options: None)
    OPENED.clear()
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


def write_job(tmp_path: Path, text: str = JOB) -> Path:
    path = tmp_path / "job.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_job_writes_one_dossier(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    job = write_job(tmp_path)
    code, out, err = run(["dossier", str(job), "--workers", "3", "--refresh"], capsys)
    assert code == 0, err
    stem = Path("outputs") / "mg-3136702-juiz-de-fora_dossie"
    assert f"dossier    {stem}.pdf (6 pages, 3 of 3 themes)" in out
    assert f"manifest   {stem}.json" in out
    assert f"data       {stem} (" in out
    assert (tmp_path / f"{stem}.pdf").is_file()
    assert "dossier written with 3 of 3 theme(s), 6 page(s)" in err
    assert OPENED[0]["policy"] is CachePolicy.REFRESH
    assert OPENED[0]["quality"] is MeshQuality.MAXIMA


def test_check_prints_the_plan_and_downloads_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = write_job(tmp_path, JOB.replace("soils = true", "soils = true\ncar = true"))
    code, out, err = run(["dossie", str(job), "--check", "-o", "reports"], capsys)
    assert code == 0, err
    assert out.splitlines() == [
        "unit       municipality Juiz de Fora (MG)",
        "themes     location, slope, soils, car",
        "output     reports",
    ]
    assert OPENED == []


def test_a_job_with_a_unit_missing_ends_with_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = JOB.replace('municipality = "Juiz de Fora"', 'municipality = "Atlântida"')
    code, out, err = run(["dossier", str(write_job(tmp_path, text)), "--no-strict"], capsys)
    assert code == 1
    assert "failed     municipality Atlântida (MG): " in out
    assert "finished with themes or units missing" in err


def test_a_theme_left_out_is_listed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> object:
        raise ValueError("no slope today")

    monkeypatch.setattr(ThemeService, "draw", broken)
    job = write_job(tmp_path, JOB.replace('basemap = "none"', 'basemap = "none"\ndata = false'))
    code, out, _ = run(["dossier", str(job)], capsys)
    assert code == 1
    assert "missing    slope: no slope today" in out
    assert "(4 pages, 2 of 3 themes)" in out
    assert "data  " not in out


def test_mistakes_in_the_job_stop_before_any_download(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    job = write_job(tmp_path, JOB.replace("slope = true", 'slope = { period = "2020" }'))
    code, _, err = run(["dossier", str(job)], capsys)
    assert code == 78
    assert f"{job}: themes.slope: The slope report has no period" in plain(err)
    job = write_job(tmp_path, JOB + "\n[oops]\n")
    code, _, err = run(["dossier", str(job)], capsys)
    assert code == 78
    assert "oops: Extra inputs are not permitted" in plain(err)
    code, _, err = run(["dossier", str(tmp_path / "missing.toml")], capsys)
    assert code == 2
    code, _, err = run(["dossier", str(job), "--refresh", "--offline"], capsys)
    assert code == 2
    assert "cannot be combined" in plain(err)
    assert OPENED == []


def clock_at(moment: datetime) -> Callable[[], datetime]:
    def clock() -> datetime:
        return moment

    return clock


def fill_cache(root: Path) -> None:
    old = datetime.now(UTC) - timedelta(days=200)
    for moment, namespace in ((old, "ibge/malhas"), (datetime.now(UTC), "earthengine/pixels")):
        cache = DiskCache(root, ttl=None, clock=clock_at(moment))
        cache.put(CacheKey(namespace, {"code": "1"}, suffix=".json"), b"x" * 2048)
    tiles = root / TILES_FOLDER
    tiles.mkdir(parents=True)
    (tiles / "tile.pkl").write_bytes(b"t" * 100)


def test_cache_info(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fill_cache(tmp_path / "cache")
    code, out, err = run(["cache", "info"], capsys)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == f"cache dir  {tmp_path / 'cache'}"
    assert lines[1].startswith("cache ttl  30 days")
    assert lines[2].startswith("earthengine/pixels")
    assert lines[3].startswith("ibge/malhas")
    assert lines[4].split()[:3] == ["tiles", "(basemaps)", "1"]
    assert lines[5].split()[:2] == ["total", "2"]


def test_cache_info_lists_unreadable_entries_without_dates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "cache" / "broken"
    folder.mkdir(parents=True)
    (folder / "abc.meta.json").write_text("{not json", encoding="utf-8")
    code, out, _ = run(["cache", "info"], capsys)
    assert code == 0
    assert out.splitlines()[2].split() == ["(unreadable)", "1", "9", "B"]


def test_cache_info_of_an_empty_cache(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["cache", "info"], capsys)
    assert code == 0
    assert out.splitlines()[-1].split() == ["total", "0", "0", "B"]


def test_cache_clear_by_age_source_tiles_and_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "cache"
    fill_cache(root)
    code, out, err = run(["cache", "clear", "--older-than", "90", "--yes"], capsys)
    assert code == 0, err
    assert out.startswith("removed    1 entr(ies), 0 tile file(s), ")
    assert "the entries of every source, downloaded more than 90 days ago" in err
    code, out, _ = run(["cache", "clear", "--tiles", "-y"], capsys)
    assert out.startswith("removed    0 entr(ies), 1 tile file(s), 100 B")
    fill_cache(root)
    code, out, _ = run(["cache", "clear", "-n", "earthengine", "--tiles", "-y"], capsys)
    assert out.startswith("removed    1 entr(ies), 1 tile file(s)")
    code, out, _ = run(["cache", "clear", "--all", "-y"], capsys)
    assert out.startswith("removed    1 entr(ies), 0 tile file(s)")
    assert list(root.iterdir()) == []


def test_cache_clear_asks_first_and_needs_a_choice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fill_cache(tmp_path / "cache")
    code, _, err = run(["cache", "clear"], capsys)
    assert code == 2
    assert "choose what to remove" in plain(err)
    code, _, err = run(["cache", "clear", "--all", "-n", "ibge"], capsys)
    assert code == 2
    assert "--all removes everything" in plain(err)
    asked: list[str] = []

    def refuse(text: str, **options: Any) -> bool:
        asked.append(text)
        assert options == {"abort": True}
        raise typer.Abort

    monkeypatch.setattr(typer, "confirm", refuse)
    code, out, err = run(["cache", "clear", "--all"], capsys)
    assert code == 1
    assert asked == [f"Remove every entry and every tile from {tmp_path / 'cache'}?"]
    assert "Aborted" in plain(out + err)
    assert len(list((tmp_path / "cache").rglob("*.meta.json"))) == 2


@pytest.mark.parametrize("offline", [True, False])
def test_doctor_prints_every_check_and_fails_on_errors(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, offline: bool
) -> None:
    calls: list[dict[str, Any]] = []

    def fake(settings: Settings, **options: Any) -> list[Check]:
        del settings
        calls.append(options)
        checks = [
            Check("python", Status.OK, "3.12.2"),
            Check("fonts", Status.WARNING, "DejaVu", "x"),
        ]
        if options.get("http") is not None:
            checks.append(Check("ibge malhas", Status.ERROR, "HTTP 503", "try later"))
        return checks

    monkeypatch.setattr(cli, "run_doctor", fake)
    args = ["doctor", "--ee", *(["--offline"] if offline else [])]
    code, out, _ = run(args, capsys)
    assert calls[0]["connect_ee"] is True
    lines = out.splitlines()
    assert lines[0] == "[OK]    python            3.12.2"
    if offline:
        assert code == 0
        assert lines[-1] == "summary    1 ok, 1 warning(s), 0 error(s)"
        assert "http" not in calls[0]
    else:
        assert code == 1
        assert "[ERRO]  ibge malhas       HTTP 503" in lines
        assert lines[-1] == "summary    1 ok, 1 warning(s), 1 error(s)"


def test_size_text() -> None:
    assert [cli.size_text(size) for size in (512, 2048, 5 * 1024**3, 3 * 1024**5)] == [
        "512 B",
        "2.0 KiB",
        "5.0 GiB",
        "3072.0 TiB",
    ]
