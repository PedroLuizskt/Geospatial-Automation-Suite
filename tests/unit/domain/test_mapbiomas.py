"""The embedded Collection 11 legend against the publisher's legend file.

``tests/fixtures/mapbiomas/legend_c11.csv`` is written by
``scripts/record_mapbiomas_fixtures.py`` from the official
``legend_code_mapbiomas_brazil_collection_11.csv`` (columns normalized to
``id,name_pt,name_en,color``). When it is absent, the comparison is skipped.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest

from geosuite.domain.catalog import DEFAULT_LAND_COVER, LAND_COVER, land_cover_dataset
from geosuite.domain.mapbiomas import (
    FARMING,
    FOREST,
    HERBACEOUS,
    LEGEND_C11,
    LULC_C11,
    NATIVE_VEGETATION_GROUPS,
    NON_VEGETATED,
    WATER,
)
from geosuite.exceptions import ConfigurationError

LEGEND_FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "mapbiomas" / "legend_c11.csv"


def test_collection_11_has_33_classes_in_5_groups() -> None:
    assert len(LEGEND_C11.classes) == 33
    assert [group.id for group in LEGEND_C11.groups] == [
        FOREST,
        HERBACEOUS,
        FARMING,
        NON_VEGETATED,
        WATER,
    ]
    sizes = {group.id: 0 for group in LEGEND_C11.groups}
    for item in LEGEND_C11.classes:
        sizes[item.group] += 1
    assert sizes == {FOREST: 6, HERBACEOUS: 7, FARMING: 12, NON_VEGETATED: 6, WATER: 2}
    assert frozenset({FOREST, HERBACEOUS}) == NATIVE_VEGETATION_GROUPS


@pytest.mark.parametrize(
    ("class_id", "group"),
    [(3, FOREST), (12, HERBACEOUS), (15, FARMING), (21, FARMING), (24, NON_VEGETATED), (33, WATER)],
)
def test_groups_of_common_classes(class_id: int, group: int) -> None:
    found = LEGEND_C11.group_of(class_id)
    assert found is not None
    assert found.id == group


def test_collection_11_dataset() -> None:
    assert LULC_C11.asset_id.endswith("collection11/mapbiomas_brazil_collection11_coverage_v3")
    assert LULC_C11.band(1985) == "classification_1985"
    assert LULC_C11.band(2025) == "classification_2025"
    assert LULC_C11.scale_m == 30.0
    assert LULC_C11.license == "CC BY 4.0"


def test_catalog() -> None:
    assert land_cover_dataset() is LULC_C11
    assert land_cover_dataset(DEFAULT_LAND_COVER) is LULC_C11
    assert dict(LAND_COVER) == {"mapbiomas-brazil-lulc-c11": LULC_C11}
    with pytest.raises(ConfigurationError, match="available: mapbiomas-brazil-lulc-c11"):
        land_cover_dataset("mapbiomas-c99")


@pytest.mark.skipif(
    not LEGEND_FIXTURE.is_file(),
    reason="record tests/fixtures/mapbiomas with scripts/record_mapbiomas_fixtures.py",
)
def test_legend_matches_the_published_file() -> None:
    with LEGEND_FIXTURE.open(encoding="utf-8", newline="") as handle:
        published = {int(row["id"]): row for row in csv.DictReader(handle)}
    missing = sorted(item.id for item in LEGEND_C11.classes if item.id not in published)
    assert not missing, f"classes absent from the published legend: {missing}"
    differences = [
        f"{item.id}: {field} {getattr(item, field)!r} != {published[item.id][field]!r}"
        for item in LEGEND_C11.classes
        for field in ("name_pt", "name_en", "color")
        if getattr(item, field).casefold() != published[item.id][field].strip().casefold()
    ]
    assert not differences, differences
