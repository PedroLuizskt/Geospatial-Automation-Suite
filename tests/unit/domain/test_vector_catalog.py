"""The catalog of vector themes: every theme by its key, complete and consistent."""

from __future__ import annotations

import pytest

from geosuite.domain.catalog import VECTOR_THEMES, get_vector_theme
from geosuite.domain.features import ServiceKind
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY, DrainageTheme
from geosuite.domain.vector_themes.ibge import IBGE_CREN_WFS
from geosuite.exceptions import ConfigurationError


def test_vector_catalog_by_key() -> None:
    assert list(VECTOR_THEMES) == ["soils", "geomorphology", "vegetation", "biomes", "hydrography"]
    assert get_vector_theme("hydrography") is HYDROGRAPHY
    with pytest.raises(ConfigurationError, match="Unknown vector theme 'rios'; available: soils"):
        get_vector_theme("rios")


@pytest.mark.parametrize("theme", list(VECTOR_THEMES.values()), ids=list(VECTOR_THEMES))
def test_vector_themes_are_complete(theme: VectorTheme | DrainageTheme) -> None:
    assert theme.title[0].isupper()
    assert theme.notes
    assert set(theme.file_suffix[1]) <= set("abcdefghijklmnopqrstuvwxyz_")
    if isinstance(theme, VectorTheme):
        assert theme.layer.service is ServiceKind.WFS
        assert theme.layer.name.startswith("CREN:")
        assert theme.source.uri.startswith(f"{IBGE_CREN_WFS}?service=WFS&typeNames=")
        assert theme.scale == 250_000
