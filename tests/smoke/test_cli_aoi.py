"""End-to-end tests of ``geosuite aoi``: CLI -> workflow -> IBGE adapters -> cache -> file.

HTTP is replayed by respx from the recorded fixtures, and the cache lives in a
temporary directory, so these tests run offline and leave nothing behind.
"""

from __future__ import annotations

import json
import logging
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import geopandas as gpd
import httpx
import pytest
import respx
from shapely.geometry import box, mapping
from typer.testing import CliRunner

from geosuite import cli
from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import MALHAS_URL
from geosuite.core.legal_amazon import LEGAL_AMAZON_STATES
from geosuite.domain.aoi import AOI
from geosuite.domain.territory import UF, State
from geosuite.ports import CachePolicy

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()

runner = CliRunner()


def collection(code: str, geometry: Any) -> bytes:
    feature = {"type": "Feature", "geometry": mapping(geometry), "properties": {"codarea": code}}
    return json.dumps({"type": "FeatureCollection", "features": [feature]}).encode()


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("GEOSUITE_EE_PROJECT", "GEOSUITE_LOG_LEVEL", "GEOSUITE_CACHE_TTL_DAYS"):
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
        router.get(MUNICIPALITIES_URL, name="list").mock(
            return_value=httpx.Response(200, content=MUNICIPALITIES)
        )
        router.get(f"{MALHAS_URL}/municipios/3136702", name="jf").mock(
            return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH)
        )
        yield router


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


