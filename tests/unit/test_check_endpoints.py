"""Unit tests for ``scripts/check_endpoints.py`` (no network: httpx.MockTransport)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_endpoints.py"


@pytest.fixture(scope="module")
def ce() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("check_endpoints", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def _json(payload: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def _municipality(name: str, uf: str, *, legacy_chain: bool = True) -> dict[str, Any]:
    uf_block = {"sigla": uf}
    if legacy_chain:
        return {"id": 1, "nome": name, "microrregiao": {"mesorregiao": {"UF": uf_block}}}
    return {
        "id": 2,
        "nome": name,
        "microrregiao": None,
        "regiao-imediata": {"regiao-intermediaria": {"UF": uf_block}},
    }


WFS_CAPABILITIES = b"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities xmlns:wfs="http://www.opengis.net/wfs/2.0" version="2.0.0">
  <wfs:FeatureTypeList>
    <wfs:FeatureType><wfs:Name>CREN:PD_ORDEM</wfs:Name></wfs:FeatureType>
    <wfs:FeatureType><wfs:Name>CREN:vegetacao_area_brasil</wfs:Name></wfs:FeatureType>
    <wfs:FeatureType><wfs:Name>CREN:hidrografia</wfs:Name></wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>"""


# --- inspectors -------------------------------------------------------------
def test_geojson_counts_features_and_geometry_types(ce: ModuleType) -> None:
    payload = {
        "type": "FeatureCollection",
        "features": [{"geometry": {"type": "Polygon"}}, {"geometry": {"type": "MultiPolygon"}}],
    }
    assert ce.inspect_geojson(_json(payload)) == "2 feature(s), geometry MultiPolygon, Polygon"


@pytest.mark.parametrize(
    "payload",
    [{"type": "Feature"}, {"type": "FeatureCollection", "features": []}, ["not", "a", "dict"]],
)
def test_geojson_rejects_unexpected_payloads(ce: ModuleType, payload: Any) -> None:
    with pytest.raises(ce.ContentCheckError):
        ce.inspect_geojson(_json(payload))


@pytest.mark.parametrize("legacy_chain", [True, False])
def test_municipality_record_reads_uf_from_both_hierarchies(
    ce: ModuleType, legacy_chain: bool
) -> None:
    record = _municipality("Juiz de Fora", "MG", legacy_chain=legacy_chain)
    assert ce.inspect_ibge_municipality(_json(record)).startswith("Juiz de Fora/MG")


def test_municipality_record_rejects_other_payloads(ce: ModuleType) -> None:
    with pytest.raises(ce.ContentCheckError):
        ce.inspect_ibge_municipality(_json([]))


def test_municipality_list_reports_homonyms_across_states(ce: ModuleType) -> None:
    records = [
        _municipality("Bom Jesus", "RS"),
        _municipality("Bom Jesus", "PI"),
        _municipality("Bom Jesus", "SC", legacy_chain=False),
        _municipality("Água Boa", "MG"),
        _municipality("Agua Boa", "MT"),
        _municipality("Juiz de Fora", "MG"),
    ]
    detail = ce.inspect_ibge_municipality_list(_json(records))
    assert detail == ("6 municipalities, 2 names repeat across states (e.g. Bom Jesus: PI, RS, SC)")


def test_municipality_list_without_homonyms(ce: ModuleType) -> None:
    detail = ce.inspect_ibge_municipality_list(_json([_municipality("Lavras", "MG")]))
    assert detail == "1 municipalities, 0 names repeat across states"


def test_municipality_list_rejects_empty_list(ce: ModuleType) -> None:
    with pytest.raises(ce.ContentCheckError):
        ce.inspect_ibge_municipality_list(_json([]))


def test_wfs_inspector_filters_layers_by_keyword(ce: ModuleType) -> None:
    inspect = ce.wfs_feature_types("veget", "pd_")
    detail = inspect(httpx.Response(200, content=WFS_CAPABILITIES))
    assert detail == ("3 layers; matching veget/pd_: CREN:PD_ORDEM, CREN:vegetacao_area_brasil")


def test_wfs_inspector_reports_no_match(ce: ModuleType) -> None:
    detail = ce.wfs_feature_types("imovel")(httpx.Response(200, content=WFS_CAPABILITIES))
    assert detail.endswith("matching imovel: none")


def test_wfs_inspector_requires_feature_types(ce: ModuleType) -> None:
    empty = b"<WFS_Capabilities><FeatureTypeList/></WFS_Capabilities>"
    with pytest.raises(ce.ContentCheckError):
        ce.wfs_feature_types("x")(httpx.Response(200, content=empty))


