from __future__ import annotations

from datetime import date

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import THEMES
from geosuite.domain.territory import CustomArea
from geosuite.testing.demo import DEMO_SCENES, demo_gateway, demo_surfaces

AOI_ = AOI(unit=CustomArea(name="Demo"), geometry=box(-43.6, -21.9, -43.2, -21.6))
AREA = AOI_.area_ha() * 10_000


@pytest.mark.parametrize("key", list(THEMES))
def test_every_theme_has_data_in_the_demo_world(key: str) -> None:
    theme = THEMES[key]
    result = ThemeAnalysis(demo_gateway(AREA), theme).run(
        AOI_, theme.default_period(date(2026, 12, 9))
    )
    assert result.classes.rows
    assert all(series.means() for series in result.series)
    assert all(total.value > 0 for total in result.totals)


def test_demo_surfaces_and_scenes() -> None:
    surfaces = demo_surfaces(1.0)
    assert len(DEMO_SCENES) == 12
    rain = [
        value
        for key, patches in surfaces.items()
        if "/m" in key and "CHIRPS" in key
        for value, _ in patches
    ]
    assert max(rain) == 290.0
    assert min(rain) == 15.0
