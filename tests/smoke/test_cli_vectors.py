"""End-to-end tests of the vector theme reports: CLI -> workflow -> feature services -> files.

IBGE boundaries are replayed by respx (the Juiz de Fora fixture and synthetic
state boxes); the IBGE GeoServer and the ANA ArcGIS servers are replaced by
the demo world of :mod:`geosuite.testing.vector_demo`, so the commands run
offline.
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
import pyogrio
import pytest
import respx
from shapely.geometry import box, mapping

from geosuite import cli
from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import MALHAS_URL
from geosuite.core.geometry import Polygonal
from geosuite.domain.catalog import VECTOR_THEMES
from geosuite.domain.features import Feature, FeatureLayer
from geosuite.domain.territory import UF
from geosuite.ports import CachePolicy
from geosuite.testing.vector_demo import demo_features
from geosuite.workflows import vectors

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
COMMON: Final = ["--paper", "a4", "--basemap", "none"]
QUICK: Final = ["--no-png", "--no-json", "--no-csv", "--no-gpkg", *COMMON]
ANSI: Final = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
STEM: Final = "mg-3136702-juiz-de-fora"


def collection(code: str, geometry: Any) -> bytes:
    feature = {"type": "Feature", "geometry": mapping(geometry), "properties": {"codarea": code}}
    return json.dumps({"type": "FeatureCollection", "features": [feature]}).encode()


def state_mesh(request: httpx.Request, code: str) -> httpx.Response:
    del request
    index = list(UF).index(UF.from_ibge_code(code))
    west, south = -74 + (index % 7) * 5, -32 + (index // 7) * 8
    return httpx.Response(200, content=collection(code, box(west, south, west + 4, south + 6)))


class DemoClient:
    """Stands in for ``FeatureClient``: the demo world around each region asked for."""

    policies: ClassVar[list[CachePolicy]] = []

    def __init__(self, http: Any, cache: Any, *, policy: CachePolicy) -> None:
        del http, cache
        self.policies.append(policy)

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        return demo_features(region.bounds).features(layer, region, label=label)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in ("GEOSUITE_LOG_LEVEL", "GEOSUITE_CACHE_TTL_DAYS", "GEOSUITE_AUTHOR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEOSUITE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("GEOSUITE_HTTP_RETRIES", "0")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(vectors, "FeatureClient", DemoClient)
    DemoClient.policies = []
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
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


def test_soils_of_a_municipality_in_portuguese(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["relatorio", "solos", "municipio", "Juiz de Fora", "--uf", "MG", *COMMON]
    code, out, err = run(args, capsys)
    assert code == 0, err
    stem = f"{STEM}_solos"
    outputs = tmp_path / "outputs"
    assert sorted(path.name for path in outputs.iterdir()) == sorted(
        [
            f"{stem}.pdf",
            f"{stem}_mapa.png",
            f"{stem}_resumo.png",
            f"{stem}.json",
            f"{stem}.csv",
            f"{stem}.gpkg",
        ]
    )
    with (outputs / f"{stem}.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["class_name"] == "Latossolo"
    assert [name for name, _ in pyogrio.list_layers(outputs / f"{stem}.gpkg")] == ["classes"]
    assert "theme      soils: IBGE, Pedologia" in out
    assert "dominant   Latossolo" in out
    assert "covered" in out
    assert "classes" in out
    assert "[OK]" in err
    assert DemoClient.policies == [CachePolicy.DEFAULT]


def test_hydrography_of_a_state_with_a_chosen_network(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pdf = tmp_path / "mg_rios.pdf"
    args = [
        "report",
        "hydrography",
        "state",
        "MG",
        "--network",
        "5k",
        "--lang",
        "en",
        "--output",
        str(pdf),
        "--no-png",
        *COMMON,
    ]
    code, out, err = run(args, capsys)
    assert code == 0, err
    assert sorted(path.name for path in tmp_path.glob("mg_rios.*")) == [
        "mg_rios.csv",
        "mg_rios.gpkg",
        "mg_rios.json",
        "mg_rios.pdf",
    ]
    assert json.loads((tmp_path / "mg_rios.json").read_text(encoding="utf-8"))["network"] == "5k"
    assert "network    5k (asked with --network)" in out
    assert "springs    6" in out
    assert "river      Rio Paraibuna" in out


def test_hydrography_of_a_municipality_chooses_by_area(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["relatorio", "hidrografia", "municipio", "3136702", *QUICK, "--refresh"]
    code, out, err = run(args, capsys)
    assert code == 0, err
    assert "network    5k (chosen by area)" in out
    assert "highest Strahler order 4" in out
    assert DemoClient.policies == [CachePolicy.REFRESH]


@pytest.mark.parametrize("key", ["geomorphology", "vegetation", "biomes"])
def test_other_polygon_themes_of_a_state(key: str, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run(["report", key, "estado", "MG", *QUICK], capsys)
    assert code == 0, err
    assert f"theme      {key}: IBGE" in out
    assert "pdf" in out


class EmptyClient(DemoClient):
    """Feature services with nothing around the unit."""

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        del layer, region, label
        return ()


@pytest.mark.parametrize("key", ["soils", "hydrography"])
def test_a_unit_without_features(
    key: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(vectors, "FeatureClient", EmptyClient)
    code, out, err = run(["report", key, "state", "MG", *QUICK], capsys)
    assert code == 0, err
    assert "dominant" not in out
    assert "river " not in out
    assert "[AVISO]" in err


def test_the_output_must_be_a_pdf(capsys: pytest.CaptureFixture[str]) -> None:
    args = ["report", "soils", "state", "MG", "--output", "solos.png", *QUICK]
    code, _, err = run(args, capsys)
    assert code == 2
    assert "use a .pdf name" in plain(err)


@pytest.mark.parametrize("key", list(VECTOR_THEMES))
def test_help_of_every_vector_theme(key: str, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["report", key, "--help"], capsys)
    assert code == 0
    text = plain(out)
    assert "a map page and a summary page" in text
    assert "municipality" in text
    assert "regiao" not in text


def test_report_help_lists_the_vector_themes(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(["report", "--help"], capsys)
    assert code == 0
    text = plain(out)
    assert "Soil map, IBGE (alias: solos)." in text
    assert "Drainage network map, ANA (alias: hidrografia)." in text
    _, network_help, _ = run(["report", "hydrography", "state", "--help"], capsys)
    assert "--network" in plain(network_help)
    _, soils_help, _ = run(["report", "soils", "state", "--help"], capsys)
    assert "--network" not in plain(soils_help)
