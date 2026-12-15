from __future__ import annotations

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import AssetLayer
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.forest import (
    FOREST_ASSET,
    FOREST_TYPE,
    TPP_ASSET,
    TPP_BANDS,
    TREE_PROXIMATE_PEOPLE,
)
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44.0, -21.0, -43.99, -20.99))
AREA = AOI_.area_ha() * 10_000


def test_forest_types_cover_only_forests() -> None:
    plan = FOREST_TYPE.plan(None)
    assert plan.classes == AssetLayer(
        asset_id=FOREST_ASSET, select=("classification",), mosaic=True, native_scale_m=30.0
    )
    fake = FakeEarthEngineGateway(surfaces={FOREST_ASSET: [(1, 0.2 * AREA), (3, 0.1 * AREA)]})
    result = ThemeAnalysis(fake, FOREST_TYPE).run(AOI_)
    assert result.mapped_share == pytest.approx(0.3)
    assert result.warnings == ()  # forests do not cover the unit, and that is no gap


def test_people_are_mapped_at_1_km_and_totalled_four_ways() -> None:
    plan = TREE_PROXIMATE_PEOPLE.plan(None)
    assert plan.main is not None
    assert plan.main.layer.bands == ("TPP_1km",)
    assert plan.totals is not None
    assert plan.totals.layer.bands == TPP_BANDS
    fake = FakeEarthEngineGateway(
        surfaces={
            f"{TPP_ASSET}/TPP_1km": [(0.0, 0.5 * AREA), (2.0, 0.5 * AREA)],
            TPP_ASSET: [(1.0, AREA)],
        }
    )
    result = ThemeAnalysis(fake, TREE_PROXIMATE_PEOPLE).run(AOI_)
    people = result.statistic("tree_proximate_people")
    assert people is not None
    assert people.total == pytest.approx(AREA / 10_000)
    assert [total.key for total in result.totals] == list(TPP_BANDS)
    assert result.totals[1].value == pytest.approx(AREA / 10_000)
    assert result.totals[0].unit_en == "people"
    assert [row.class_id for row in result.classes.rows] == [1, 3]
    assert TREE_PROXIMATE_PEOPLE.variable.unit_in("en") == "people/ha"
