"""IBGE Malhas adapter, replayed from recorded responses (tests/fixtures/ibge)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from shapely.geometry import box, mapping

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.malhas import (
    GEOJSON_MEDIA_TYPE,
    MALHAS_URL,
    IbgeMalhas,
    MeshQuality,
    parse_mesh,
)
from geosuite.domain.territory import UF, MacroRegion, Municipality, Region, RuralProperty, State
from geosuite.exceptions import DataSourceError
from geosuite.ports import CachePolicy

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
JUIZ_DE_FORA_MESH = (FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
MINAS_GERAIS_BOX = (-51.1, -22.95, -39.8, -14.2)


def collection(*features: dict[str, Any]) -> bytes:
    return json.dumps({"type": "FeatureCollection", "features": list(features)}).encode()


def feature(code: str, geometry: Any = None) -> dict[str, Any]:
    shape = geometry if geometry is not None else box(-45, -20, -44, -19)
    return {"type": "Feature", "geometry": mapping(shape), "properties": {"codarea": code}}


@pytest.fixture
def http() -> HttpClient:
    return HttpClient(retry=RetryPolicy(retries=0), sleep=lambda _seconds: None)


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


# --- parsing --------------------------------------------------------------------
def test_recorded_boundary_is_a_valid_polygon_inside_minas_gerais() -> None:
    geometry = parse_mesh(JUIZ_DE_FORA_MESH, "3136702")
    assert geometry.is_valid
    assert geometry.geom_type in {"Polygon", "MultiPolygon"}
    min_lon, min_lat, max_lon, max_lat = geometry.bounds
    assert MINAS_GERAIS_BOX[0] < min_lon < max_lon < MINAS_GERAIS_BOX[2]
    assert MINAS_GERAIS_BOX[1] < min_lat < max_lat < MINAS_GERAIS_BOX[3]


def test_features_of_one_unit_are_merged() -> None:
    payload = collection(feature("31", box(0, 0, 1, 1)), feature("31", box(2, 0, 3, 1)))
    assert parse_mesh(payload, "31").geom_type == "MultiPolygon"


def test_features_without_codarea_are_accepted() -> None:
    payload = json.dumps(
        {"type": "FeatureCollection", "features": [{"geometry": mapping(box(0, 0, 1, 1))}]}
    ).encode()
    assert parse_mesh(payload, "3").area == 1.0


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"not json", "invalid JSON"),
        (b"[]", "FeatureCollection"),
        (json.dumps({"type": "Feature"}).encode(), "FeatureCollection"),
        (collection(), "no feature for code 31"),
        (collection(feature("32")), "boundary of 32 when 31 was requested"),
        (
            json.dumps(
                {"type": "FeatureCollection", "features": [{"properties": {"codarea": "31"}}]}
            ).encode(),
            "invalid geometry",
        ),
        (
            json.dumps(
                {
                    "type": "FeatureCollection",
                    "features": [
                        {"geometry": {"type": "Point", "coordinates": [-44, -19]}, "properties": {}}
                    ],
                }
            ).encode(),
            "has no area",
        ),
    ],
)
def test_unexpected_payloads_are_data_source_errors(payload: bytes, message: str) -> None:
    with pytest.raises(DataSourceError, match=message):
        parse_mesh(payload, "31")


# --- adapter ----------------------------------------------------------------------
@respx.mock
def test_municipality_boundary_with_provenance(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(
        f"{MALHAS_URL}/municipios/3136702",
        params={"formato": GEOJSON_MEDIA_TYPE, "qualidade": "minima"},
    ).mock(return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH))
    aoi = IbgeMalhas(http, cache, quality=MeshQuality.MINIMA).boundary(JUIZ_DE_FORA)
    assert route.call_count == 1
    assert aoi.unit == JUIZ_DE_FORA
    assert aoi.crs == "EPSG:4674"
    assert 100_000 < aoi.area_ha() < 200_000
    assert aoi.provenance is not None
    assert aoi.provenance.source == "IBGE - API de Malhas v3"
    assert aoi.provenance.dataset == "Malha municipal"
    assert aoi.provenance.version == "qualidade minima"
    assert aoi.provenance.uri.startswith(f"{MALHAS_URL}/municipios/3136702?")
    assert "qualidade=minima" in aoi.provenance.uri


@respx.mock
def test_maxima_is_the_default_quality(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(f"{MALHAS_URL}/estados/31").mock(
        return_value=httpx.Response(200, content=collection(feature("31")))
    )
    provider = IbgeMalhas(http, cache)
    aoi = provider.boundary(State(uf=UF.MG))
    assert provider.quality is MeshQuality.MAXIMA
    assert route.calls[0].request.url.params["qualidade"] == "maxima"
    assert aoi.provenance is not None
    assert aoi.provenance.dataset == "Malha estadual"


@respx.mock
def test_region_boundary(http: HttpClient, cache: DiskCache) -> None:
    respx.get(f"{MALHAS_URL}/regioes/3").mock(
        return_value=httpx.Response(200, content=collection(feature("3")))
    )
    aoi = IbgeMalhas(http, cache).boundary(Region(region=MacroRegion.SUDESTE))
    assert aoi.label == "Região Sudeste"


@respx.mock
def test_second_request_reads_the_cache_with_the_original_download_time(
    http: HttpClient, tmp_path: Path
) -> None:
    downloaded_at = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)
    cache = DiskCache(tmp_path, clock=lambda: downloaded_at)
    route = respx.get(f"{MALHAS_URL}/municipios/3136702").mock(
        return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH)
    )
    first = IbgeMalhas(http, cache).boundary(JUIZ_DE_FORA)
    second = IbgeMalhas(http, cache).boundary(JUIZ_DE_FORA)
    assert route.call_count == 1
    assert first.geometry.equals(second.geometry)
    assert second.provenance is not None
    assert second.provenance.accessed_at == downloaded_at


@respx.mock
def test_qualities_are_cached_separately(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(f"{MALHAS_URL}/municipios/3136702").mock(
        return_value=httpx.Response(200, content=JUIZ_DE_FORA_MESH)
    )
    IbgeMalhas(http, cache, quality=MeshQuality.MINIMA).boundary(JUIZ_DE_FORA)
    IbgeMalhas(http, cache, quality=MeshQuality.MAXIMA).boundary(JUIZ_DE_FORA)
    assert route.call_count == 2


def test_offline_without_cache_names_the_unit(http: HttpClient, cache: DiskCache) -> None:
    provider = IbgeMalhas(http, cache, policy=CachePolicy.OFFLINE)
    with pytest.raises(DataSourceError, match="IBGE boundary of Juiz de Fora/MG is not in the"):
        provider.boundary(JUIZ_DE_FORA)


def test_rural_properties_are_not_served_by_ibge(http: HttpClient, cache: DiskCache) -> None:
    unit = RuralProperty(car_code="MG-3121605-0C5F2A8E51A04B7B9B5D3E9A7F1C38E2")
    with pytest.raises(TypeError, match="regions, states and municipalities"):
        IbgeMalhas(http, cache).boundary(unit)  # type: ignore[arg-type]


def test_base_url_override_drops_the_trailing_slash(http: HttpClient, cache: DiskCache) -> None:
    with respx.mock:
        route = respx.get("https://mirror.test/malhas/estados/53").mock(
            return_value=httpx.Response(200, content=collection(feature("53")))
        )
        IbgeMalhas(http, cache, base_url="https://mirror.test/malhas/").boundary(State(uf=UF.DF))
    assert route.called
