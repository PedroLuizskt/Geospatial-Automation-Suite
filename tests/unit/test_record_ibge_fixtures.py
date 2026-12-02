"""Unit tests for ``scripts/record_ibge_fixtures.py`` (no network: httpx.MockTransport)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from shapely.geometry import box, mapping

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "record_ibge_fixtures.py"


@pytest.fixture(scope="module")
def recorder() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("record_ibge_fixtures", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def _api(
    recorder: ModuleType, *, drop: int | None = None, bad_quality: str | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    records: list[dict[str, Any]] = [
        {"id": code, "nome": f"Municipio {code}", "microrregiao": None}
        for code in recorder.FIXTURE_GEOCODES
        if code != drop
    ]
    records.append({"id": 3550308, "nome": "São Paulo"})
    mesh = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": mapping(box(-43.6, -21.9, -43.2, -21.6)),
                "properties": {"codarea": "3136702"},
            }
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/localidades/municipios"):
            return httpx.Response(200, json=records)
        if request.url.params.get("qualidade") == bad_quality:
            return httpx.Response(400, text="qualidade invalida")
        return httpx.Response(200, json=mesh)

    return handler


def test_records_subset_mesh_and_manifest(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    transport = httpx.MockTransport(_api(recorder))
    assert recorder.main(["--out", str(tmp_path)], transport=transport) == 0
    municipalities = json.loads((tmp_path / "municipios.json").read_text(encoding="utf-8"))
    assert [item["id"] for item in municipalities] == sorted(recorder.FIXTURE_GEOCODES)
    assert municipalities[0]["microrregiao"] is None  # verbatim, nested fields kept
    mesh = (tmp_path / "malha_municipio_3136702_minima.geojson").read_bytes()
    assert json.loads(mesh)["type"] == "FeatureCollection"
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    for name, entry in manifest["files"].items():
        assert entry["sha256"] == hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
    assert set(manifest["mesh_quality_check"]) == {"minima", "intermediaria", "maxima"}
    out = capsys.readouterr().out
    assert "[OK]    municipios.json: 21 of 22 municipalities" in out
    assert "vs official 143,574.9" in out


def test_check_only_writes_nothing(recorder: ModuleType, tmp_path: Path) -> None:
    transport = httpx.MockTransport(_api(recorder))
    assert recorder.main(["--out", str(tmp_path), "--check-only"], transport=transport) == 0
    assert list(tmp_path.iterdir()) == []


def test_missing_municipality_fails(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    transport = httpx.MockTransport(_api(recorder, drop=5101837))
    assert recorder.main(["--out", str(tmp_path)], transport=transport) == 1
    assert "[ERRO]  municipios.json: Municipalities missing from the IBGE list: [5101837]" in (
        capsys.readouterr().out
    )


def test_rejected_quality_fails_and_writes_nothing(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    transport = httpx.MockTransport(_api(recorder, bad_quality="intermediaria"))
    assert recorder.main(["--out", str(tmp_path)], transport=transport) == 1
    assert "[ERRO]  qualidade=intermediaria" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == []


def test_committed_fixtures_match_their_manifest() -> None:
    fixtures = SCRIPT.parents[1] / "tests" / "fixtures" / "ibge"
    manifest = json.loads((fixtures / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["files"]) == {"municipios.json", "malha_municipio_3136702_minima.geojson"}
    for name, entry in manifest["files"].items():
        data = (fixtures / name).read_bytes()
        assert entry["sha256"] == hashlib.sha256(data).hexdigest(), f"{name} edited by hand?"
        assert entry["bytes"] == len(data)
