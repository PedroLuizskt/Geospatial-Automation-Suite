"""IBGE Localidades adapter, replayed from recorded responses (tests/fixtures/ibge)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import (
    MUNICIPALITIES_URL,
    IbgeLocalidades,
    parse_municipalities,
)
from geosuite.domain.territory import UF
from geosuite.exceptions import AmbiguousAOIError, DataSourceError
from geosuite.ports import CachePolicy

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"
MUNICIPALITIES = (FIXTURES / "municipios.json").read_bytes()


@pytest.fixture
def http() -> HttpClient:
    return HttpClient(retry=RetryPolicy(retries=0), sleep=lambda _seconds: None)


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


# --- parsing --------------------------------------------------------------------
def test_recorded_list_parses_into_municipalities() -> None:
    municipalities = parse_municipalities(MUNICIPALITIES)
    by_code = {item.geocode: item for item in municipalities}
    assert len(municipalities) == 21
    assert by_code["3136702"].label == "Juiz de Fora/MG"
    assert by_code["5300108"].uf is UF.DF
    assert by_code["5101837"].uf is UF.MT


def test_records_without_microrregiao_still_parse() -> None:
    record = {
        "id": 5101837,
        "nome": "Boa Esperança do Norte",
        "microrregiao": None,
        "regiao-imediata": {"regiao-intermediaria": {"UF": {"sigla": "MT"}}},
    }
    (municipality,) = parse_municipalities(json.dumps([record]).encode())
    assert municipality.label == "Boa Esperança do Norte/MT"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"<html>", "invalid JSON"),
        (b"{}", "did not return a list"),
        (b"[]", "did not return a list"),
        (b'[{"nome": "Sem Codigo"}]', "record #0"),
        (b'[{"id": 9912345, "nome": "Lugar"}]', "record #0"),
        (b'[{"id": 31367, "nome": "Curto"}]', "record #0"),
        (b'[{"id": 3136702, "nome": ""}]', "record #0"),
        (b"[42]", "record #0"),
    ],
)
def test_unexpected_payloads_are_data_source_errors(payload: bytes, message: str) -> None:
    with pytest.raises(DataSourceError, match=message):
        parse_municipalities(payload)


# --- adapter ----------------------------------------------------------------------
@respx.mock
def test_gazetteer_is_downloaded_once_and_then_read_from_the_cache(
    http: HttpClient, cache: DiskCache
) -> None:
    route = respx.get(MUNICIPALITIES_URL).mock(
        return_value=httpx.Response(200, content=MUNICIPALITIES)
    )
    directory = IbgeLocalidades(http, cache)
    assert directory.gazetteer().resolve("juiz de fora").geocode == "3136702"
    assert directory.gazetteer() is directory.gazetteer()
    assert route.call_count == 1
    IbgeLocalidades(http, cache).gazetteer()
    assert route.call_count == 1


@respx.mock
def test_recorded_homonyms_are_reported(http: HttpClient, cache: DiskCache) -> None:
    respx.get(MUNICIPALITIES_URL).mock(return_value=httpx.Response(200, content=MUNICIPALITIES))
    gazetteer = IbgeLocalidades(http, cache).gazetteer()
    with pytest.raises(AmbiguousAOIError) as excinfo:
        gazetteer.resolve("Bom Jesus")
    assert [label.split(" ")[1][-2:] for label in excinfo.value.candidates] == [
        "PB",
        "PI",
        "RN",
        "RS",
        "SC",
    ]
    assert gazetteer.resolve("Sao Domingos", UF.GO).geocode == "5219803"


@respx.mock
def test_refresh_downloads_even_with_a_fresh_copy(http: HttpClient, cache: DiskCache) -> None:
    route = respx.get(MUNICIPALITIES_URL).mock(
        return_value=httpx.Response(200, content=MUNICIPALITIES)
    )
    IbgeLocalidades(http, cache).gazetteer()
    IbgeLocalidades(http, cache, policy=CachePolicy.REFRESH).gazetteer()
    assert route.call_count == 2


def test_offline_without_cache_fails_clearly(http: HttpClient, cache: DiskCache) -> None:
    with pytest.raises(DataSourceError, match="IBGE municipality list is not in the cache"):
        IbgeLocalidades(http, cache, policy=CachePolicy.OFFLINE).gazetteer()


@respx.mock
def test_api_outage_is_a_data_source_error(http: HttpClient, cache: DiskCache) -> None:
    respx.get(MUNICIPALITIES_URL).mock(return_value=httpx.Response(503))
    with pytest.raises(DataSourceError, match="HTTP 503"):
        IbgeLocalidades(http, cache).gazetteer()
