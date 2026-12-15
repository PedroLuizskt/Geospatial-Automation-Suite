"""End-to-end tests of the raster theme reports: CLI -> workflow -> IBGE and EE -> files.

IBGE is replayed by respx (the Juiz de Fora fixture and synthetic state boxes)
and Earth Engine is replaced by the demo world of :mod:`geosuite.testing.demo`,
so the commands run offline and without credentials.
"""

from __future__ import annotations

import csv
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar, Final

import httpx
import pytest
import respx
from shapely.geometry import box, mapping

from geosuite import cli
from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import MALHAS_URL
from geosuite.domain.catalog import THEMES
from geosuite.domain.territory import UF
from geosuite.testing import FakeEarthEngineGateway
from geosuite.testing.demo import demo_gateway
from geosuite.workflows import themes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
COMMON = ["--paper", "a4", "--basemap", "none"]
UNIT_AREA_M2 = 1.44e9


def collection(code: str, geometry: Any) -> bytes:
    feature = {"type": "Feature", "geometry": mapping(geometry), "properties": {"codarea": code}}
    return json.dumps({"type": "FeatureCollection", "features": [feature]}).encode()


def state_mesh(request: httpx.Request, code: str) -> httpx.Response:
    del request
    index = list(UF).index(UF.from_ibge_code(code))
    west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
    return httpx.Response(200, content=collection(code, box(west, south, west + 4, south + 6)))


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
    monkeypatch.setenv("GEOSUITE_HTTP_RETRIES", "0")
    monkeypatch.chdir(tmp_path)
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


@pytest.fixture
def ibge() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        router.get(MUNICIPALITIES_URL).mock(
            return_value=httpx.Response(200, content=MUNICIPALITIES)
        )
        router.get(f"{MALHAS_URL}/municipios/3136702").mock(
            return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH)
        )
        router.get(url__regex=rf"^{re.escape(MALHAS_URL)}/estados/(?P<code>\d+)").mock(
            side_effect=state_mesh
        )
        router.get(f"{MALHAS_URL}/regioes/3").mock(
            return_value=httpx.Response(200, content=collection("3", box(-53, -25, -39, -14)))
        )
        yield router


class FakeClient:
    """Stands in for ``EarthEngineClient``: ``on`` hands out the fake gateway."""

    gateway: ClassVar[FakeEarthEngineGateway] = FakeEarthEngineGateway()
    sessions: ClassVar[list[Any]] = []

    @classmethod
    def on(cls, session: Any, cache: Any, **options: Any) -> FakeEarthEngineGateway:
        del cache, options
        cls.sessions.append(session)
        return cls.gateway


@pytest.fixture
def earth_engine(monkeypatch: pytest.MonkeyPatch) -> FakeEarthEngineGateway:
    FakeClient.gateway = demo_gateway(UNIT_AREA_M2)
    FakeClient.sessions = []
    monkeypatch.setattr(themes, "EarthEngineClient", FakeClient)
    return FakeClient.gateway


ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
QUICK: Final = ["--no-png", "--no-json", "--no-csv", *COMMON]


def plain(text: str) -> str:
    """Terminal text without colors, box borders or line wraps (the CI forces colors)."""
    return " ".join(ANSI.sub("", text).replace("│", " ").split())


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


