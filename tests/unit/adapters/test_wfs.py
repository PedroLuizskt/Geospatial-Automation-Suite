"""GeoJSON pages and the WFS client, replayed from pages derived from a probe of the IBGE server.

``tests/fixtures/features/wfs_*.json`` keep the exact shape GeoServer sent
when probed in December 2026 (``numberMatched``, ``numberReturned``,
``geometry_name``) for ``CREN:PD_ORDEM`` around Juiz de Fora, with its
polygons replaced by small boxes.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from shapely.geometry import box

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.geojson import (
    checked_collection,
    checked_page,
    compress,
    decompress,
    to_features,
)
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.wfs import WfsClient
from geosuite.domain.features import FeatureLayer, ServiceKind
from geosuite.exceptions import DataSourceError
from geosuite.ports import CachePolicy

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "features"
IBGE_CREN_WFS = "https://geoservicos.ibge.gov.br/geoserver/CREN/ows"
WFS_PAGE_1 = (FIXTURES / "wfs_pd_ordem_page1.json").read_bytes()
WFS_PAGE_2 = (FIXTURES / "wfs_pd_ordem_page2.json").read_bytes()
JUIZ_DE_FORA_BOX = box(-43.68761, -21.94402, -43.15319, -21.55107)
SOIL_PAGES = FeatureLayer(
    ServiceKind.WFS, IBGE_CREN_WFS, "CREN:PD_ORDEM", ("legenda",), page_size=2
)
OGC_EXCEPTION = (
    b'<?xml version="1.0" encoding="UTF-8"?><ows:ExceptionReport '
    b'xmlns:ows="http://www.opengis.net/ows/1.1" version="2.0.0">\n'
    b'<ows:Exception exceptionCode="NoApplicableCode">\n<ows:ExceptionText>Cannot do natural '
    b"order without a primary key, please add it or specify a manual sort over existing "
    b"attributes</ows:ExceptionText>\n</ows:Exception>\n</ows:ExceptionReport>"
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


# --- GeoJSON pages ------------------------------------------------------------------------


def test_compression_is_reproducible() -> None:
    assert compress(WFS_PAGE_1) == compress(WFS_PAGE_1)
    assert decompress(compress(WFS_PAGE_1)) == WFS_PAGE_1
    assert gzip.decompress(compress(b"x")) == b"x"


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (OGC_EXCEPTION, "Cannot do natural order without a primary key"),
        (b"<html>Bad gateway</html>", "Bad gateway"),
        (ARCGIS_ERROR, "Invalid or missing input parameters"),
        (
            json.dumps({"error": {"message": "Bad", "details": ["'f' is wrong"]}}).encode(),
            "Bad \\('f' is wrong\\)",
        ),
        (json.dumps({"error": "Token required"}).encode(), "Token required"),
        (b"{not json", "the answer is not JSON"),
        (b"[1, 2]", "expected a JSON object, got list"),
    ],
)
def test_service_errors_are_reported(body: bytes, message: str) -> None:
    with pytest.raises(DataSourceError, match=message):
        checked_page(body, "IBGE WFS CREN:PD_ORDEM")


def test_a_collection_needs_a_feature_list() -> None:
    assert checked_collection(WFS_PAGE_1, "page")["numberMatched"] == 3
    with pytest.raises(DataSourceError, match="not a GeoJSON FeatureCollection"):
        checked_collection(b'{"type": "FeatureCollection"}', "page")
    with pytest.raises(DataSourceError, match="not a GeoJSON FeatureCollection"):
        checked_collection(b'{"type": "Feature", "features": []}', "page")


def test_features_keep_the_fields_and_drop_repeats_and_empty_geometries() -> None:
    raw: list[Any] = json.loads(WFS_PAGE_1)["features"]
    raw += [
        "not a feature",
        {"id": "x.1", "geometry": None, "properties": {"legenda": "Sem geometria"}},
        {"id": "x.2", "geometry": {"type": "Polygon", "coordinates": []}},
        {"id": "x.3", "geometry": {"type": "Point", "coordinates": ["a", "b"]}},
        {"id": "x.4", "geometry": {"type": "Bogus", "coordinates": [1, 2]}},
        {"geometry": {"type": "Point", "coordinates": [-43.3, -21.7]}, "properties": None},
    ]
    seen: set[object] = {"PD_ORDEM.2518"}
    features = to_features(raw, ["legenda"], seen)
    assert [feature.text("legenda") for feature in features] == ["Argissolo", None]
    assert "PD_ORDEM.5287" in seen
    assert to_features(raw[:2], ["legenda"]) != []


# --- WFS ------------------------------------------------------------------------------------


@respx.mock
def test_wfs_reads_every_page_of_the_box(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(IBGE_CREN_WFS).mock(
        side_effect=[
            httpx.Response(200, content=WFS_PAGE_1),
            httpx.Response(200, content=WFS_PAGE_2),
        ]
    )
    client = WfsClient(http, cache)
    features = client.features(SOIL_PAGES, JUIZ_DE_FORA_BOX, label="Juiz de Fora/MG")
    assert sorted(feature.text("legenda") or "" for feature in features) == [
        "Afloramentos Rochosos, Dunas e Áreas Urbanas",
        "Argissolo",
        "Cambissolo",
    ]
    first, second = (query(call.request) for call in route.calls)
    assert first["typeNames"] == "CREN:PD_ORDEM"
    assert first["bbox"] == "-43.6877,-21.9441,-43.1531,-21.5510,EPSG:4674"
    assert first["srsName"] == "EPSG:4674"
    assert first["outputFormat"] == "application/json"
    assert first["propertyName"] == "legenda,geom"
    assert (first["startIndex"], second["startIndex"]) == ("0", "2")
    assert "sortBy" not in first
    again = WfsClient(http, cache, policy=CachePolicy.OFFLINE).features(
        SOIL_PAGES, JUIZ_DE_FORA_BOX
    )
    assert len(again) == len(features)
    assert route.call_count == 2
    pages = sorted((cache.root / "wfs" / "cren-pd-ordem").rglob("*.gz"))
    assert len(pages) == 2
    assert decompress(pages[0].read_bytes()).startswith(b"{")


@respx.mock
def test_wfs_stops_on_a_short_page_and_reads_whole_layers_without_box(
    http: HttpClient, cache: DiskCache
) -> None:
    page = json.loads(WFS_PAGE_1)
    page.pop("numberMatched")
    page.pop("totalFeatures")
    page["features"] = page["features"][:1]
    route = respx.get(IBGE_CREN_WFS).mock(return_value=httpx.Response(200, json=page))
    whole = FeatureLayer(
        ServiceKind.WFS,
        IBGE_CREN_WFS,
        "CREN:lm_bioma_250",
        ("legenda",),
        whole=True,
        order_by="bioma",
    )
    features = WfsClient(http, cache).features(whole, JUIZ_DE_FORA_BOX)
    assert len(features) == 1
    params = query(route.calls[0].request)
    assert "bbox" not in params
    assert params["sortBy"] == "bioma"


@respx.mock
def test_wfs_follows_matched_counts_without_a_total(http: HttpClient, cache: DiskCache) -> None:
    first = json.loads(WFS_PAGE_1)
    first.pop("numberMatched")
    first.pop("totalFeatures")
    last = json.loads(WFS_PAGE_2)
    last["features"] = last["features"][:1]
    route = respx.get(IBGE_CREN_WFS).mock(
        side_effect=[httpx.Response(200, json=first), httpx.Response(200, json=last)]
    )
    assert len(WfsClient(http, cache).features(SOIL_PAGES, JUIZ_DE_FORA_BOX)) == 3
    assert route.call_count == 2


@respx.mock
def test_wfs_exceptions_are_raised_and_never_cached(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(IBGE_CREN_WFS).mock(
        side_effect=[
            httpx.Response(200, content=OGC_EXCEPTION),
            httpx.Response(200, content=WFS_PAGE_1),
            httpx.Response(200, content=WFS_PAGE_2),
        ]
    )
    client = WfsClient(http, cache)
    with pytest.raises(DataSourceError, match=r"CREN:PD_ORDEM of Juiz de Fora/MG \[page 1\]"):
        client.features(SOIL_PAGES, JUIZ_DE_FORA_BOX, label="Juiz de Fora/MG")
    assert len(client.features(SOIL_PAGES, JUIZ_DE_FORA_BOX)) == 3
    assert route.call_count == 3


@respx.mock
def test_wfs_http_errors_become_data_source_errors(http: HttpClient, cache: DiskCache) -> None:
    respx.get(IBGE_CREN_WFS).mock(return_value=httpx.Response(400, content=OGC_EXCEPTION))
    with pytest.raises(DataSourceError):
        WfsClient(http, cache).features(SOIL_PAGES, JUIZ_DE_FORA_BOX)
