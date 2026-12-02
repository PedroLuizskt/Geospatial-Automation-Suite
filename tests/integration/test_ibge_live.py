"""Live checks against the IBGE services (opt-in: ``pytest --run-integration``).

They download real data into a temporary cache, so they confirm what the
recorded fixtures cannot: that the endpoints, parameters and payload formats
still hold, and that the geodesic areas agree with the official IBGE figures.

Reference values:

* Juiz de Fora/MG: 1,435.749 km2 (IBGE, Área territorial brasileira 2022).
* Legal Amazon: 5,014,107.875 km2 (IBGE, Amazônia Legal 2024, 2024 mesh).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from geosuite.adapters.ibge.malhas import MeshQuality
from geosuite.config import load_settings
from geosuite.domain.territory import UF
from geosuite.exceptions import AmbiguousAOIError
from geosuite.workflows.aoi import AOIService, open_aoi_service

pytestmark = pytest.mark.integration

JUIZ_DE_FORA_OFFICIAL_HA = 143_574.9
LEGAL_AMAZON_OFFICIAL_HA = 501_410_787.5
TOLERANCE = 0.005  # 0.5 %: official areas are computed on a projected mesh


@pytest.fixture(scope="module")
def service(tmp_path_factory: pytest.TempPathFactory) -> Iterator[AOIService]:
    cache_dir: Path = tmp_path_factory.mktemp("ibge-cache")
    with open_aoi_service(load_settings(cache_dir=cache_dir)) as aoi_service:
        yield aoi_service


def test_juiz_de_fora_area_matches_the_official_figure(service: AOIService) -> None:
    aoi = service.boundary(service.municipality("Juiz de Fora", UF.MG))
    assert aoi.area_ha() == pytest.approx(JUIZ_DE_FORA_OFFICIAL_HA, rel=TOLERANCE)


def test_bom_jesus_exists_in_five_states(service: AOIService) -> None:
    with pytest.raises(AmbiguousAOIError) as excinfo:
        service.municipality("Bom Jesus")
    states = sorted(label.split(" ")[1].split("/")[1] for label in excinfo.value.candidates)
    assert states == ["PB", "PI", "RN", "RS", "SC"]


def test_municipality_created_after_2017_resolves(service: AOIService) -> None:
    assert service.municipality("Boa Esperança do Norte").uf is UF.MT


@pytest.mark.parametrize("quality", list(MeshQuality))
def test_every_mesh_quality_is_accepted(
    quality: MeshQuality, tmp_path_factory: pytest.TempPathFactory
) -> None:
    settings = load_settings(cache_dir=tmp_path_factory.mktemp(f"mesh-{quality.value}"))
    with open_aoi_service(settings, quality=quality) as aoi_service:
        aoi = aoi_service.boundary(aoi_service.state("DF"))
    assert aoi.area_ha() == pytest.approx(576_000, rel=0.05)  # DF: 5,760.8 km2


def test_legal_amazon_area_matches_the_official_figure(service: AOIService) -> None:
    aoi = service.legal_amazon()
    assert aoi.area_ha() == pytest.approx(LEGAL_AMAZON_OFFICIAL_HA, rel=TOLERANCE)
