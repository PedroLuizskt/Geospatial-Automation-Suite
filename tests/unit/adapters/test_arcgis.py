"""The ArcGIS REST client and the feature client, replayed from pages derived from a probe.

``tests/fixtures/features/arcgis_bho_*.geojson`` are four stretches of the
BHO 2017 50k network around Juiz de Fora, as the ANA server sent them in
December 2026 (``exceededTransferLimit`` at the top and in ``properties``),
with their lines simplified.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from shapely.geometry import box

from geosuite.adapters import arcgis
from geosuite.adapters.arcgis import ArcGisClient
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.domain.features import FeatureLayer, ServiceKind
from geosuite.exceptions import DataSourceError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "features"
WFS_PAGE_1 = (FIXTURES / "wfs_pd_ordem_page1.json").read_bytes()
WFS_PAGE_2 = (FIXTURES / "wfs_pd_ordem_page2.json").read_bytes()
BHO_PAGE_1 = (FIXTURES / "arcgis_bho_page1.geojson").read_bytes()
BHO_PAGE_2 = (FIXTURES / "arcgis_bho_page2.geojson").read_bytes()
JUIZ_DE_FORA_BOX = box(-43.68761, -21.94402, -43.15319, -21.55107)
IBGE_CREN_WFS = "https://geoservicos.ibge.gov.br/geoserver/CREN/ows"
ANA_SPR = "https://portal1.snirh.gov.br/arcgis/rest/services/SPR"
BHO_FIELDS = ("COTRECHO", "NUTRJUS", "NORIOCOMP", "NUSTRAHLER", "NUCOMPTREC", "DEDOMINIAL")
BHO_5K = FeatureLayer(
    ServiceKind.ARCGIS,
    f"{ANA_SPR}/BHO2017_5K_TRECHODRENAGEM/MapServer/0",
    "BHO2017_5K_TRECHODRENAGEM",
    BHO_FIELDS,
    page_size=1000,
    order_by="OBJECTID",
)
BHO_50K = FeatureLayer(
    ServiceKind.ARCGIS,
    f"{ANA_SPR}/BHO2017_50K_TRECHODRENAGEM/MapServer/0",
    "BHO2017_50K_TRECHODRENAGEM",
    BHO_FIELDS,
    page_size=1000,
    order_by="OBJECTID",
    max_offset_deg=0.001,
)
SOIL_PAGES = FeatureLayer(
    ServiceKind.WFS, IBGE_CREN_WFS, "CREN:PD_ORDEM", ("legenda",), page_size=2
)
ARCGIS_ERROR = json.dumps(
    {"error": {"code": 400, "message": "Invalid or missing input parameters.", "details": []}}
).encode()


@pytest.fixture
def http() -> HttpClient:
    return HttpClient(retry=RetryPolicy(retries=0), sleep=lambda _seconds: None)


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache", ttl=None)


def query(request: httpx.Request) -> dict[str, str]:
    return dict(request.url.params)


# --- ArcGIS REST ------------------------------------------------------------------------------


@respx.mock
def test_arcgis_pages_until_the_limit_is_not_exceeded(http: HttpClient, cache: DiskCache) -> None:
    layer = FeatureLayer(
        ServiceKind.ARCGIS,
        BHO_50K.url,
        BHO_50K.name,
        BHO_FIELDS,
        page_size=2,
        order_by="OBJECTID",
        max_offset_deg=0.001,
    )
    route = respx.get(f"{BHO_50K.url}/query").mock(
        side_effect=[
            httpx.Response(200, content=BHO_PAGE_1),
            httpx.Response(200, content=BHO_PAGE_2),
        ]
    )
    features = ArcGisClient(http, cache).features(layer, JUIZ_DE_FORA_BOX, label="Juiz de Fora/MG")
    assert sorted(feature.integer("COTRECHO") or 0 for feature in features) == [
        6740,
        10560,
        54801,
        111816,
    ]
    named = {feature.text("NORIOCOMP") for feature in features}
    assert named == {"Rio do Peixe", None}
    first, second = (query(call.request) for call in route.calls)
    assert first["geometry"] == "-43.6877,-21.9441,-43.1531,-21.5510"
    assert first["geometryType"] == "esriGeometryEnvelope"
    assert (first["inSR"], first["outSR"], first["f"]) == ("4674", "4674", "geojson")
    assert first["outFields"] == ",".join(BHO_FIELDS)
    assert first["orderByFields"] == "OBJECTID"
    assert first["maxAllowableOffset"] == "0.001"
    assert (first["resultOffset"], second["resultOffset"]) == ("0", "2")
    assert "maxAllowableOffset" not in ArcGisClient(http, cache).params(BHO_5K, "0,0,1,1", 0)


@respx.mock
def test_arcgis_errors_are_raised(http: HttpClient, cache: DiskCache) -> None:
    respx.get(f"{BHO_5K.url}/query").mock(return_value=httpx.Response(200, content=ARCGIS_ERROR))
    with pytest.raises(DataSourceError, match="Invalid or missing input parameters"):
        ArcGisClient(http, cache).features(BHO_5K, JUIZ_DE_FORA_BOX)


@respx.mock
def test_arcgis_stops_on_an_empty_page(http: HttpClient, cache: DiskCache) -> None:
    empty = {"type": "FeatureCollection", "features": [], "exceededTransferLimit": True}
    respx.get(f"{BHO_5K.url}/query").mock(return_value=httpx.Response(200, json=empty))
    assert ArcGisClient(http, cache).features(BHO_5K, JUIZ_DE_FORA_BOX) == ()


@respx.mock
def test_arcgis_gives_up_after_too_many_pages(
    http: HttpClient, cache: DiskCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(arcgis, "MAX_PAGES", 2)
    layer = FeatureLayer(ServiceKind.ARCGIS, BHO_5K.url, BHO_5K.name, BHO_FIELDS, page_size=2)
    route = respx.get(f"{BHO_5K.url}/query").mock(
        side_effect=[
            httpx.Response(200, content=BHO_PAGE_1),
            httpx.Response(200, content=BHO_PAGE_1),
        ]
    )
    features = ArcGisClient(http, cache).features(layer, JUIZ_DE_FORA_BOX)
    assert len(features) == 2
    assert route.call_count == 2
    assert "orderByFields" not in query(route.calls[0].request)


# --- one client for both protocols -------------------------------------------------------------


@respx.mock
def test_feature_client_sends_each_layer_to_its_protocol(
    http: HttpClient, cache: DiskCache
) -> None:
    wfs = respx.get(IBGE_CREN_WFS).mock(
        side_effect=[
            httpx.Response(200, content=WFS_PAGE_1),
            httpx.Response(200, content=WFS_PAGE_2),
        ]
    )
    arcgis = respx.get(f"{BHO_5K.url}/query").mock(
        return_value=httpx.Response(200, content=BHO_PAGE_2)
    )
    client = FeatureClient(http, cache)
    assert len(client.features(SOIL_PAGES, JUIZ_DE_FORA_BOX)) == 3
    assert len(client.features(BHO_5K, JUIZ_DE_FORA_BOX)) == 2
    assert (wfs.call_count, arcgis.call_count) == (2, 1)
