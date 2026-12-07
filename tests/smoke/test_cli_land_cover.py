"""End-to-end tests of ``geosuite report land-cover``: CLI -> workflow -> IBGE and EE -> files.

IBGE is replayed by respx (the Juiz de Fora fixture and synthetic state boxes)
and Earth Engine is replaced by :class:`~geosuite.testing.FakeEarthEngineGateway`,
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
from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.territory import UF
from geosuite.testing import FakeEarthEngineGateway
from geosuite.workflows import land_cover

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
COMMON = ["--paper", "a4", "--basemap", "none"]
DATASET = land_cover_dataset()
HECTARE = 10_000.0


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
    areas = {
        DATASET.band(year): {3: 40_000 * HECTARE, 15: 90_000 * HECTARE, 24: 14_000 * HECTARE}
        for year in DATASET.years
    }
    areas[DATASET.band(1985)] = {3: 50_000 * HECTARE, 15: 85_000 * HECTARE, 24: 9_000 * HECTARE}
    pair = (DATASET.band(1985), DATASET.band(2025))
    FakeClient.gateway = FakeEarthEngineGateway(
        areas, {pair: {(3, 3): 40_000 * HECTARE, (3, 15): 10_000 * HECTARE}}
    )
    FakeClient.sessions = []
    monkeypatch.setattr(land_cover, "EarthEngineClient", FakeClient)
    return FakeClient.gateway


ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def plain(text: str) -> str:
    """Terminal text without colors, box borders or line wraps.

    The CI sets ``FORCE_COLOR=1``, and Rich then colors numbers and quoted text
    inside the error box, splitting phrases with ANSI codes.
    """
    return " ".join(ANSI.sub("", text).replace("│", " ").split())


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


@pytest.mark.usefixtures("ibge", "earth_engine")
def test_municipality_report_in_portuguese(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["relatorio", "uso-solo", "municipio", "Juiz de Fora", "--uf", "MG", "-y", "1985,2025"]
    code, out, err = run([*args, *COMMON], capsys)
    assert code == 0, err
    stem = "mg-3136702-juiz-de-fora_uso_solo"
    outputs = tmp_path / "outputs"
    assert sorted(path.name for path in outputs.iterdir()) == sorted(
        [
            f"{stem}.pdf",
            f"{stem}_1985.png",
            f"{stem}_2025.png",
            f"{stem}_resumo.png",
            f"{stem}.json",
            f"{stem}.csv",
        ]
    )
    assert "unit       Juiz de Fora/MG (municipality, code 3136702)" in out
    assert "dataset    MapBiomas Coleção 11 (mapbiomas-brazil-lulc-c11)" in out
    assert "years      1985, 2025" in out
    assert "mapped     144,000.0 of " in out
    assert "native     27.8% of the mapped area in 2025" in out
    assert "changed    10,000.0 ha changed class, 1985 > 2025" in out
    assert f"csv        {Path('outputs') / (stem + '.csv')}" in out
    assert "[OK]    Juiz de Fora/MG: land cover report written (3 page(s), 6 file(s))" in err
    assert "[" not in out
    with (outputs / f"{stem}.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0][-2:] == ["area_ha_1985", "area_ha_2025"]
    assert rows[1][1] == "Pastagem"
    session = FakeClient.sessions[0]
    assert session.project is None
    assert session.credentials_kind == "user"


@pytest.mark.usefixtures("ibge")
def test_state_summary_only_in_english(
    earth_engine: FakeEarthEngineGateway,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "demo-project")
    args = ["report", "land-cover", "state", "MG", "--years", "last", "--no-maps", "--lang", "en"]
    args += ["--no-png", "--no-json", "--no-csv", "-o", "reports/mg.pdf"]
    code, out, err = run([*args, *COMMON], capsys)
    assert code == 0, err
    assert sorted(path.name for path in (tmp_path / "reports").iterdir()) == ["mg.pdf"]
    assert "years      2025" in out
    assert "changed" not in out
    assert not any(call.method == "class_pixels" for call in earth_engine.calls)
    assert FakeClient.sessions[0].project == "demo-project"


@pytest.mark.usefixtures("ibge", "earth_engine")
def test_region_and_legal_amazon_default_names(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    quick = ["--years", "2025", "--no-maps", "--no-png", "--no-json", "--no-csv", *COMMON]
    code, _, err = run(["report", "land-cover", "region", "SE", "--lang", "en", *quick], capsys)
    assert code == 0, err
    code, _, err = run(["relatorio", "uso-solo", "amazonia-legal", *quick], capsys)
    assert code == 0, err
    assert sorted(path.name for path in (tmp_path / "outputs").iterdir()) == [
        "amazonia-legal_uso_solo.pdf",
        "regiao-sudeste_land_cover.pdf",
    ]


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--years", "1980"], "not available: 1980"),
        (["--years", "abc"], "Invalid year 'abc'"),
        (["-o", "jf.png"], "the report is written as PDF"),
        (["--refresh", "--offline"], "cannot be combined"),
    ],
)
def test_bad_options_stop_before_any_request(
    extra: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(["report", "land-cover", "state", "MG", *extra], capsys)
    assert code == 2
    assert message in plain(err)


@pytest.mark.usefixtures("ibge")
def test_earth_engine_needs_a_project(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "land-cover", "state", "MG", "--years", "2025", *COMMON], capsys)
    assert code == 78  # ConfigurationError, whether earthengine-api is installed or not
    assert "[ERRO]" in err
    assert "GEOSUITE_EE_PROJECT" in err or "earthengine-api" in err
    assert "Earth Engine failed" not in err


def test_info_shows_the_earth_engine_credentials(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    code, out, _ = run(["info"], capsys)
    assert code == 0
    assert "ee auth    user credentials (earthengine authenticate)" in out
    key = tmp_path / "key.json"
    monkeypatch.setenv("GEOSUITE_EE_SERVICE_ACCOUNT_KEY", str(key))
    code, out, _ = run(["info"], capsys)
    assert f"ee auth    service account ({key})" in out