def test_arcgis_layers_and_single_layer(ce: ModuleType) -> None:
    layers = {"layers": [{"id": 0, "name": "Trecho de drenagem"}]}
    assert ce.inspect_arcgis_layers(_json(layers)) == "1 layer(s): 0:Trecho de drenagem"
    layer = {"name": "vegetacao", "geometryType": "esriGeometryPolygon", "maxRecordCount": 2000}
    assert ce.inspect_arcgis_layer(_json(layer)) == (
        "vegetacao (esriGeometryPolygon, maxRecordCount=2000)"
    )


@pytest.mark.parametrize(
    ("inspector", "payload"),
    [
        ("inspect_arcgis_layers", {"error": {"code": 499, "message": "Token Required"}}),
        ("inspect_arcgis_layers", {"layers": []}),
        ("inspect_arcgis_layer", {"geometryType": "esriGeometryPoint"}),
        ("inspect_arcgis_layer", ["not", "an", "object"]),
    ],
)
def test_arcgis_inspectors_reject_errors(ce: ModuleType, inspector: str, payload: Any) -> None:
    with pytest.raises(ce.ContentCheckError):
        getattr(ce, inspector)(_json(payload))


def test_arcgis_services_filters_folder(ce: ModuleType) -> None:
    folder = {
        "services": [
            {"name": "SPR/BHO2017_50K_TRECHODRENAGEM", "type": "MapServer"},
            {"name": "SPR/OUTORGAS", "type": "MapServer"},
        ]
    }
    detail = ce.arcgis_services("BHO")(_json(folder))
    assert detail == "1 service(s) with 'BHO': SPR/BHO2017_50K_TRECHODRENAGEM (MapServer)"
    with pytest.raises(ce.ContentCheckError):
        ce.arcgis_services("XYZ")(_json(folder))


def test_release_dates_picks_oldest_and_latest(ce: ModuleType) -> None:
    html = (
        "<td>SP</td><td>02/03/2026</td><td>MG</td><td>03/04/2026</td><td>PA</td><td>06/04/2026</td>"
    )
    detail = ce.inspect_release_dates(httpx.Response(200, text=html))
    assert detail == "3 distinct release date(s), oldest 02/03/2026, latest 06/04/2026"
    with pytest.raises(ce.ContentCheckError):
        ce.inspect_release_dates(httpx.Response(200, text="<html></html>"))


def test_reachable_describes_response(ce: ModuleType) -> None:
    response = httpx.Response(200, content=b"abc", headers={"content-type": "text/html"})
    assert ce.inspect_reachable(response) == "reachable, 3 bytes, text/html"


def test_summarize_truncates_long_lists(ce: ModuleType) -> None:
    names = [f"layer{i}" for i in range(ce.MAX_LISTED + 2)]
    assert ce._summarize(names).endswith("(+2)")


# --- probe runner -----------------------------------------------------------
def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _probe(ce: ModuleType, inspect: Callable[[httpx.Response], str]) -> Any:
    return ce.Probe(key="k", phase=3, service="svc", url="https://example.test/x", inspect=inspect)


def test_check_probe_ok(ce: ModuleType) -> None:
    with _client(lambda _request: _json({"type": "FeatureCollection", "features": [{}]})) as c:
        result = ce.check_probe(_probe(ce, ce.inspect_geojson), c)
    assert (result.status, result.http_status) == ("OK", 200)


def test_check_probe_http_error_is_erro(ce: ModuleType) -> None:
    with _client(lambda _request: httpx.Response(503)) as c:
        result = ce.check_probe(_probe(ce, ce.inspect_reachable), c)
    assert (result.status, result.detail) == ("ERRO", "HTTP 503")


def test_check_probe_unexpected_content_is_aviso(ce: ModuleType) -> None:
    with _client(lambda _request: httpx.Response(200, text="<html>maintenance</html>")) as c:
        result = ce.check_probe(_probe(ce, ce.inspect_geojson), c)
    assert result.status == "AVISO"
    assert result.detail.startswith("JSONDecodeError")


def test_check_probe_network_failure_is_erro(ce: ModuleType) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with _client(refuse) as c:
        result = ce.check_probe(_probe(ce, ce.inspect_reachable), c)
    assert result.status == "ERRO"
    assert result.http_status is None
    assert "ConnectError" in result.detail


