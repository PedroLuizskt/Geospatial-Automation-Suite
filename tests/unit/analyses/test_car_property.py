"""Characterization of a CAR property: the real zip of MG-3121605 and demo properties elsewhere."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from shapely.geometry import box

from geosuite.adapters.sicar.archive import SicarArchive
from geosuite.analyses.car_property import (
    PropertyCharacterization,
    PropertyOutcome,
    _legal_amazon_parts,
)
from geosuite.core.forest_code import ReserveStatus, Typology
from geosuite.domain.car import (
    CarProperty,
    CarRead,
    CarSource,
    CarThemeFeature,
    CarThemes,
    ThemeGroup,
)
from geosuite.domain.car_property import AreaKey
from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS
from geosuite.testing import FakeFeatureService
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_property,
    demo_provenance,
)

FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "sicar" / "imovel_mg_3121605_feicoes.zip"
)
MT_CODE = "MT-5103700-92A39DC62FDF4D88874F218D41BE1C7F"
MA_CODE = "MA-2111300-" + "A" * 32


def biomes(*items: tuple[str, tuple[float, float, float, float]]) -> FakeFeatureService:
    return FakeFeatureService(
        {BIOME_LIMITS.name: [Feature(box(*bounds), {"bioma": name}) for name, bounds in items]}
    )


def run_demo(
    code: str, bounds: tuple[float, float, float, float], service: FakeFeatureService
) -> PropertyOutcome:
    record, themes = demo_property(code, bounds)
    repository = FakeCarRepository([record])
    return PropertyCharacterization(service).run(
        repository.property(code), FakeCarThemes({code: themes}).themes(code)
    )


def test_the_real_property_matches_its_declared_areas_in_utm() -> None:
    source = SicarArchive(FIXTURE)
    service = biomes(
        ("Cerrado", (-50, -25, -43.8, -10)), ("Mata Atlântica", (-43.8, -25, -38, -10))
    )
    outcome = PropertyCharacterization(service).run(
        source.property(DEMO_CODE), source.themes(DEMO_CODE)
    )
    result = outcome.result
    assert result.crs == "EPSG:31983"
    assert result.area_ha == pytest.approx(35535.1827, abs=1e-3)
    assert result.registry.declared_area_ha == 35535.1827
    assert result.area(AreaKey.NATIVE_VEGETATION).area_ha == pytest.approx(35534.5556, abs=1e-3)
    assert result.area(AreaKey.APP).area_ha == pytest.approx(18.9711, abs=1e-3)
    assert result.area(AreaKey.APP_NATIVE).area_ha == pytest.approx(18.9711, abs=1e-3)
    assert result.area(AreaKey.NO_COVER).area_ha < 0.01
    assert result.area(AreaKey.LEGAL_RESERVE).area_ha == pytest.approx(7364.6544, abs=1e-3)
    assert result.area(AreaKey.ENVIRONMENTAL_ASSETS).area_ha == pytest.approx(7383.6255, abs=1e-3)
    reserve = result.legal_reserve
    assert [zone.biome for zone in reserve.zones] == ["Cerrado", "Mata Atlântica"]
    assert not any(zone.in_legal_amazon for zone in reserve.zones)
    assert reserve.effective_fraction == pytest.approx(0.20)
    assert reserve.required_ha == pytest.approx(0.2 * result.area_ha)
    assert reserve.status is ReserveStatus.SURPLUS
    assert reserve.balance_ha == pytest.approx(7364.6544 - 0.2 * 35535.1827, abs=1e-2)
    assert [item.dataset for item in result.provenance] == [
        "Feições do imóvel (arquivo da consulta pública)",
        "Biomas do Brasil (BDiA)",
    ]
    assert result.themes_source is CarSource.ARCHIVE
    assert result.warnings == ()
    river = next(theme for theme in result.themes if theme.group is ThemeGroup.WATER)
    assert river.declared_ha == 1.2544
    assert river.area_ha == pytest.approx(0.6272, abs=1e-3)
    assert set(outcome.pieces.groups) == {
        ThemeGroup.NATIVE_VEGETATION,
        ThemeGroup.APP,
        ThemeGroup.LEGAL_RESERVE,
        ThemeGroup.WATER,
    }


def test_inside_the_legal_amazon_each_biome_keeps_its_share() -> None:
    bounds = (-55.1, -12.1, -55.0, -12.0)
    service = biomes(("Amazônia", (-60, -15, -55.06, -5)), ("Cerrado", (-55.06, -15, -50, -5)))
    result = run_demo(MT_CODE, bounds, service).result
    reserve = result.legal_reserve
    zones = {zone.biome: zone for zone in reserve.zones}
    assert zones["Amazônia"].typology is Typology.FOREST
    assert zones["Amazônia"].fraction == 0.80
    assert zones["Cerrado"].typology is Typology.CERRADO
    assert zones["Cerrado"].fraction == 0.35
    share = zones["Amazônia"].area_ha / reserve.base_area_ha
    assert share == pytest.approx(0.4, abs=0.01)
    assert reserve.effective_fraction == pytest.approx(0.4 * 0.8 + 0.6 * 0.35, abs=0.01)
    assert reserve.status is ReserveStatus.DEFICIT


def test_maranhao_is_split_at_the_44th_meridian() -> None:
    bounds = (-44.05, -3.0, -43.95, -2.9)
    result = run_demo(MA_CODE, bounds, biomes(("Amazônia", (-50, -10, -40, 0)))).result
    zones = result.legal_reserve.zones
    assert [(zone.in_legal_amazon, zone.fraction) for zone in zones] == [(True, 0.8), (False, 0.2)]
    assert zones[0].area_ha == pytest.approx(zones[1].area_ha, rel=0.01)


def test_maranhao_east_of_the_meridian_and_far_west_have_one_part() -> None:
    east = box(-43.9, -3, -43.8, -2.9)
    west = box(-45, -3, -44.9, -2.9)
    assert [inside for _, inside in _legal_amazon_parts("MA", east)] == [False]
    assert [inside for _, inside in _legal_amazon_parts("MA", west)] == [True]
    assert [inside for _, inside in _legal_amazon_parts("AM", west)] == [True]


@pytest.mark.parametrize(("code", "fraction"), [(MT_CODE, 0.80), (DEMO_CODE, 0.20)])
def test_without_the_biome_map_the_rule_of_the_state_is_assumed(code: str, fraction: float) -> None:
    result = run_demo(code, (-44.0, -18.0, -43.9, -17.9), biomes()).result
    reserve = result.legal_reserve
    assert [zone.biome for zone in reserve.zones] == [None]
    assert reserve.effective_fraction == pytest.approx(fraction)
    assert "does not cover the property" in result.warnings[0]
    assert all(item.dataset != "Biomas do Brasil (BDiA)" for item in result.provenance)


def test_a_partial_or_unknown_biome_gives_the_rest_to_the_largest_part(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bounds = (-44.0, -18.0, -43.9, -17.9)
    service = biomes(
        ("Cerrado", (-44.0, -18.0, -43.93, -17.9)),
        ("Sistema Costeiro-Marinho", (-43.93, -18.0, -43.92, -17.9)),
        ("Mata Atlântica", (-43.92, -18.0, -43.91, -17.9)),
        ("Cerrado", (50, 50, 51, 51)),
    )
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        result = run_demo(DEMO_CODE, bounds, service).result
    reserve = result.legal_reserve
    assert sum(zone.area_ha for zone in reserve.zones) == pytest.approx(reserve.base_area_ha)
    assert reserve.zones[0].area_ha > 0.8 * reserve.base_area_ha
    assert "covers 80.0% of the property" in caplog.text


def test_the_general_table_of_the_demo_property() -> None:
    outcome = run_demo(
        DEMO_CODE, (-44.0, -18.0, -43.9, -17.9), biomes(("Cerrado", (-50, -25, -40, -10)))
    )
    result, pieces = outcome.result, outcome.pieces
    share = {row.key: row.share for row in result.areas}
    assert share[AreaKey.PROPERTY] == 1
    assert share[AreaKey.NATIVE_VEGETATION] == pytest.approx(0.60, abs=1e-3)
    assert share[AreaKey.CONSOLIDATED] == pytest.approx(0.38, abs=1e-3)
    assert share[AreaKey.NO_COVER] == pytest.approx(0.0, abs=1e-6)
    assert share[AreaKey.APP] == pytest.approx(0.12, abs=1e-3)
    assert share[AreaKey.APP_NATIVE] == pytest.approx(0.05, abs=1e-3)
    assert share[AreaKey.APP_TO_RESTORE] == pytest.approx(0.05, abs=1e-3)
    assert share[AreaKey.LEGAL_RESERVE] == pytest.approx(0.25, abs=1e-3)
    assert share[AreaKey.LEGAL_RESERVE_NATIVE] == pytest.approx(0.25, abs=1e-3)
    assert share[AreaKey.ENVIRONMENTAL_ASSETS] == pytest.approx(0.25 + 0.12, abs=1e-3)
    assert share[AreaKey.EASEMENT] == pytest.approx(0.05, abs=1e-3)
    assert share[AreaKey.FALLOW] == 0
    assert [row.key for row in result.areas] == list(AreaKey)
    vegetation = result.themes_of(ThemeGroup.NATIVE_VEGETATION)
    assert len(vegetation) == 1
    assert vegetation[0].polygons == 2
    assert vegetation[0].declared_ha is None
    groups = [theme.group for theme in result.themes]
    assert groups == sorted(groups, key=list(ThemeGroup).index)
    assert len(pieces.themes) == 9
    with pytest.raises(KeyError):
        result.model_copy(update={"areas": ()}).area(AreaKey.PROPERTY)


def test_themes_of_another_property_are_refused() -> None:
    record, themes = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    read = CarRead((record,), demo_provenance(CarSource.WFS), CarSource.WFS)
    other = CarThemes(MT_CODE, tuple(themes), demo_provenance(CarSource.WFS), CarSource.WFS)
    with pytest.raises(ValueError, match="cannot characterize"):
        PropertyCharacterization(biomes()).run(read, other)


def test_a_declared_area_far_from_the_measured_one_is_reported() -> None:
    record, themes = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    wrong = CarProperty(
        code=record.code, geometry=record.geometry, area_ha=10.0, fiscal_modules=1.0
    )
    read = CarRead(
        (wrong,), demo_provenance(CarSource.PARQUET), CarSource.PARQUET, ("copy warning",)
    )
    themes_read = FakeCarThemes({DEMO_CODE: themes}).themes(DEMO_CODE)
    result = (
        PropertyCharacterization(biomes(("Cerrado", (-50, -25, -40, -10))))
        .run(read, themes_read)
        .result
    )
    assert result.warnings[0] == "copy warning"
    assert "differs from the declared 10.0000 ha" in result.warnings[1]
    assert result.registry.source is CarSource.PARQUET


def test_a_property_without_themes_has_no_declared_cover() -> None:
    record, _ = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    outside = CarThemeFeature(
        "Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION, box(10, 10, 11, 11)
    )
    read = FakeCarRepository([record]).property(DEMO_CODE)
    themes = FakeCarThemes({DEMO_CODE: [outside]}).themes(DEMO_CODE)
    result = (
        PropertyCharacterization(biomes(("Cerrado", (-50, -25, -40, -10)))).run(read, themes).result
    )
    assert result.area(AreaKey.NO_COVER).share == pytest.approx(1.0)
    assert result.area(AreaKey.NATIVE_VEGETATION).area_ha == 0
    assert result.area(AreaKey.APP_NATIVE).area_ha == 0
    assert result.themes == ()
    assert result.legal_reserve.existing_ha == 0
    assert result.legal_reserve.status is ReserveStatus.DEFICIT
