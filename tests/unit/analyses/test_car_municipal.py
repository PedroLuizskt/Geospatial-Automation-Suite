"""The CAR dossier of a municipality over the demo grid of registrations."""

from __future__ import annotations

import logging

import pytest
from shapely.geometry import box

from geosuite.analyses.car_municipal import MunicipalDossier
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarRead, CarSource, CarStatus, SizeClass
from geosuite.domain.territory import UF, CustomArea, Municipality
from geosuite.testing.car_demo import FakeCarRepository, demo_municipality, demo_provenance

BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
BOUNDS = (-45.2, -17.4, -45.0, -17.2)


def test_properties_are_grouped_by_status_kind_size_and_condition() -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*BOUNDS))
    records = demo_municipality(BURITIZEIRO, BOUNDS)
    outcome = MunicipalDossier().run(
        aoi, FakeCarRepository(records).municipality(BURITIZEIRO, aoi.geometry)
    )
    result = outcome.result
    assert result.count == 16
    assert result.crs == "EPSG:31983"
    assert [(row.key, row.count) for row in result.by_status] == [
        ("AT", 10),
        ("PE", 2),
        ("SU", 2),
        ("CA", 2),
    ]
    assert result.status_row(CarStatus.RECTIFIED).count == 0
    assert result.status_row(CarStatus.ACTIVE).area_ha == pytest.approx(
        sum(r.area_ha or 0 for r in records if r.status is CarStatus.ACTIVE)
    )
    assert [(row.key, row.count) for row in result.by_kind] == [("IRU", 15), ("AST", 1)]
    assert [row.key for row in result.by_size] == [size.value for size in SizeClass]
    assert result.by_condition[0].count >= result.by_condition[-1].count
    assert {row.key for row in result.by_condition} >= {"Cancelado por decisão administrativa"}
    assert result.declared_area_ha == pytest.approx(sum(r.area_ha or 0 for r in records))
    assert [row.area_ha for row in result.properties] == sorted(
        (row.area_ha for row in result.properties), reverse=True
    )
    first = result.properties[0]
    assert BOUNDS[0] < first.lon < BOUNDS[2]
    assert BOUNDS[1] < first.lat < BOUNDS[3]
    assert first.measured_ha > 0
    assert outcome.pieces.codes[0] == first.code
    assert len(outcome.pieces.geometries) == 16


def test_active_cover_counts_overlaps_once() -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*BOUNDS))
    records = demo_municipality(BURITIZEIRO, BOUNDS)
    result = (
        MunicipalDossier()
        .run(aoi, FakeCarRepository(records).municipality(BURITIZEIRO, aoi.geometry))
        .result
    )
    assert 0 < result.active_covered_share < 1
    assert result.active_overlap_ha > 0
    assert result.region_area_ha == pytest.approx(aoi.area_ha(), rel=1e-3)


def test_a_municipality_without_registrations_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*BOUNDS))
    read = CarRead((), demo_provenance(CarSource.PARQUET), CarSource.PARQUET, ("copy lags",))
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        result = MunicipalDossier().run(aoi, read).result
    assert result.count == 0
    assert result.by_status == ()
    assert result.active_covered_ha == 0
    assert result.warnings == ("copy lags", "No CAR registration was found for Buritizeiro/MG")
    assert result.source is CarSource.PARQUET
    assert "No CAR registration" in caplog.text


def test_properties_without_declared_area_use_the_measured_one() -> None:
    aoi = AOI(unit=BURITIZEIRO, geometry=box(*BOUNDS))
    (record,) = demo_municipality(BURITIZEIRO, BOUNDS, columns=1, rows=1)
    bare = type(record)(code=record.code, geometry=record.geometry)
    read = CarRead((bare,), demo_provenance(CarSource.WFS), CarSource.WFS)
    result = MunicipalDossier().run(aoi, read).result
    (row,) = result.properties
    assert row.area_ha == row.measured_ha
    assert [(group.key, group.count) for group in result.by_status] == [(None, 1)]
    assert [(group.key, group.count) for group in result.by_condition] == [(None, 1)]


def test_a_dossier_needs_a_municipality() -> None:
    aoi = AOI(unit=CustomArea(name="Gleba"), geometry=box(*BOUNDS))
    read = CarRead((), demo_provenance(CarSource.WFS), CarSource.WFS)
    with pytest.raises(ValueError, match="made for a municipality"):
        MunicipalDossier().run(aoi, read)
