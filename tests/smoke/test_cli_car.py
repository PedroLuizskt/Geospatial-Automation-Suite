"""End-to-end tests of the CAR reports: CLI -> workflow -> CAR sources -> files.

``open_car_service`` is replaced by a service over the demo CAR world (or the
real zip of MG-3121605), so the commands run offline; the wiring of the real
service is tested in ``tests/unit/workflows/test_car_reports.py``.
"""

from __future__ import annotations

import csv
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import pytest
from shapely.geometry import box

from geosuite import cli
from geosuite.adapters.ibge.malhas import MeshQuality
from geosuite.adapters.sicar.archive import SicarArchive
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource
from geosuite.domain.features import Feature
from geosuite.domain.territory import UF, Municipality, State
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.exceptions import AOINotFoundError
from geosuite.ports import BoundaryUnit, CachePolicy
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_municipality,
    demo_property,
)
from geosuite.workflows.car import CarReportService

FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "sicar" / "imovel_mg_3121605_feicoes.zip"
)
COMMON: Final = ["--paper", "a4", "--basemap", "none"]
ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
TOWN = (-45.2, -17.4, -45.0, -17.2)


class Boundaries:
    """IBGE boundaries of the demo: boxes for the states, Buritizeiro over the grid."""

    def boundary(self, unit: BoundaryUnit) -> AOI:
        if isinstance(unit, Municipality):
            return AOI(unit=unit, geometry=box(*TOWN))
        assert isinstance(unit, State)
        index = list(UF).index(unit.uf)
        west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
        return AOI(unit=unit, geometry=box(west, south, west + 4, south + 6))


class Towns:
    """Stands in for ``AOIService``: Buritizeiro only."""

    def municipality(self, query: str, uf: str | None = None) -> Municipality:
        if query.lower() not in {"buritizeiro", "3109402"} or uf not in {None, "MG"}:
            raise AOINotFoundError(f"No municipality {query!r}")
        return BURITIZEIRO

    @staticmethod
    def boundary(unit: Municipality) -> AOI:
        return Boundaries().boundary(unit)


CALLS: list[dict[str, Any]] = []


@contextmanager
def demo_service(settings: Any, **options: Any) -> Iterator[CarReportService]:
    del settings
    CALLS.append(options)
    biomes = FakeFeatureService(
        {BIOME_LIMITS.name: [Feature(box(-60, -25, -38, -5), {"bioma": "Cerrado"})]}
    )
    archive = options.get("archive")
    if archive is not None:
        zipped = SicarArchive(archive)
        yield CarReportService(Towns(), Boundaries(), zipped, zipped, biomes)  # type: ignore[arg-type]
        return
    record, themes = demo_property(DEMO_CODE, (-43.95, -18.2, -43.85, -18.1))
    source = options["source"]
    repository = FakeCarRepository(
        [record, *demo_municipality(BURITIZEIRO, TOWN, columns=4, rows=2)], source=source
    )
    yield CarReportService(
        Towns(),  # type: ignore[arg-type]
        Boundaries(),
        repository,
        FakeCarThemes({DEMO_CODE: themes}),
        biomes,
        registry=repository,
    )


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("GEOSUITE_LOG_LEVEL", "GEOSUITE_CACHE_TTL_DAYS", "GEOSUITE_AUTHOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEOSUITE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "open_car_service", demo_service)
    CALLS.clear()
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


def plain(text: str) -> str:
    """Terminal text without colors, box borders or line wraps (the CI forces colors)."""
    return " ".join(ANSI.sub("", text).replace("│", " ").split())


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


def test_a_property_from_its_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(["report", "car", "property", DEMO_CODE.lower(), *COMMON], capsys)
    assert code == 0, err
    stem = f"{DEMO_CODE.lower()}_car_imovel"
    assert sorted(path.name for path in (tmp_path / "outputs").iterdir()) == sorted(
        [
            f"{stem}.pdf",
            f"{stem}_mapa.png",
            f"{stem}_resumo.png",
            f"{stem}.json",
            f"{stem}.csv",
            f"{stem}.gpkg",
        ]
    )
    assert f"unit       {DEMO_CODE} (rural_property, Diamantina/MG)" in out
    assert "registry   status AT, type IRU, 12.50 fiscal modules; source wfs" in out
    assert "reserve    required" in out
    assert "(surplus)" in out
    assert "[OK]" in err
    assert CALLS == [
        {
            "policy": CachePolicy.DEFAULT,
            "quality": MeshQuality.MAXIMA,
            "source": CarSource.WFS,
            "archive": None,
        }
    ]


def test_a_property_from_the_portal_zip_in_english(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "imovel.pdf"
    args = [
        "relatorio",
        "car",
        "imovel",
        DEMO_CODE,
        "--zip",
        str(FIXTURE),
        "--lang",
        "en",
        "--output",
        str(pdf),
        "--no-png",
        "--no-gpkg",
        *COMMON,
    ]
    code, out, err = run(args, capsys)
    assert code == 0, err
    assert sorted(path.name for path in tmp_path.glob("imovel.*")) == [
        "imovel.csv",
        "imovel.json",
        "imovel.pdf",
    ]
    assert "area       35,535.1827 ha in EPSG:31983 (declared 35,535.1827 ha)" in out
    assert "source zip" in out
    with (tmp_path / "imovel.csv").open(encoding="utf-8") as stream:
        rows = {row["row"]: row for row in csv.DictReader(stream)}
    assert float(rows["legal_reserve"]["area_ha"]) == pytest.approx(7364.6544, abs=1e-3)
    assert CALLS[0]["archive"] == FIXTURE


def test_the_dossier_of_a_municipality_from_the_copy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["report", "car", "municipio", "Buritizeiro", "--uf", "MG", "--source", "parquet"]
    code, out, err = run([*args, "--no-png", "--refresh", *COMMON], capsys)
    assert code == 0, err
    stem = "mg-3109402-buritizeiro_car_municipio"
    assert sorted(path.name for path in (tmp_path / "outputs").iterdir()) == sorted(
        [f"{stem}.pdf", f"{stem}.json", f"{stem}.csv", f"{stem}.gpkg"]
    )
    assert "unit       Buritizeiro/MG (municipality, code 3109402)" in out
    assert "registry   8 propert(ies)" in out
    assert "status     AT 5, PE 1, SU 1, CA 1" in out
    assert "source     parquet: geosuite demo (parquet)" in out
    assert CALLS[0]["source"] is CarSource.PARQUET
    assert CALLS[0]["policy"] is CachePolicy.REFRESH


def test_an_invalid_code_is_refused_before_reading(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "car", "property", "MG-123"], capsys)
    assert code == 66
    assert "Invalid CAR code" in err
    assert CALLS == []


def test_the_report_is_a_pdf_and_flags_do_not_clash(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "car", "property", DEMO_CODE, "-o", "x.docx"], capsys)
    assert code == 2
    assert "use a .pdf name" in plain(err)
    code, _, err = run(
        ["report", "car", "municipality", "Buritizeiro", "--refresh", "--offline"], capsys
    )
    assert code == 2
    assert "cannot be combined" in plain(err)


def test_an_unknown_municipality_is_an_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "car", "municipality", "Atlantis", *COMMON], capsys)
    assert code == 66
    assert "No municipality 'Atlantis'" in err


def test_the_info_command_lists_the_parquet_extra(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["info"], capsys)
    assert code == 0
    assert "extra[parquet]  duckdb:" in out
