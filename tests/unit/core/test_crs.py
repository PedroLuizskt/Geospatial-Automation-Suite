from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pyproj import CRS

from geosuite.core import crs as crs_mod
from geosuite.exceptions import CRSError


def test_brazil_albers_has_ibge_parameters() -> None:
    albers = CRS.from_user_input(crs_mod.BRAZIL_ALBERS)
    assert albers.name == "SIRGAS 2000 / Brazil Albers"
    operation = albers.coordinate_operation
    assert operation is not None
    params = {p.name: float(p.value) for p in operation.params}
    assert params["Latitude of false origin"] == -12
    assert params["Longitude of false origin"] == -54
    assert params["Latitude of 1st standard parallel"] == -2
    assert params["Latitude of 2nd standard parallel"] == -22


@pytest.mark.parametrize(("zone", "code"), sorted(crs_mod.SIRGAS2000_UTM_EPSG.items()))
def test_sirgas_utm_table_matches_the_epsg_registry(zone: crs_mod.UTMZone, code: int) -> None:
    assert CRS.from_epsg(code).name == f"SIRGAS 2000 / UTM zone {zone}"


@pytest.mark.parametrize(
    ("lon", "lat", "expected"),
    [
        (-43.35, -21.76, 31983),  # Juiz de Fora, MG: 23S
        (-67.81, -9.97, 31979),  # Rio Branco, AC: 19S
        (-60.67, 2.82, 31974),  # Boa Vista, RR: 20N
        (-32.42, -3.85, 31985),  # Fernando de Noronha: 25S
    ],
)
def test_sirgas2000_utm_for_brazilian_places(lon: float, lat: float, expected: int) -> None:
    assert crs_mod.sirgas2000_utm(lon, lat).to_epsg() == expected


def test_utm_zone_edges() -> None:
    assert crs_mod.utm_zone(-180.0, 0.0) == crs_mod.UTMZone(1, "N")
    assert crs_mod.utm_zone(180.0, -0.1) == crs_mod.UTMZone(60, "S")
    assert str(crs_mod.utm_zone(-45.0, -15.0)) == "23S"


@pytest.mark.parametrize(("lon", "lat"), [(-181.0, 0.0), (0.0, -81.0), (0.0, 85.0)])
def test_utm_zone_rejects_points_outside_the_domain(lon: float, lat: float) -> None:
    with pytest.raises(CRSError):
        crs_mod.utm_zone(lon, lat)


def test_sirgas2000_utm_rejects_zones_without_an_epsg_code() -> None:
    with pytest.raises(CRSError, match="23N"):
        crs_mod.sirgas2000_utm(-45.0, 1.0)


def test_select_metric_crs_small_area_uses_utm() -> None:
    assert crs_mod.select_metric_crs((-43.6, -21.9, -43.1, -21.6)).to_epsg() == 31983


def test_select_metric_crs_wide_area_uses_albers() -> None:
    minas_gerais = (-51.05, -22.93, -39.86, -14.23)
    assert crs_mod.select_metric_crs(minas_gerais).name == "SIRGAS 2000 / Brazil Albers"


def test_select_metric_crs_falls_back_to_albers_without_utm_code() -> None:
    assert crs_mod.select_metric_crs((-45.5, 0.5, -44.5, 1.5)).name == "SIRGAS 2000 / Brazil Albers"


def test_select_metric_crs_rejects_inverted_bounds() -> None:
    with pytest.raises(CRSError, match="Inverted"):
        crs_mod.select_metric_crs((-43.0, -21.0, -44.0, -22.0))


@pytest.mark.parametrize("value", ["EPSG:4674", 4674, CRS.from_epsg(4674)])
def test_normalize_crs_accepts_common_inputs(value: crs_mod.CRSLike) -> None:
    assert crs_mod.normalize_crs(value).to_epsg() == 4674
    assert crs_mod.crs_label(value) == "EPSG:4674"


def test_normalize_crs_rejects_garbage() -> None:
    with pytest.raises(CRSError, match="Invalid CRS"):
        crs_mod.normalize_crs("EPSG:not-a-code")


def test_crs_label_falls_back_to_name_without_authority() -> None:
    custom = "+proj=aea +lat_0=-12 +lon_0=-54 +lat_1=-2 +lat_2=-22 +ellps=GRS80 +units=m"
    assert crs_mod.crs_label(custom) == crs_mod.normalize_crs(custom).name


@given(
    lon=st.floats(min_value=-74.0, max_value=-34.8),
    lat=st.floats(min_value=-33.7, max_value=-0.01),
)
def test_every_point_in_southern_brazil_gets_a_sirgas_utm(lon: float, lat: float) -> None:
    projected = crs_mod.sirgas2000_utm(lon, lat)
    assert projected.name.startswith("SIRGAS 2000 / UTM zone")
    assert projected.name.endswith("S")