def test_run_http_probes_keeps_catalog_order(ce: ModuleType) -> None:
    probes = [
        ce.Probe(
            key=f"p{i}",
            phase=3,
            service="s",
            url=f"https://example.test/{i}",
            inspect=ce.inspect_reachable,
        )
        for i in range(5)
    ]
    with _client(lambda _request: httpx.Response(200, text="ok")) as c:
        results = ce.run_http_probes(probes, c, max_workers=3)
    assert [r.key for r in results] == ["p0", "p1", "p2", "p3", "p4"]


def test_main_prints_report_writes_json_and_sets_exit_code(
    ce: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    probes = [
        ce.Probe(
            key="good",
            phase=3,
            service="s",
            url="https://example.test/good",
            inspect=ce.inspect_reachable,
        ),
        ce.Probe(
            key="bad",
            phase=7,
            service="s",
            url="https://example.test/bad",
            inspect=ce.inspect_reachable,
        ),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if request.url.path == "/good" else 404, text="x")

    report_path = tmp_path / "report.json"
    exit_code = ce.main(
        ["--json", str(report_path)], transport=httpx.MockTransport(handler), probes=probes
    )

    assert exit_code == 1
    output = capsys.readouterr().out
    assert "[OK]    F3  good" in output
    assert "[ERRO]  F7  bad" in output
    assert "Summary: 1 OK, 0 AVISO, 1 ERRO" in output
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["summary"] == {"OK": 1, "AVISO": 0, "ERRO": 1}
    assert [r["key"] for r in report["results"]] == ["good", "bad"]


def test_main_returns_zero_when_nothing_fails(ce: ModuleType) -> None:
    probes = [
        ce.Probe(
            key="good",
            phase=3,
            service="s",
            url="https://example.test/",
            inspect=ce.inspect_reachable,
        )
    ]
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text="x"))
    assert ce.main([], transport=transport, probes=probes) == 0


# --- Earth Engine (fake module, no credentials) -----------------------------
class _FakeEEError(Exception):
    pass


def _fake_ee(
    *, init_error: Exception | None = None, projects: list[str] | None = None
) -> ModuleType:
    module = ModuleType("ee")

    def initialize(project: str) -> None:
        if projects is not None:
            projects.append(project)
        if init_error is not None:
            raise init_error

    def get_asset(asset_id: str) -> dict[str, Any]:
        if asset_id == "missing/asset":
            raise _FakeEEError("Asset 'missing/asset' not found.")
        return {
            "type": "IMAGE_COLLECTION",
            "startTime": "1985-01-01T00:00:00Z",
            "endTime": "2024-12-31T00:00:00Z",
        }

    def list_assets(params: dict[str, str]) -> dict[str, Any]:
        return {
            "assets": [{"id": f"{params['parent']}/v1"}, {"id": f"{params['parent']}/collection11"}]
        }

    module.Initialize = initialize  # type: ignore[attr-defined]
    module.EEException = _FakeEEError  # type: ignore[attr-defined]
    module.data = SimpleNamespace(getAsset=get_asset, listAssets=list_assets)  # type: ignore[attr-defined]
    return module


def test_ee_probes_report_missing_client(ce: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ee", None)
    [result] = ce.run_ee_probes("my-project", ce.EE_TARGETS)
    assert result.status == "AVISO"
    assert "earthengine-api not installed" in result.detail


def test_ee_probes_require_a_project(ce: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ee", _fake_ee())
    [result] = ce.run_ee_probes(None, ce.EE_TARGETS)
    assert result.status == "ERRO"
    assert "GEOSUITE_EE_PROJECT" in result.detail


def test_ee_probes_never_start_interactive_login(
    ce: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "ee", _fake_ee(init_error=RuntimeError("credentials expired")))
    [result] = ce.run_ee_probes("my-project", ce.EE_TARGETS)
    assert result.status == "ERRO"
    assert "earthengine authenticate" in result.detail


def test_ee_probes_read_assets_and_folders(ce: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    projects: list[str] = []
    monkeypatch.setitem(sys.modules, "ee", _fake_ee(projects=projects))
    targets = [
        ce.EeTarget("folder", 5, "projects/x/lulc", True),
        ce.EeTarget("asset", 5, "projects/x/lulc/v1"),
        ce.EeTarget("gone", 6, "missing/asset"),
    ]
    session, folder, asset, gone = ce.run_ee_probes("my-project", targets)
    assert projects == ["my-project"]
    assert session.status == "OK"
    assert folder.detail == "2 child asset(s): projects/x/lulc/v1, projects/x/lulc/collection11"
    assert asset.detail == "IMAGE_COLLECTION, 1985-01-01 to 2024-12-31"
    assert (gone.status, gone.detail) == ("ERRO", "Asset 'missing/asset' not found.")
