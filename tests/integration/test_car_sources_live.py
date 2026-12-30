"""Live checks of the CAR sources (opt-in: ``pytest --run-integration``).

They read the SICAR GeoServer (with its TLS settings, ADR 0001), the public
consultation WFS and, when DuckDB is installed, the GeoParquet copy into a
temporary cache, and confirm what the fixtures cannot: that the layers,
attributes and filters the adapters rely on still answer, and that the areas
of MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 (Diamantina/MG) measured in UTM
still match the ones the SICAR declares. One test reads every registration of
Buritizeiro/MG (three pages of 1,000).
"""

from __future__ import annotations

import importlib.util
from collections.abc import Iterator
from pathlib import Path

import pytest
from shapely.geometry import box

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.sicar.consulta import ConsultaThemes
from geosuite.adapters.sicar.geoserver import SicarGeoServer, sicar_mounts
from geosuite.adapters.sicar.parquet import ParquetCar
from geosuite.analyses.car_property import PropertyCharacterization
from geosuite.domain.car import CarStatus, ThemeGroup
from geosuite.domain.car_property import AreaKey
from geosuite.domain.territory import UF, Municipality

pytestmark = pytest.mark.integration

CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
DECLARED_HA = 35535.1827
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)


@pytest.fixture(scope="module")
def http() -> Iterator[HttpClient]:
    with HttpClient(timeout_s=120, retry=RetryPolicy(retries=2), mounts=sicar_mounts()) as client:
        yield client


@pytest.fixture(scope="module")
def cache(tmp_path_factory: pytest.TempPathFactory) -> DiskCache:
    folder: Path = tmp_path_factory.mktemp("car-cache")
    return DiskCache(folder, ttl=None)


def test_the_geoserver_answers_a_property_by_its_code(http: HttpClient, cache: DiskCache) -> None:
    read = SicarGeoServer(http, cache).property(CODE)
    (record,) = read.properties
    assert record.area_ha == DECLARED_HA
    assert record.municipality_code == "3121605"
    assert record.status is not None
    assert record.fiscal_modules is not None


def test_the_public_consultation_answers_the_themes(http: HttpClient, cache: DiskCache) -> None:
    themes = ConsultaThemes(http, cache).themes(CODE)
    groups = {feature.group for feature in themes.features}
    assert {ThemeGroup.NATIVE_VEGETATION, ThemeGroup.LEGAL_RESERVE, ThemeGroup.APP} <= groups
    vegetation = next(f for f in themes.features if f.group is ThemeGroup.NATIVE_VEGETATION)
    assert vegetation.name == "Remanescente de Vegetação Nativa"
    assert vegetation.declared_ha is not None


def test_the_property_is_characterized_from_its_code_alone(
    http: HttpClient, cache: DiskCache
) -> None:
    read = SicarGeoServer(http, cache).property(CODE)
    themes = ConsultaThemes(http, cache).themes(CODE)
    biomes = FeatureClient(http, cache)
    result = PropertyCharacterization(biomes).run(read, themes).result
    assert result.crs == "EPSG:31983"
    assert result.area_ha == pytest.approx(DECLARED_HA, abs=1e-2)
    assert result.area(AreaKey.NATIVE_VEGETATION).share > 0.99
    assert result.legal_reserve.zones
    assert result.legal_reserve.effective_fraction == pytest.approx(0.20)


def test_the_geoserver_lists_every_registration_of_buritizeiro(
    http: HttpClient, cache: DiskCache
) -> None:
    read = SicarGeoServer(http, cache).municipality(BURITIZEIRO, box(-45.6, -18.0, -44.8, -16.6))
    assert len(read.properties) > 1500
    assert all(record.municipality_code == "3109402" for record in read.properties)
    assert any(record.status is CarStatus.CANCELLED for record in read.properties)


@pytest.mark.skipif(importlib.util.find_spec("duckdb") is None, reason="needs the parquet extra")
def test_the_geoparquet_copy_answers_a_property(cache: DiskCache) -> None:
    read = ParquetCar(cache).property(CODE)
    assert read.properties[0].area_ha == DECLARED_HA
    assert read.provenance.license is not None
