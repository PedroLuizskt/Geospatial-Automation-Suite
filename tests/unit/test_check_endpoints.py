"""Unit tests for ``scripts/check_endpoints.py`` (no network: httpx.MockTransport)."""

from __future__ import annotations

import importlib.util
import json
import ssl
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


OWS_EXCEPTION = b"""<?xml version="1.0" encoding="UTF-8"?>
<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/1.1" version="2.0.0">
  <ows:Exception exceptionCode="InvalidParameterValue" locator="typeName">
    <ows:ExceptionText>Feature type sicar:sicar_imoveis_xx unknown</ows:ExceptionText>
  </ows:Exception>
</ows:ExceptionReport>"""

SICAR_SCHEMA = b"""<?xml version="1.0" encoding="UTF-8"?>
<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:gml="http://www.opengis.net/gml">
  <xsd:complexType name="sicar_imoveis_mgType">
    <xsd:complexContent>
      <xsd:extension base="gml:AbstractFeatureType">
        <xsd:sequence>
          <xsd:element name="cod_imovel" type="xsd:string"/>
          <xsd:element name="area" type="xsd:decimal"/>
          <xsd:element name="cod_municipio_ibge" type="xsd:int"/>
          <xsd:element name="geo_area_imovel" type="gml:MultiSurfacePropertyType"/>
        </xsd:sequence>
      </xsd:extension>
    </xsd:complexContent>
  </xsd:complexType>
  <xsd:element name="sicar_imoveis_mg" type="sicar:sicar_imoveis_mgType"/>
</xsd:schema>"""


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


def test_wfs_inspector_reports_ogc_exceptions(ce: ModuleType) -> None:
    with pytest.raises(ce.ContentCheckError, match="sicar_imoveis_xx unknown"):
        ce.wfs_feature_types("x")(httpx.Response(200, content=OWS_EXCEPTION))


def test_wfs_schema_lists_attributes_and_geometry(ce: ModuleType) -> None:
    detail = ce.inspect_wfs_schema(httpx.Response(200, content=SICAR_SCHEMA))
    assert detail == (
        "4 attribute(s): cod_imovel, area, cod_municipio_ibge, geo_area_imovel; "
        "geometry: geo_area_imovel"
    )


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (OWS_EXCEPTION, "sicar_imoveis_xx unknown"),
        (WFS_CAPABILITIES, "expected an XML Schema"),
        (
            b'<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema"><xsd:sequence/></xsd:schema>',
            "declares no attributes",
        ),
    ],
)
def test_wfs_schema_rejects_other_documents(ce: ModuleType, content: bytes, message: str) -> None:
    with pytest.raises(ce.ContentCheckError, match=message):
        ce.inspect_wfs_schema(httpx.Response(200, content=content))


def test_ogc_exception_reads_wfs_1_0_reports_and_ignores_other_bodies(ce: ModuleType) -> None:
    report = (
        b"<ServiceExceptionReport>"
        b"<ServiceException> Layer  missing </ServiceException>"
        b"</ServiceExceptionReport>"
    )
    assert ce._ogc_exception(report) == "Layer missing"
    assert ce._ogc_exception(b"<ExceptionReport/>") == "ExceptionReport"
    assert ce._ogc_exception(WFS_CAPABILITIES) is None
    assert ce._ogc_exception(b"not xml at all") is None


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


def test_check_probe_http_error_shows_the_ogc_exception(ce: ModuleType) -> None:
    with _client(lambda _request: httpx.Response(400, content=OWS_EXCEPTION)) as c:
        result = ce.check_probe(_probe(ce, ce.inspect_wfs_schema), c)
    assert result.detail == "HTTP 400: Feature type sicar:sicar_imoveis_xx unknown"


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


# --- HTTP client and probe catalog -----------------------------------------
def test_sicar_tls_context_relaxes_ciphers_but_keeps_verification(ce: ModuleType) -> None:
    context = ce.sicar_tls_context()
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
    assert context.minimum_version is ssl.TLSVersion.TLSv1_2
    assert context.maximum_version is ssl.TLSVersion.TLSv1_2
    key_exchanges = {cipher.get("kea") for cipher in context.get_ciphers()}
    assert "kx-rsa" in key_exchanges


def test_client_routes_only_sicar_hosts_through_the_legacy_tls_transport(ce: ModuleType) -> None:
    with ce.build_client(5.0) as client:
        sicar = client._transport_for_url(httpx.URL("https://geoserver.car.gov.br/geoserver"))
        consulta = client._transport_for_url(httpx.URL("https://consulta.car.gov.br/"))
        ibge = client._transport_for_url(httpx.URL("https://servicodados.ibge.gov.br/api"))
    assert sicar is consulta
    assert sicar is not ibge


def test_client_with_injected_transport_never_reaches_the_network(ce: ModuleType) -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200))
    with ce.build_client(5.0, transport) as client:
        assert client._transport_for_url(httpx.URL("https://geoserver.car.gov.br/x")) is transport


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({}, None),
        ({"HTTPS_PROXY": "http://proxy.local:3128"}, "http://proxy.local:3128"),
        ({"ALL_PROXY": "http://all.local:8080"}, "http://all.local:8080"),
        ({"HTTPS_PROXY": "http://proxy.local:3128", "NO_PROXY": ".car.gov.br"}, None),
        ({"HTTPS_PROXY": "http://proxy.local:3128", "NO_PROXY": "localhost, *"}, None),
        ({"HTTPS_PROXY": "http://p:1", "NO_PROXY": "ibge.gov.br,,geoserver.car.gov.br"}, None),
        ({"HTTPS_PROXY": "http://p:1", "NO_PROXY": "ibge.gov.br"}, "http://p:1"),
    ],
)
def test_sicar_transport_follows_the_environment_proxy(
    ce: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    environment: dict[str, str],
    expected: str | None,
) -> None:
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert ce.sicar_proxy() == expected
    with ce.build_client(5.0):
        pass


def test_probe_catalog_keys_are_unique_and_skip_the_retired_sicar_host(ce: ModuleType) -> None:
    keys = [probe.key for probe in ce.HTTP_PROBES]
    assert len(keys) == len(set(keys))
    assert all("consultapublica.car.gov.br" not in probe.url for probe in ce.HTTP_PROBES)
    sicar = [probe for probe in ce.HTTP_PROBES if ".car.gov.br" in probe.url]
    assert {probe.phase for probe in sicar} == {8}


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


def test_default_project_comes_from_the_environment(
    ce: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "from-env")
    assert ce.default_ee_project() == "from-env"


def test_default_project_comes_from_dotenv(
    ce: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEOSUITE_EE_PROJECT", raising=False)
    assert ce.default_ee_project() is None
    (tmp_path / ".env").write_text("GEOSUITE_EE_PROJECT=from-dotenv\n", encoding="utf-8")
    assert ce.default_ee_project() == "from-dotenv"


def test_default_project_survives_unrelated_invalid_settings(
    ce: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEOSUITE_LOG_LEVEL", "verbose")
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", " from-env ")
    assert ce.default_ee_project() == "from-env"


def test_main_uses_the_configured_project_for_ee_probes(
    ce: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "from-env")
    projects: list[str] = []
    monkeypatch.setitem(sys.modules, "ee", _fake_ee(projects=projects))
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, text="x"))
    assert ce.main(["--ee"], transport=transport, probes=[]) == 0
    assert projects == ["from-env"]
    assert ce.main(["--ee", "--ee-project", "explicit"], transport=transport, probes=[]) == 0
    assert projects == ["from-env", "explicit"]
