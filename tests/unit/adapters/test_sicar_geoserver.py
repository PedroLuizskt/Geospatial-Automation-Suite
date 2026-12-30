"""Property perimeters from the SICAR GeoServer, replayed from a page recorded on 2026-12-30.

``tests/fixtures/sicar/wfs_imovel_mg_3121605.geojson`` is the exact answer of
``sicar:sicar_imoveis_mg`` to ``cod_imovel='MG-3121605-0C5F...'``; the pages of
a municipality are built here in the shape of the recorded ones, with small boxes.
"""

from __future__ import annotations

import json
import logging
import ssl
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from shapely.geometry import box, mapping

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import QueryParams
from geosuite.adapters.sicar.geoserver import (
    PYTHON_CIPHERS,
    SICAR_CIPHERS,
    SICAR_ORIGIN,
    SICAR_WFS,
    SicarGeoServer,
    layer_of,
    property_record,
    sicar_mounts,
    sicar_tls_context,
)
from geosuite.adapters.sicar.records import cql_literal, polygonal, records_of
from geosuite.domain.car import CarKind, CarSource, CarStatus
from geosuite.domain.territory import UF, Municipality
from geosuite.exceptions import AOINotFoundError, DataSourceError
from geosuite.ports import CachePolicy

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sicar"
PROPERTY_PAGE = (FIXTURES / "wfs_imovel_mg_3121605.geojson").read_bytes()
CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
EMPTY = json.dumps({"type": "FeatureCollection", "features": []}).encode()


def feature(code: str, index: int, **extra: Any) -> dict[str, Any]:
    properties = {
        "cod_imovel": code,
        "status_imovel": "AT",
        "dat_criacao": "2024-05-14T12:48:30.111Z",
        "data_atualizacao": "2024-05-14T12:50:20.896Z",
        "area": 776.5627,
        "condicao": "Aguardando análise",
        "uf": "MG",
        "municipio": "Buritizeiro",
        "cod_municipio_ibge": 3109402,
        "m_fiscal": 11.9468,
        "tipo_imovel": "IRU",
        **extra,
    }
    return {
        "type": "Feature",
        "id": f"sicar_imoveis_mg.{index}",
        "geometry_name": "geo_area_imovel",
        "geometry": mapping(box(-45 + index * 0.01, -17, -44.995 + index * 0.01, -16.995)),
        "properties": properties,
    }


def page(features: list[Any], matched: int | None) -> bytes:
    collection: dict[str, Any] = {"type": "FeatureCollection", "features": features}
    if matched is not None:
        collection |= {"numberMatched": matched, "numberReturned": len(features)}
    return json.dumps(collection).encode()


def always(data: bytes) -> Callable[[Mapping[str, Any]], bytes]:
    def answer(query: Mapping[str, Any]) -> bytes:
        del query
        return data

    return answer


