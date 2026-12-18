"""The versioned catalog of the datasets and themes that analyses can read.

Each land cover entry pins a publisher edition to one Earth Engine asset (see
:mod:`geosuite.domain.datasets`); each raster theme pins its data source and
recipes (see :mod:`geosuite.domain.themes`); each vector theme pins the
feature service layer it reads (see :mod:`geosuite.domain.vector_themes`).
Reports name the edition they used in the stamp and in the JSON summary, so a
number can always be traced back to the exact collection, even after a newer
one becomes the default.

Example:
    >>> from geosuite.domain.catalog import DEFAULT_LAND_COVER, land_cover_dataset
    >>> land_cover_dataset(DEFAULT_LAND_COVER).edition
    'Coleção 11'
    >>> get_theme("slope").source.dataset
    'NASADEM Merged DEM Global 1 arc second'
    >>> get_vector_theme("soils").layer.name
    'CREN:PD_ORDEM'
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from geosuite.domain.datasets import ClassificationDataset
from geosuite.domain.mapbiomas import LULC_C11
from geosuite.domain.themes.base import Theme
from geosuite.domain.themes.climate import PRECIPITATION, SURFACE_TEMPERATURE
from geosuite.domain.themes.forest import FOREST_TYPE, TREE_PROXIMATE_PEOPLE
from geosuite.domain.themes.soil import SOIL_CARBON, SOIL_TEXTURE
from geosuite.domain.themes.terrain import SLOPE
from geosuite.domain.themes.vegetation import EVI, NDVI
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import HYDROGRAPHY, DrainageTheme
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.domain.vector_themes.vegetation import BIOMES, VEGETATION
from geosuite.exceptions import ConfigurationError

LAND_COVER: Final = MappingProxyType({LULC_C11.key: LULC_C11})
"""Land use and land cover editions, by key."""

DEFAULT_LAND_COVER: Final = LULC_C11.key
"""Edition used when none is asked for: the latest collection."""


def land_cover_dataset(key: str = DEFAULT_LAND_COVER) -> ClassificationDataset:
    """Return the land cover edition registered under ``key``.

    Raises:
        ConfigurationError: If no edition has that key; the message lists the keys.
    """
    try:
        return LAND_COVER[key]
    except KeyError:
        known = ", ".join(sorted(LAND_COVER))
        raise ConfigurationError(
            f"Unknown land cover dataset {key!r}; available: {known}"
        ) from None


THEMES: Final = MappingProxyType(
    {
        theme.key: theme
        for theme in (
            SLOPE,
            SOIL_TEXTURE,
            SOIL_CARBON,
            PRECIPITATION,
            SURFACE_TEMPERATURE,
            NDVI,
            EVI,
            FOREST_TYPE,
            TREE_PROXIMATE_PEOPLE,
        )
    }
)
"""Raster themes measured on Earth Engine, by key (also their ``geosuite report`` name)."""


def get_theme(key: str) -> Theme:
    """Return the raster theme registered under ``key``.

    Raises:
        ConfigurationError: If no theme has that key; the message lists the keys.
    """
    try:
        return THEMES[key]
    except KeyError:
        known = ", ".join(THEMES)
        raise ConfigurationError(f"Unknown theme {key!r}; available: {known}") from None


VECTOR_THEMES: Final[MappingProxyType[str, VectorTheme | DrainageTheme]] = MappingProxyType(
    {theme.key: theme for theme in (SOILS, GEOMORPHOLOGY, VEGETATION, BIOMES, HYDROGRAPHY)}
)
"""Vector themes read from feature services, by key (also their ``geosuite report`` name)."""


def get_vector_theme(key: str) -> VectorTheme | DrainageTheme:
    """Return the vector theme registered under ``key``.

    Raises:
        ConfigurationError: If no theme has that key; the message lists the keys.
    """
    try:
        return VECTOR_THEMES[key]
    except KeyError:
        known = ", ".join(VECTOR_THEMES)
        raise ConfigurationError(f"Unknown vector theme {key!r}; available: {known}") from None
