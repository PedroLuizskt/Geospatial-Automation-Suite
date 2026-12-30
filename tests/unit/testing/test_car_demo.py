from __future__ import annotations

import pytest
from shapely.geometry import box

from geosuite.domain.car import CarSource, ThemeGroup
from geosuite.domain.territory import UF, Municipality
from geosuite.exceptions import AOINotFoundError
from geosuite.testing.car_demo import (
    DEMO_CODE,
    FakeCarRepository,
    FakeCarThemes,
    demo_municipality,
    demo_property,
)

BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)


def test_the_fake_repository_answers_by_code_and_by_municipality() -> None:
    record, _ = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    grid = demo_municipality(BURITIZEIRO, (-45.2, -17.4, -45.0, -17.2), columns=2, rows=1)
    repository = FakeCarRepository([record, *grid], source=CarSource.PARQUET)
    assert repository.property(DEMO_CODE.lower()).properties == (record,)
    assert len(repository.municipality(BURITIZEIRO, box(0, 0, 1, 1)).properties) == 2
    assert repository.calls == [("property", DEMO_CODE.lower()), ("municipality", "3109402")]
    with pytest.raises(AOINotFoundError, match="not in the demo registry"):
        repository.property("MG-3109402-" + "F" * 32)


def test_the_fake_themes_answer_known_codes_and_nothing_else() -> None:
    _, themes = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    source = FakeCarThemes({DEMO_CODE: themes}, source=CarSource.ARCHIVE)
    assert len(source.themes(DEMO_CODE).features) == len(themes)
    assert source.themes("MG-3109402-" + "F" * 32).features == ()
    assert source.calls == [DEMO_CODE, "MG-3109402-" + "F" * 32]
    assert source.themes(DEMO_CODE).source is CarSource.ARCHIVE


def test_the_demo_property_declares_every_kind_of_theme() -> None:
    record, themes = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    assert record.unit.car_code == DEMO_CODE
    assert {theme.group for theme in themes} == set(ThemeGroup) - {
        ThemeGroup.FALLOW,
        ThemeGroup.RESTRICTED_USE,
    }
    assert all(record.geometry.covers(theme.geometry) for theme in themes)


def test_the_demo_municipality_has_one_settlement_and_overlapping_neighbours() -> None:
    grid = demo_municipality(BURITIZEIRO, (-45.2, -17.4, -45.0, -17.2))
    assert len(grid) == 16
    assert [record.kind.value for record in grid if record.kind is not None].count("AST") == 1
    assert grid[0].geometry.intersects(grid[1].geometry)
    assert all(record.code.startswith("MG-3109402-") for record in grid)
