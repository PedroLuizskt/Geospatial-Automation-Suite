from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from shapely.geometry import box

from geosuite.adapters.ibge.localidades import MUNICIPALITIES_URL
from geosuite.adapters.ibge.malhas import MALHAS_URL, MeshQuality
from geosuite.config import load_settings
from geosuite.core.forest_code import LEGAL_AMAZON_FULL_STATES
from geosuite.domain.aoi import AOI
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import (
    UF,
    MacroRegion,
    Municipality,
    Region,
    State,
)
from geosuite.exceptions import AmbiguousAOIError, AOINotFoundError
from geosuite.ports import BoundaryUnit, CachePolicy
from geosuite.workflows.aoi import LEGAL_AMAZON_NAME, AOIService, open_aoi_service

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ibge"


def _municipality(geocode: str, name: str) -> Municipality:
    return Municipality(geocode=geocode, name=name, uf=UF.from_ibge_code(geocode[:2]))


class FakeDirectory:
    def __init__(self) -> None:
        self._gazetteer = Gazetteer(
            [
                _municipality("3136702", "Juiz de Fora"),
                _municipality("4302303", "Bom Jesus"),
                _municipality("2201903", "Bom Jesus"),
            ]
        )

    def gazetteer(self) -> Gazetteer:
        return self._gazetteer


class FakeBoundaries:
    """One-degree squares, distinct per unit, with a provenance per call."""

    def __init__(self, *, with_provenance: bool = True) -> None:
        self.requested: list[BoundaryUnit] = []
        self.with_provenance = with_provenance

    def boundary(self, unit: BoundaryUnit) -> AOI:
        self.requested.append(unit)
        index = len(self.requested)
        if isinstance(unit, State) and unit.uf is UF.MA:
            geometry = box(-46.0, -6.0, -42.0, -2.0)
        else:
            geometry = box(-80 + 2 * index, -10, -79 + 2 * index, -9)
        provenance = (
            Provenance(
                source="IBGE - API de Malhas v3",
                dataset="Malha estadual",
                version="qualidade maxima",
                uri=f"https://api.test/malhas/estados/{unit.code}?qualidade=maxima",
                accessed_at=datetime(2026, 12, index, tzinfo=UTC),
            )
            if self.with_provenance
            else None
        )
        return AOI(unit=unit, geometry=geometry, provenance=provenance)


@pytest.fixture
def boundaries() -> FakeBoundaries:
    return FakeBoundaries()


@pytest.fixture
def service(boundaries: FakeBoundaries) -> AOIService:
    return AOIService(FakeDirectory(), boundaries)


@pytest.mark.parametrize("uf", [None, UF.MG, "MG", "Minas Gerais", "31"])
def test_municipality_accepts_the_state_in_any_form(
    service: AOIService, uf: UF | str | None
) -> None:
    assert service.municipality("juiz de fora", uf).geocode == "3136702"


def test_homonyms_need_the_state(service: AOIService) -> None:
    with pytest.raises(AmbiguousAOIError):
        service.municipality("Bom Jesus")
    assert service.municipality("Bom Jesus", "PI").geocode == "2201903"


def test_unknown_state_for_the_municipality(service: AOIService) -> None:
    with pytest.raises(AOINotFoundError, match="No state"):
        service.municipality("Bom Jesus", "ZZ")


def test_states_and_regions_resolve_without_downloads(service: AOIService) -> None:
    assert service.state("minas gerais") == State(uf=UF.MG)
    assert service.region("SE") == Region(region=MacroRegion.SUDESTE)


def test_boundary_delegates_to_the_provider(
    service: AOIService, boundaries: FakeBoundaries
) -> None:
    unit = service.state("MG")
    assert service.boundary(unit).unit == unit
    assert boundaries.requested == [unit]


def test_legal_amazon_is_built_from_its_nine_states(
    service: AOIService, boundaries: FakeBoundaries
) -> None:
    aoi = service.legal_amazon()
    assert sorted(unit.code for unit in boundaries.requested) == sorted(
        UF(code).ibge_code for code in {*LEGAL_AMAZON_FULL_STATES, "MA"}
    )
    assert aoi.unit.name == LEGAL_AMAZON_NAME
    assert aoi.unit.kind == "custom"
    assert aoi.geometry.bounds[2] == -44.0
    assert aoi.provenance is not None
    assert aoi.provenance.source == "IBGE - API de Malhas v3 + LC 124/2007, art. 2"
    assert aoi.provenance.uri == "https://api.test/malhas/estados"
    assert aoi.provenance.version == "qualidade maxima"
    assert aoi.provenance.accessed_at == datetime(2026, 12, 9, tzinfo=UTC)


def test_legal_amazon_without_source_provenance() -> None:
    service = AOIService(FakeDirectory(), FakeBoundaries(with_provenance=False))
    assert service.legal_amazon().provenance is None


# --- composition root -----------------------------------------------------------
@respx.mock
def test_open_aoi_service_wires_ibge_adapters_and_the_disk_cache(tmp_path: Path) -> None:
    respx.get(MUNICIPALITIES_URL).mock(
        return_value=httpx.Response(200, content=(FIXTURES / "municipios.json").read_bytes())
    )
    mesh = respx.get(f"{MALHAS_URL}/municipios/3136702").mock(
        return_value=httpx.Response(
            200, content=(FIXTURES / "malha_municipio_3136702_minima.geojson").read_bytes()
        )
    )
    settings = load_settings(cache_dir=tmp_path / "cache", http_retries=0)
    with open_aoi_service(settings, quality=MeshQuality.MINIMA) as service:
        aoi = service.boundary(service.municipality("Juiz de Fora", "MG"))
    assert aoi.label == "Juiz de Fora/MG"
    assert mesh.calls[0].request.url.params["qualidade"] == "minima"
    assert any((tmp_path / "cache" / "ibge" / "malhas").rglob("*.geojson"))
    with open_aoi_service(settings, policy=CachePolicy.OFFLINE, quality=MeshQuality.MINIMA) as svc:
        assert svc.boundary(svc.municipality("3136702")).geometry.equals(aoi.geometry)
    assert mesh.call_count == 1
