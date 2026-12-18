"""Live checks of the vector theme sources (opt-in: ``pytest --run-integration``).

They read the IBGE GeoServer (WFS, workspace CREN) and the ANA ArcGIS servers
(BHO 2017) into a temporary cache and confirm what the fixtures cannot: that
the layers, attributes and paging the themes rely on still exist. Run them
first after a change of server, and before trusting a new layer.

The box is a small part of Juiz de Fora/MG, so each layer answers in a few
pages; two tests measure the whole municipality. Their bounds follow from the
data, not from expected values: soil classes must carry the color of a SiBCS
order, every spring heads a first-order stretch, and the 50k network (courses
draining 50 km² or more) is a part of the 5k one (5 km² or more).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from shapely.geometry import box

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.analyses.drainage import DrainageAnalysis
from geosuite.analyses.vectors import VectorThemeAnalysis
from geosuite.config import load_settings
from geosuite.domain.aoi import AOI
from geosuite.domain.territory import UF
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import (
    DOWNSTREAM,
    HYDROGRAPHY,
    LENGTH_KM,
    STRAHLER,
    STRETCH_CODE,
    DrainageNetwork,
)
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.domain.vector_themes.vegetation import BIOMES, VEGETATION
from geosuite.workflows.aoi import open_aoi_service

pytestmark = pytest.mark.integration

SMALL_BOX = box(-43.40, -21.80, -43.30, -21.70)


@pytest.fixture(scope="module")
def features(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FeatureClient]:
    cache_dir: Path = tmp_path_factory.mktemp("feature-cache")
    with HttpClient(timeout_s=120, retry=RetryPolicy(retries=2)) as http:
        yield FeatureClient(http, DiskCache(cache_dir, ttl=None))


@pytest.fixture(scope="module")
def juiz_de_fora(tmp_path_factory: pytest.TempPathFactory) -> AOI:
    settings = load_settings(cache_dir=tmp_path_factory.mktemp("ibge-cache"))
    with open_aoi_service(settings) as service:
        return service.boundary(service.municipality("Juiz de Fora", UF.MG))


@pytest.mark.parametrize("theme", [SOILS, GEOMORPHOLOGY, VEGETATION], ids=lambda t: t.key)
def test_wfs_layers_answer_with_their_attributes(
    theme: VectorTheme, features: FeatureClient
) -> None:
    found = features.features(theme.layer, SMALL_BOX, label="live box")
    assert found, f"{theme.layer.name} returned nothing for the box"
    names = {theme.classes.name_of(feature) for feature in found}
    assert theme.classes.missing not in names, f"{theme.layer.name}: {theme.classes.fields} empty"
    if theme.secondary is not None:
        assert any(feature.text(theme.secondary.fields[0]) for feature in found)


def test_biomes_are_read_whole(features: FeatureClient) -> None:
    found = features.features(BIOMES.layer, SMALL_BOX)
    names = {BIOMES.classes.name_of(feature) for feature in found}
    assert {"Amazônia", "Cerrado", "Mata Atlântica", "Pantanal"} <= names


@pytest.mark.parametrize("network", list(DrainageNetwork), ids=lambda n: n.value)
def test_bho_networks_have_codes_orders_and_lengths(
    network: DrainageNetwork, features: FeatureClient
) -> None:
    found = features.features(HYDROGRAPHY.layer(network), SMALL_BOX, label="live box")
    assert found, f"BHO {network} returned nothing for the box"
    assert all(feature.integer(STRETCH_CODE) is not None for feature in found)
    assert any(feature.integer(DOWNSTREAM) is not None for feature in found)
    assert all((feature.integer(STRAHLER) or 0) >= 1 for feature in found)
    assert all((feature.number(LENGTH_KM) or 0) > 0 for feature in found)


def test_soils_of_juiz_de_fora_cover_the_unit(features: FeatureClient, juiz_de_fora: AOI) -> None:
    result = VectorThemeAnalysis(features, SOILS).run(juiz_de_fora).result
    assert result.mapped_share == pytest.approx(1.0, abs=0.01)
    assert "Latossolo" in {row.label for row in result.classes.rows}
    named = {rule.color for rule in SOILS.colors}
    assert {row.color for row in result.classes.rows} <= named, "a class missed its SiBCS color"


def test_drainage_of_juiz_de_fora_is_consistent(features: FeatureClient, juiz_de_fora: AOI) -> None:
    fine = DrainageAnalysis(features, HYDROGRAPHY).run(juiz_de_fora).result
    coarse = DrainageAnalysis(features, HYDROGRAPHY, DrainageNetwork.COARSE).run(juiz_de_fora)
    assert fine.network == "5k"
    first_order = next(item for item in fine.orders if item.order == 1)
    assert 0 < fine.springs <= first_order.stretches  # every spring heads an order-1 stretch
    assert 0.1 < fine.density_km_per_km2 < 3.0  # courses draining 5 km² or more only
    assert "Rio Paraibuna" in {river.name for river in fine.rivers}
    assert coarse.result.springs < fine.springs
    assert coarse.result.length_km < fine.length_km