def test_municipality_to_geopackage_then_from_cache(
    ibge: respx.MockRouter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["aoi", "municipality", "Juiz de Fora", "--uf", "MG", "-o", "jf.gpkg"]
    code, out, err = run(args, capsys)
    assert code == 0
    assert "unit       Juiz de Fora/MG (municipality, code 3136702)" in out
    assert "area       " in out
    assert "crs        EPSG:4674; metric: EPSG:31983" in out
    assert "source     IBGE - API de Malhas v3, Malha municipal (qualidade maxima)" in out
    assert "output     jf.gpkg" in out
    assert "IBGE municipality list: downloaded" in err
    assert "[OK]    Juiz de Fora/MG: boundary ready" in err
    assert "[OK]    Wrote jf.gpkg" in err
    assert "[" not in out  # log lines stay on stderr
    frame = gpd.read_file(tmp_path / "jf.gpkg")
    assert frame.iloc[0]["label"] == "Juiz de Fora/MG"

    code, _, err = run(args, capsys)
    assert code == 0
    assert "IBGE municipality list: cache hit" in err
    assert "IBGE boundary of Juiz de Fora/MG: cache hit" in err
    assert ibge["list"].call_count == 1
    assert ibge["jf"].call_count == 1


@pytest.mark.usefixtures("ibge")
def test_portuguese_alias_and_geocode(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["aoi", "municipio", "3136702"], capsys)
    assert code == 0
    assert "Juiz de Fora/MG" in out


@pytest.mark.usefixtures("ibge")
def test_homonym_without_state_lists_every_candidate(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(["aoi", "municipality", "Bom Jesus"], capsys)
    assert code == 66
    assert out == ""
    assert "[ERRO]  'Bom Jesus' matches 5 territorial units" in err
    for uf in ("PB", "PI", "RN", "RS", "SC"):
        assert f"Bom Jesus/{uf}" in err
    assert "Pass the state (UF)" in err


def test_state_option_picks_the_homonym(
    ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    ibge.get(f"{MALHAS_URL}/municipios/4302303").mock(
        return_value=httpx.Response(200, content=collection("4302303", box(-51, -29, -50, -28)))
    )
    code, out, _ = run(["aoi", "municipality", "bom jesus", "--uf", "rio grande do sul"], capsys)
    assert code == 0
    assert "Bom Jesus/RS (municipality, code 4302303)" in out


def test_state_with_quality_option(
    ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    route = ibge.get(f"{MALHAS_URL}/estados/31").mock(
        return_value=httpx.Response(200, content=collection("31", box(-51, -22.9, -39.9, -14.3)))
    )
    code, out, _ = run(["aoi", "estado", "Minas Gerais", "--quality", "minima"], capsys)
    assert code == 0
    assert route.calls[0].request.url.params["qualidade"] == "minima"
    assert "Minas Gerais (MG) (state, code 31)" in out
    assert "metric: EPSG:10857" in out  # 11 degrees wide: Brazil Albers, not UTM


def test_region(ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    ibge.get(f"{MALHAS_URL}/regioes/3").mock(
        return_value=httpx.Response(200, content=collection("3", box(-53, -25, -39, -14)))
    )
    code, out, _ = run(["aoi", "region", "sudeste"], capsys)
    assert code == 0
    assert "Região Sudeste (region, code 3)" in out


def test_legal_amazon_to_geojson(
    ibge: respx.MockRouter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for index, acronym in enumerate(sorted(LEGAL_AMAZON_STATES)):
        uf = UF(acronym)
        geometry = (
            box(-46, -6, -42, -2) if uf is UF.MA else box(-70 + 2 * index, -10, -69 + 2 * index, -9)
        )
        ibge.get(f"{MALHAS_URL}/estados/{uf.ibge_code}").mock(
            return_value=httpx.Response(200, content=collection(uf.ibge_code, geometry))
        )
    code, out, _ = run(["aoi", "amazonia-legal", "-o", "amazonia.geojson"], capsys)
    assert code == 0
    assert "Amazônia Legal (custom, code amazonia-legal)" in out
    assert "LC 124/2007, art. 2" in out
    frame = gpd.read_file(tmp_path / "amazonia.geojson")
    assert frame.total_bounds[2] == pytest.approx(-44.0)


def test_refresh_downloads_again(
    ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["aoi", "municipality", "3136702"], capsys)[0] == 0
    code, _, err = run(["aoi", "municipality", "3136702", "--refresh"], capsys)
    assert code == 0
    assert "IBGE boundary of Juiz de Fora/MG: downloaded" in err
    assert ibge["jf"].call_count == 2


class StubService:
    """Stands in for AOIService: a boundary without provenance, no network."""

    @staticmethod
    def state(query: str) -> State:
        return State(uf=UF(query))

    @staticmethod
    def boundary(unit: State) -> AOI:
        return AOI(unit=unit, geometry=box(-44.1, -19.1, -44.0, -19.0))


@pytest.mark.parametrize(
    ("flags", "policy"),
    [
        ([], CachePolicy.DEFAULT),
        (["--refresh"], CachePolicy.REFRESH),
        (["--offline"], CachePolicy.OFFLINE),
    ],
)
def test_flags_choose_the_cache_policy_and_summary_skips_missing_source(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
    policy: CachePolicy,
) -> None:
    seen: list[CachePolicy] = []

    @contextmanager
    def fake_open(
        _settings: object, *, policy: CachePolicy, **_options: object
    ) -> Iterator[StubService]:
        seen.append(policy)
        yield StubService()

    monkeypatch.setattr("geosuite.cli.open_aoi_service", fake_open)
    code, out, _ = run(["aoi", "state", "MG", *flags], capsys)
    assert code == 0
    assert seen == [policy]
    assert "unit       Minas Gerais (MG) (state, code 31)" in out
    assert "source" not in out


def test_refresh_and_offline_are_exclusive(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["aoi", "state", "MG", "--refresh", "--offline"], capsys)
    assert code == 2
    assert "cannot be combined" in err


def test_unsupported_output_is_rejected_before_any_download(
    ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["aoi", "municipality", "3136702", "-o", "jf.gpx"], capsys)
    assert code == 2
    words = err.split()  # Rich wraps the usage error inside a box
    assert "unsupported" in words
    assert ".gpx;" in words
    assert ibge["list"].call_count == 0


@pytest.mark.usefixtures("ibge")
def test_municipality_to_kmz_for_google_earth(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(["aoi", "municipio", "3136702", "-o", "jf.kmz"], capsys)
    assert code == 0
    assert "output     jf.kmz" in out
    with zipfile.ZipFile(tmp_path / "jf.kmz") as archive:
        assert b"<name>Juiz de Fora/MG</name>" in archive.read("doc.kml")


def test_offline_with_an_empty_cache(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["aoi", "municipality", "Juiz de Fora", "--offline"], capsys)
    assert code == 69
    assert "[ERRO]  IBGE municipality list is not in the cache" in err


def test_ibge_outage_is_reported_with_exit_code_69(capsys: pytest.CaptureFixture[str]) -> None:
    with respx.mock:
        respx.get(MUNICIPALITIES_URL).mock(return_value=httpx.Response(503))
        code, _, err = run(["aoi", "municipality", "Juiz de Fora"], capsys)
    assert code == 69
    assert "HTTP 503" in err


def test_help_lists_english_commands_only() -> None:
    result = runner.invoke(cli.app, ["aoi", "--help"])
    assert result.exit_code == 0
    for command in ("municipality", "state", "region", "legal-amazon"):
        assert command in result.stdout
    assert "municipio" in result.stdout  # named in the municipality help line
    assert "amazonia-legal" in result.stdout
