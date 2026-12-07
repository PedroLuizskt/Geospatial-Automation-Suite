from __future__ import annotations

import pytest
from pydantic import ValidationError

from geosuite.domain.land_cover import MIN_MAPPED_SHARE, LandCoverResult, TransitionArea
from geosuite.domain.mapbiomas import (
    FARMING,
    FOREST,
    LEGEND_C11,
    NATIVE_VEGETATION_GROUPS,
    NON_VEGETATED,
)
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.territory import UF, Municipality

UNIT = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)


def table(year: int, areas_ha: dict[int, float]) -> ClassAreaTable:
    return ClassAreaTable.from_areas(
        f"Land cover {year}",
        {class_id: area * 10_000 for class_id, area in areas_ha.items()},
        LEGEND_C11.names("en"),
    )


def result(**changes: object) -> LandCoverResult:
    fields: dict[str, object] = {
        "unit": UNIT,
        "dataset": "mapbiomas-brazil-lulc-c11",
        "edition": "Coleção 11",
        "years": (1985, 2025),
        "tables": {
            1985: table(1985, {3: 400.0, 15: 500.0, 24: 100.0}),
            2025: table(2025, {3: 300.0, 15: 550.0, 24: 140.0, 99: 5.0}),
        },
        "transitions": (
            TransitionArea(from_id=3, to_id=3, area_ha=280.0),
            TransitionArea(from_id=3, to_id=15, area_ha=100.0),
            TransitionArea(from_id=15, to_id=24, area_ha=40.0),
            TransitionArea(from_id=3, to_id=24, area_ha=20.0),
        ),
        "transition_years": (1985, 2025),
        "region_area_ha": 1000.0,
    }
    fields.update(changes)
    return LandCoverResult.model_validate(fields)


def test_areas_and_series() -> None:
    cover = result()
    assert cover.table(1985).total_area_ha == pytest.approx(1000.0)
    assert cover.area_ha(2025, 15) == pytest.approx(550.0)
    assert cover.area_ha(1985, 99) == 0.0
    assert cover.class_ids() == [15, 3, 24, 99]
    assert cover.series(3) == pytest.approx({1985: 400.0, 2025: 300.0})
    assert cover.mapped_area_ha(2025) == pytest.approx(995.0)
    with pytest.raises(KeyError):
        cover.table(2000)


def test_mapped_share_and_poorly_mapped_years() -> None:
    cover = result(region_area_ha=1004.0)
    assert cover.mapped_share(1985) == pytest.approx(1000.0 / 1004.0)
    assert cover.poorly_mapped_years() == [2025]  # 995 / 1004 is under 99.5%
    assert cover.poorly_mapped_years(0.99) == []
    assert MIN_MAPPED_SHARE == 0.995


def test_unknown_classes_and_groups() -> None:
    cover = result()
    assert cover.unknown_classes(LEGEND_C11) == [99]
    groups = cover.group_areas(2025, LEGEND_C11)
    assert groups[FOREST] == pytest.approx(300.0)
    assert groups[FARMING] == pytest.approx(550.0)
    assert groups[NON_VEGETATED] == pytest.approx(140.0)
    assert sum(groups.values()) == pytest.approx(990.0)  # class 99 belongs to no group
    share = cover.group_share(2025, LEGEND_C11, NATIVE_VEGETATION_GROUPS)
    assert share == pytest.approx(300.0 / 995.0)
    assert cover.group_share(2025, LEGEND_C11, frozenset({7777})) == 0.0


def test_group_share_of_an_empty_year_is_zero() -> None:
    cover = result(
        years=(2025,), tables={2025: table(2025, {})}, transitions=(), transition_years=None
    )
    assert cover.group_share(2025, LEGEND_C11, NATIVE_VEGETATION_GROUPS) == 0.0


def test_changes_skip_persistence_and_sort_by_area() -> None:
    cover = result()
    changes = cover.changes()
    assert [(item.from_id, item.to_id) for item in changes] == [(3, 15), (15, 24), (3, 24)]
    assert cover.changes(1) == changes[:1]
    assert cover.changed_area_ha() == pytest.approx(160.0)
    assert TransitionArea(from_id=3, to_id=3, area_ha=1.0).changed is False


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"years": (2025, 1985)}, "ascending and unique"),
        ({"years": (1985, 1985, 2025)}, "ascending and unique"),
        ({"years": (1985, 2000, 2025)}, "one entry per year"),
        ({"transition_years": None}, "transitions need transition_years"),
        ({"region_area_ha": 0.0}, "greater than 0"),
    ],
)
def test_inconsistent_results_are_rejected(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        result(**changes)


def test_round_trip_through_json() -> None:
    cover = result()
    again = LandCoverResult.model_validate_json(cover.model_dump_json())
    assert again == cover
    assert again.tables[2025].rows[0].label == "Forest Formation"