@pytest.mark.usefixtures("ibge", "earth_engine")
def test_slope_of_a_municipality_in_portuguese(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["relatorio", "declividade", "municipio", "Juiz de Fora", "--uf", "MG", *COMMON]
    code, out, err = run(args, capsys)
    assert code == 0, err
    stem = "mg-3136702-juiz-de-fora_declividade"
    outputs = tmp_path / "outputs"
    assert sorted(path.name for path in outputs.iterdir()) == sorted(
        [f"{stem}.pdf", f"{stem}_mapa.png", f"{stem}_resumo.png", f"{stem}.json", f"{stem}.csv"]
    )
    assert "unit       Juiz de Fora/MG (municipality, code 3136702)" in out
    assert "theme      slope: NASA, NASADEM Merged DEM Global 1 arc second, NASADEM_HGT v001" in out
    assert "period" not in out
    assert "slope      mean " in out
    assert "dominant   Undulating (8-20%)" in out
    assert "[OK]    Juiz de Fora/MG: slope report written (2 page(s), 5 file(s))" in err
    with (outputs / f"{stem}.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[1][1] == "Plano (0-3%)"


@pytest.mark.usefixtures("ibge")
def test_ndvi_of_a_state_for_a_month_in_english(
    earth_engine: FakeEarthEngineGateway,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "demo-project")
    args = ["report", "ndvi", "state", "MG", "--period", "2025-08", "--lang", "en"]
    code, out, err = run([*args, *QUICK, "-o", "reports/mg.pdf"], capsys)
    assert code == 0, err
    assert sorted(path.name for path in (tmp_path / "reports").iterdir()) == ["mg.pdf"]
    assert "period     08/2025" in out
    assert earth_engine.calls[0].method == "monthly_scenes"
    assert FakeClient.sessions[0].project == "demo-project"


@pytest.mark.usefixtures("ibge", "earth_engine")
def test_totals_periods_and_default_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run(["report", "tree-proximate-people", "region", "SE", *QUICK], capsys)
    assert code == 0, err
    assert "total      Within 1 km of farmland with trees: " in out
    code, out, err = run(
        ["relatorio", "precipitacao", "amazonia-legal", *QUICK, "-p", "1991-2020"], capsys
    )
    assert code == 0, err
    assert "period     1991-2020" in out
    code, _, err = run(["report", "evi", "region", "3", "--lang", "en", *QUICK], capsys)
    assert code == 0, err
    assert sorted(path.name for path in (tmp_path / "outputs").iterdir()) == [
        "amazonia-legal_precipitacao.pdf",
        "regiao-sudeste_evi.pdf",
        "regiao-sudeste_pessoas_arvores.pdf",
    ]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["slope", "state", "MG", "--period", "2020"], "The slope report has no period"),
        (["soil-carbon", "state", "MG", "-p", "2030"], "not available: 2030"),
        (["precipitation", "state", "MG", "-p", "1970-1990"], "covers 1981-"),
        (["ndvi", "state", "MG", "-p", "08/2025"], "use a month (2025-08) or a year (2025)"),
        (["forest-type", "state", "MG", "-o", "f.png"], "the report is written as PDF"),
        (["evi", "state", "MG", "--refresh", "--offline"], "cannot be combined"),
    ],
)
def test_bad_options_stop_before_any_request(
    args: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["report", *args], capsys)
    assert code == 2
    assert message in plain(err)


@pytest.mark.usefixtures("ibge")
def test_a_year_without_clear_scenes_asks_for_a_month(
    earth_engine: FakeEarthEngineGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    earth_engine.scenes = {1: (5, 0)}
    code, _, err = run(["report", "ndvi", "state", "MG", "-p", "2025", *QUICK], capsys)
    assert code == 2
    assert "No Sentinel-2 scene under 20% clouds" in plain(err)


@pytest.mark.usefixtures("ibge")
def test_earth_engine_needs_a_project(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "soil-texture", "state", "MG", *QUICK], capsys)
    assert code == 78  # ConfigurationError, whether earthengine-api is installed or not
    assert "GEOSUITE_EE_PROJECT" in err or "earthengine-api" in err


def test_every_theme_has_a_command(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["report", "--help"], capsys)
    assert code == 0
    for key in THEMES:
        assert key in out


@pytest.mark.usefixtures("ibge")
def test_categorical_and_empty_reports(
    earth_engine: FakeEarthEngineGateway, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = run(["report", "forest-type", "state", "MG", *QUICK], capsys)
    assert code == 0, err
    assert "dominant   Old secondary forest" in out
    assert " mean " not in out
    earth_engine.surfaces = {}
    code, out, err = run(["report", "soil-texture", "state", "MG", *QUICK], capsys)
    assert code == 0, err
    assert "covered    0.0 of " in out
    assert "dominant" not in out
    assert "No soil-texture data inside the unit" in err
