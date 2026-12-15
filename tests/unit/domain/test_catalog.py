from __future__ import annotations

from datetime import date

import pytest

from geosuite.domain.catalog import THEMES, get_theme, land_cover_dataset
from geosuite.domain.statistics import scene_counts
from geosuite.domain.themes.base import Theme
from geosuite.exceptions import ConfigurationError

TODAY = date(2026, 12, 9)
MAX_LEGEND_CLASSES = 16


def test_every_theme_is_registered_by_its_key() -> None:
    assert list(THEMES) == [
        "slope",
        "soil-texture",
        "soil-carbon",
        "precipitation",
        "surface-temperature",
        "ndvi",
        "evi",
        "forest-type",
        "tree-proximate-people",
    ]
    assert get_theme("ndvi").key == "ndvi"
    with pytest.raises(ConfigurationError, match="Unknown theme 'rain'; available: slope, "):
        get_theme("rain")
    with pytest.raises(ConfigurationError, match="Unknown land cover dataset"):
        land_cover_dataset("c99")


@pytest.mark.parametrize("theme", list(THEMES.values()), ids=list(THEMES))
def test_themes_are_complete(theme: Theme) -> None:
    assert theme.title[0].isupper()
    assert theme.notes
    assert set(theme.file_suffix[1]) <= set("abcdefghijklmnopqrstuvwxyz_")
    assert len(theme.legend.classes) <= MAX_LEGEND_CLASSES
    period = theme.default_period(TODAY)
    assert (period is None) == (theme.period_help is None)
    if theme.scene_plan(period) is not None:
        period = theme.complete(period, scene_counts({8: (10, 9)}))
    plan = theme.plan(period)
    charts = {"classes", "distribution", "scenes", "totals"}
    charts |= {f"series:{item.key}" for item in plan.series}
    assert set(theme.summary_charts) <= charts
    if "distribution" in theme.summary_charts:
        assert plan.main is not None
    if "totals" in theme.summary_charts:
        assert plan.totals is not None
