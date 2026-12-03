"""End-to-end tests of ``geosuite report location``: CLI -> workflow -> IBGE -> sheet -> files.

HTTP is replayed by respx (the Juiz de Fora fixture and synthetic state boxes),
basemap tiles are never requested, and every file lands in a temporary folder.
"""

from __future__ import annotations

import json
import logging
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from shapely.geometry import box, mapping

from geosuite import cli
from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import MALHAS_URL
from geosuite.domain.territory import UF

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
COMMON = ["--paper", "a4", "--basemap", "none"]


def collection(code: str, geometry: Any) -> bytes:
    feature = {"type": "Feature", "geometry": mapping(geometry), "properties": {"codarea": code}}
    return json.dumps({"type": "FeatureCollection", "features": [feature]}).encode()


def state_geometry(uf: UF) -> Any:
    if uf is UF.MA:
        return box(-46, -6, -42, -2)  # crosses 44 W, as the real state does
    index = list(UF).index(uf)
    west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
    return box(west, south, west + 4, south + 6)


def state_mesh(request: httpx.Request, code: str) -> httpx.Response:
    del request
    return httpx.Response(200, content=collection(code, state_geometry(UF.from_ibge_code(code))))


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in (
        "GEOSUITE_EE_PROJECT",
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
        router.get(MUNICIPALITIES_URL, name="list").mock(
            return_value=httpx.Response(200, content=MUNICIPALITIES)
        )
        router.get(f"{MALHAS_URL}/municipios/3136702", name="jf").mock(
            return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH)
        )
        router.get(
            url__regex=rf"^{re.escape(MALHAS_URL)}/estados/(?P<code>\d+)", name="states"
        ).mock(side_effect=state_mesh)
        router.get(f"{MALHAS_URL}/regioes/3", name="sudeste").mock(
            return_value=httpx.Response(200, content=collection("3", box(-53, -25, -39, -14)))
        )
        yield router


def run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(args)
    captured = capsys.readouterr()
    code = excinfo.value.code
    return (code if isinstance(code, int) else 1), captured.out, captured.err


def test_municipality_writes_pdf_png_json_and_kmz(
    ibge: respx.MockRouter, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["relatorio", "localizacao", "municipio", "Juiz de Fora", "--uf", "MG", "--kmz"]
    code, out, err = run([*args, *COMMON], capsys)
    assert code == 0, err
    stem = tmp_path / "outputs" / "mg-3136702-juiz-de-fora_localizacao"
    for suffix in (".pdf", ".png", ".json", ".kmz"):
        assert stem.with_suffix(suffix).is_file(), suffix
    assert "unit       Juiz de Fora/MG (municipality, code 3136702)" in out
    assert "map        1:" in out
    assert "on A4, EPSG:31983" in out
    assert "basemap    none" in out
    assert f"pdf        {Path('outputs') / 'mg-3136702-juiz-de-fora_localizacao.pdf'}" in out
    assert "[OK]    Juiz de Fora/MG: location map written (4 file(s))" in err
    assert "[" not in out
    summary = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"))
    assert summary["legal_amazon_share"] == 0.0
    with zipfile.ZipFile(stem.with_suffix(".kmz")) as archive:
        assert b"Juiz de Fora/MG" in archive.read("doc.kml")
    assert ibge["states"].call_count == len(UF)


def test_state_in_english_with_custom_output_and_stamp_fields(
    ibge: respx.MockRouter,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_AUTHOR", "Pedro Luiz")
    monkeypatch.setenv("GEOSUITE_ORGANIZATION", "geosuite portfolio")
    args = ["report", "location", "state", "MG", "-o", "maps/mg.pdf", "--no-png", "--no-json"]
    code, out, err = run([*args, *COMMON, "--lang", "en"], capsys)
    assert code == 0, err
    assert sorted(path.name for path in (tmp_path / "maps").iterdir()) == ["mg.pdf"]
    assert b"Pedro Luiz" in (tmp_path / "maps" / "mg.pdf").read_bytes()
    assert "unit       Minas Gerais (MG) (state, code 31)" in out
    assert ibge["states"].call_count == len(UF) + 1  # 27 at minima, MG again at maxima


@pytest.mark.usefixtures("ibge")
def test_region_default_name_in_english(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["report", "location", "region", "SE", "--no-png", "--no-json", "--lang", "en"]
    code, _, err = run([*args, *COMMON], capsys)
    assert code == 0, err
    assert (tmp_path / "outputs" / "regiao-sudeste_location.pdf").is_file()


@pytest.mark.usefixtures("ibge")
def test_legal_amazon(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(
        ["report", "location", "legal-amazon", "--no-png", "--json", *COMMON], capsys
    )
    assert code == 0, err
    assert "Amazônia Legal (custom, code amazonia-legal)" in out
    summary = json.loads(
        (tmp_path / "outputs" / "amazonia-legal_localizacao.json").read_text(encoding="utf-8")
    )
    assert summary["legal_amazon_share"] == 1.0


@pytest.mark.usefixtures("ibge")
def test_basemap_attribution_is_reported(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "geosuite.rendering.layout.add_basemap", lambda *_args, **_options: "Tiles (C) Esri"
    )
    args = ["report", "location", "municipality", "3136702", "--paper", "a4", "--no-png"]
    code, out, err = run(args, capsys)
    assert code == 0, err
    assert "basemap    Tiles (C) Esri" in out


def test_output_must_be_a_pdf(ibge: respx.MockRouter, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "location", "state", "MG", "-o", "mg.png"], capsys)
    assert code == 2
    assert ".pdf" in err.split()
    assert ibge["states"].call_count == 0


def test_refresh_and_offline_are_exclusive(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "location", "state", "MG", "--refresh", "--offline"], capsys)
    assert code == 2
    assert "cannot be combined" in err


def test_offline_with_an_empty_cache(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(["report", "location", "state", "MG", "--offline", *COMMON], capsys)
    assert code == 69
    assert "[ERRO]  IBGE boundary of Minas Gerais (MG) is not in the cache" in err
