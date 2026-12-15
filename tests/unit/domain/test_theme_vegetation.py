from __future__ import annotations

from datetime import date

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import IndexLayer
from geosuite.domain.periods import Period
from geosuite.domain.statistics import scene_counts
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.vegetation import EVI, NDVI
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44.0, -21.0, -43.99, -20.99))
AREA = AOI_.area_ha() * 10_000
TODAY = date(2026, 12, 9)


def test_periods() -> None:
    assert NDVI.default_period(TODAY) == Period(years=(2025,))
    assert NDVI.parse_period("2025-08", TODAY) == Period(years=(2025,), month=8)
    assert NDVI.parse_period("2024", TODAY) == Period(years=(2024,))
    assert NDVI.parse_period("2026-12", TODAY) == Period(years=(2026,), month=12)
    with pytest.raises(ValueError, match="2026-12 has not begun"):
        NDVI.parse_period("2026-12", date(2026, 11, 30))
    with pytest.raises(ValueError, match="Sentinel-2 covers 2019-2026"):
        NDVI.parse_period("2018-07", TODAY)


def test_scenes_choose_the_month() -> None:
    scenes = scene_counts({6: (14, 10), 7: (12, 11)})
    assert NDVI.scene_plan(Period(years=(2025,))).year == 2025
    assert NDVI.scene_plan(None).year == 2019
    assert NDVI.complete(Period(years=(2025,)), scenes) == Period(years=(2025,), month=7)
    given = Period(years=(2025,), month=3)
    assert NDVI.complete(given, scenes) == given
    assert NDVI.complete(None, scenes) == Period(years=(2019,), month=7)
    with pytest.raises(ValueError, match="No Sentinel-2 scene under 20% clouds"):
        NDVI.complete(Period(years=(2025,)), scene_counts({}))


def test_plan_covers_one_month() -> None:
    plan = EVI.plan(Period(years=(2025,), month=12))
    assert plan.main is not None
    layer = plan.main.layer
    assert isinstance(layer, IndexLayer)
    assert (layer.index, layer.start, layer.end) == ("evi", date(2025, 12, 1), date(2026, 1, 1))
    august = NDVI.plan(Period(years=(2025,), month=8))
    assert august.main is not None
    assert isinstance(august.main.layer, IndexLayer)
    assert august.main.layer.end == date(2025, 9, 1)
    for period in (None, Period(years=(2025,))):
        with pytest.raises(ValueError, match="complete the period first"):
            NDVI.plan(period)


def test_ndvi_report_numbers() -> None:
    fake = FakeEarthEngineGateway(
        surfaces={"ndvi": [(0.35, 0.25 * AREA), (0.72, 0.75 * AREA)]}, scenes={8: (10, 9)}
    )
    result = ThemeAnalysis(fake, NDVI).run(AOI_, Period(years=(2025,)))
    assert result.period == Period(years=(2025,), month=8)
    assert [row.class_id for row in result.classes.rows] == [2, 4]
    assert result.analysis_scale_m == 10.0
    assert len(result.scenes) == 12
