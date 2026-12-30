from __future__ import annotations

import pytest

from geosuite.domain.car import ThemeGroup
from geosuite.domain.car_property import AreaKey


def test_every_row_of_the_general_table_has_words() -> None:
    for key in AreaKey:
        portuguese, english = key.words
        assert portuguese
        assert english


@pytest.mark.parametrize(
    ("key", "group"),
    [
        (AreaKey.NATIVE_VEGETATION, ThemeGroup.NATIVE_VEGETATION),
        (AreaKey.APP, ThemeGroup.APP),
        (AreaKey.LEGAL_RESERVE, ThemeGroup.LEGAL_RESERVE),
        (AreaKey.EASEMENT, ThemeGroup.EASEMENT),
        (AreaKey.PROPERTY, None),
        (AreaKey.APP_NATIVE, None),
        (AreaKey.ENVIRONMENTAL_ASSETS, None),
    ],
)
def test_rows_of_a_theme_group_take_its_color(key: AreaKey, group: ThemeGroup | None) -> None:
    assert key.group is group
