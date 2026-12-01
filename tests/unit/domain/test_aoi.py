from __future__ import annotations

import json

import pytest
import shapely
from pydantic import ValidationError
from shapely.geometry import MultiPolygon, Point, Polygon, box, mapping

from geosuite.core.crs import WEB_MERCATOR
from geosuite.core.geometry import AreaMethod, area_ha
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, Municipality

JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
CELL = shapely.segmentize(box(-43.6, -21.95, -43.2, -21.55), 0.005)
SOURCE = Provenance(
    source="IBGE - API de Malhas v3",
    dataset="Malha municipal",
    version="2024",
    uri="https://servicodados.ibge.gov.br/api/v3/malhas/municipios/3136702",
)


def _aoi(**kwargs: object) -> AOI:
    params: dict[str, object] = {"unit": JUIZ_DE_FORA, "geometry": CELL}
    params.update(kwargs)
    return AOI.model_validate(params)


def test_defaults_to_sirgas_2000_and_exposes_identity() -> None:
    aoi = _aoi()
    assert aoi.crs == "EPSG:4674"
    assert aoi.label == "Juiz de Fora/MG"
    assert aoi.provenance is None


@pytest.mark.parametrize("geometry", [CELL, mapping(CELL), CELL.wkt])
def test_accepts_shapely_geojson_and_wkt(geometry: object) -> None:
    assert _aoi(geometry=geometry).geometry.equals_exact(CELL, tolerance=1e-12)


def test_repairs_invalid_geometry_on_construction() -> None:
    bowtie = Polygon([(-44, -22), (-43, -21), (-43, -22), (-44, -21), (-44, -22)])
    aoi = _aoi(geometry=bowtie)
    assert aoi.geometry.is_valid
    assert isinstance(aoi.geometry, MultiPolygon)


@pytest.mark.parametrize("geometry", [Point(-43, -21), Polygon(), 42])
def test_rejects_inputs_without_area(geometry: object) -> None:
    with pytest.raises(ValidationError):
        _aoi(geometry=geometry)


def test_normalizes_crs_inputs() -> None:
    assert _aoi(crs=4674).crs == "EPSG:4674"
    with pytest.raises(ValidationError):
        _aoi(crs=["EPSG:4674"])
    with pytest.raises(ValidationError, match="Invalid CRS"):
        _aoi(crs="EPSG:nope")


def test_area_matches_core_and_is_crs_independent() -> None:
    aoi = _aoi()
    expected = area_ha(CELL, "EPSG:4674")
    assert aoi.area_ha() == pytest.approx(expected)
    assert aoi.area_ha(AreaMethod.EQUAL_AREA) == pytest.approx(expected, rel=1e-8)
    assert aoi.to_crs(WEB_MERCATOR).area_ha() == pytest.approx(expected, rel=1e-9)


def test_bounds_and_geographic_bounds() -> None:
    aoi = _aoi()
    assert aoi.bounds == pytest.approx((-43.6, -21.95, -43.2, -21.55))
    projected = aoi.to_crs(aoi.metric_crs())
    assert projected.crs == "EPSG:31983"
    assert projected.geographic_bounds == pytest.approx(aoi.bounds, abs=1e-7)


def test_to_crs_same_target_returns_self_and_keeps_provenance() -> None:
    aoi = _aoi(provenance=SOURCE)
    assert aoi.to_crs("EPSG:4674") is aoi
    assert aoi.to_crs(WEB_MERCATOR).provenance == SOURCE


def test_json_round_trip_keeps_unit_geometry_and_provenance() -> None:
    aoi = _aoi(provenance=SOURCE)
    payload = json.loads(aoi.model_dump_json())
    assert payload["geometry"]["type"] == "Polygon"
    assert payload["unit"]["kind"] == "municipality"
    restored = AOI.model_validate_json(aoi.model_dump_json())
    assert restored.unit == aoi.unit
    assert restored.provenance == SOURCE
    assert restored.geometry.equals_exact(aoi.geometry, tolerance=1e-12)


def test_geo_interface_is_a_geojson_feature() -> None:
    feature = _aoi(unit=CustomArea(name="Botafora")).__geo_interface__
    assert feature["type"] == "Feature"
    assert feature["geometry"]["type"] == "Polygon"
    assert feature["properties"] == {
        "kind": "custom",
        "code": "botafora",
        "label": "Botafora",
        "crs": "EPSG:4674",
    }


def test_aoi_is_immutable() -> None:
    with pytest.raises(ValidationError, match="frozen"):
        _aoi().crs = "EPSG:4326"  # type: ignore[misc]