class FakeHttp:
    """Answers GeoServer requests from a function of the query parameters."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_bytes(self, url: str, *, params: QueryParams | None = None) -> bytes:
        query = dict(params or {})
        self.calls.append((url, query))
        data: bytes = self.answer(query)
        return data


def municipal_pages(count: int, *, matched: bool = True) -> Any:
    codes = [f"MG-3109402-{index:032X}" for index in range(count)]

    def answer(query: Mapping[str, Any]) -> bytes:
        start, size = int(query["startIndex"]), int(query["count"])
        chunk = [feature(code, start + i) for i, code in enumerate(codes[start : start + size])]
        return page(chunk, count if matched else None)

    return answer


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


# --- TLS -------------------------------------------------------------------------
def test_the_tls_context_adds_static_rsa_after_the_forward_secret_suites() -> None:
    context = sicar_tls_context()
    names = [cipher["name"] for cipher in context.get_ciphers()]
    assert "AES256-GCM-SHA384" in names
    assert names.index("AES256-GCM-SHA384") > names.index("ECDHE-RSA-AES256-GCM-SHA384")
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname
    assert SICAR_CIPHERS.replace(":RSA+AESGCM", "") == PYTHON_CIPHERS


def test_only_the_sicar_origin_gets_its_own_transport() -> None:
    mounts = sicar_mounts()
    assert list(mounts) == [SICAR_ORIGIN]
    assert isinstance(mounts[SICAR_ORIGIN], httpx.HTTPTransport)
    assert SICAR_WFS.startswith(SICAR_ORIGIN)


# --- one property ------------------------------------------------------------------
def test_a_property_is_read_by_its_code_from_the_layer_of_its_state(cache: DiskCache) -> None:
    http = FakeHttp(always(PROPERTY_PAGE))
    read = SicarGeoServer(http, cache).property(CODE.lower())
    url, query = http.calls[0]
    assert url == SICAR_WFS
    assert query["typeNames"] == "sicar:sicar_imoveis_mg"
    assert query["CQL_FILTER"] == f"cod_imovel='{CODE}'"
    assert query["srsName"] == "EPSG:4674"
    assert query["propertyName"].endswith(",geo_area_imovel")
    (record,) = read.properties
    assert record.code == CODE
    assert record.status is CarStatus.ACTIVE
    assert record.kind is CarKind.RURAL
    assert record.condition == "Aguardando análise"
    assert record.area_ha == 35535.1827
    assert record.fiscal_modules == 888.3844
    assert (record.municipality, record.municipality_code) == ("Diamantina", "3121605")
    assert str(record.created_on) == "2020-01-09"
    assert str(record.updated_on) == "2025-03-07"
    assert record.geometry.bounds[0] == pytest.approx(-43.9351, abs=1e-4)
    assert read.source is CarSource.WFS
    assert read.provenance.dataset == "Imóveis do CAR (sicar:sicar_imoveis_mg)"
    assert read.provenance.uri == f"{SICAR_WFS}?service=WFS&typeNames=sicar:sicar_imoveis_mg"
    assert read.warnings == ()


def test_a_second_read_comes_from_the_cache(cache: DiskCache) -> None:
    http = FakeHttp(always(PROPERTY_PAGE))
    SicarGeoServer(http, cache).property(CODE)
    offline = SicarGeoServer(http, cache, policy=CachePolicy.OFFLINE).property(CODE)
    assert len(http.calls) == 1
    assert offline.properties[0].code == CODE


def test_a_code_the_registry_does_not_have_is_not_found(cache: DiskCache) -> None:
    sicar = SicarGeoServer(FakeHttp(always(EMPTY)), cache)
    with pytest.raises(AOINotFoundError, match=r"is not in the SICAR \(sicar:sicar_imoveis_mg\)"):
        sicar.property(CODE)


def test_an_invalid_code_is_rejected_before_any_request(cache: DiskCache) -> None:
    http = FakeHttp(always(EMPTY))
    with pytest.raises(AOINotFoundError, match="Invalid CAR code"):
        SicarGeoServer(http, cache).property("MG-3121605-XYZ")
    assert http.calls == []


def test_an_ogc_exception_is_an_error_and_is_not_cached(cache: DiskCache) -> None:
    error = b"<ows:ExceptionReport><ows:ExceptionText>Illegal property name</ows:ExceptionText>"
    http = FakeHttp(always(error))
    sicar = SicarGeoServer(http, cache)
    with pytest.raises(DataSourceError, match="Illegal property name"):
        sicar.property(CODE)
    http.answer = always(PROPERTY_PAGE)
    assert sicar.property(CODE).properties[0].code == CODE


# --- a municipality -----------------------------------------------------------------
def test_a_municipality_is_read_by_its_ibge_code_in_sorted_pages(
    cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    http = FakeHttp(municipal_pages(5))
    with caplog.at_level(logging.INFO, logger="geosuite"):
        read = SicarGeoServer(http, cache, page_size=2).municipality(BURITIZEIRO, box(0, 0, 1, 1))
    assert [query["startIndex"] for _, query in http.calls] == [0, 2, 4]
    assert {query["CQL_FILTER"] for _, query in http.calls} == {"cod_municipio_ibge=3109402"}
    assert {query["sortBy"] for _, query in http.calls} == {"cod_imovel"}
    assert len(read.properties) == 5
    assert read.provenance.accessed_at is not None
    assert "read in 3 pages" in caplog.text


def test_without_a_match_count_pages_stop_at_the_first_short_one(cache: DiskCache) -> None:
    http = FakeHttp(municipal_pages(4, matched=False))
    read = SicarGeoServer(http, cache, page_size=2).municipality(BURITIZEIRO, box(0, 0, 1, 1))
    assert [query["startIndex"] for _, query in http.calls] == [0, 2, 4]
    assert len(read.properties) == 4


def test_repeated_codes_and_broken_geometries_are_reported(
    cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    broken = feature("MG-3109402-" + "B" * 32, 9)
    broken["geometry"] = {"type": "Polygon", "coordinates": []}
    features = [
        feature("MG-3109402-" + "A" * 32, 1),
        feature("MG-3109402-" + "A" * 32, 2),
        broken,
        "not a feature",
    ]
    http = FakeHttp(always(page(features, 4)))
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        read = SicarGeoServer(http, cache).municipality(BURITIZEIRO, box(0, 0, 1, 1))
    assert len(read.properties) == 1
    assert read.warnings == (
        "SICAR WFS sicar:sicar_imoveis_mg of Buritizeiro/MG: 1 repeated CAR code(s) kept once",
        "SICAR WFS sicar:sicar_imoveis_mg of Buritizeiro/MG: 2 feature(s) without a readable "
        "geometry or code left out",
    )
    assert "repeated CAR code" in caplog.text


def test_the_page_size_must_be_positive(cache: DiskCache) -> None:
    with pytest.raises(ValueError, match="page_size must be positive"):
        SicarGeoServer(FakeHttp(always(EMPTY)), cache, page_size=0)


# --- records ------------------------------------------------------------------------
def test_records_tolerate_missing_and_odd_attributes() -> None:
    record = property_record(
        {"cod_imovel": " mg-3109402-abc ", "cod_municipio_ibge": "31094.5", "status_imovel": None},
        box(0, 0, 1, 1),
    )
    assert record.code == "MG-3109402-ABC"
    assert record.municipality_code is None
    assert record.status is None
    assert record.kind is None
    assert record.area_ha is None
    assert record.created_on is None


def test_features_without_a_code_are_left_out() -> None:
    raw = feature("MG-3109402-" + "A" * 32, 1)
    raw["properties"]["cod_imovel"] = "  "
    assert records_of([raw], property_record) == [None]


@pytest.mark.parametrize(
    "raw",
    [None, {}, {"type": "Point", "coordinates": [0, 0]}, {"type": "Polygon", "coordinates": [[]]}],
)
def test_unreadable_geometries_become_none(raw: object) -> None:
    assert polygonal(raw) is None


def test_cql_literals_escape_quotes_and_layers_follow_the_state() -> None:
    assert cql_literal("a'b") == "'a''b'"
    assert layer_of("SP") == "sicar:sicar_imoveis_sp"
