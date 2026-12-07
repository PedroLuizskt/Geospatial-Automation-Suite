"""The versioned catalog of classified datasets that analyses can read.

Each entry pins a publisher edition to one Earth Engine asset (see
:mod:`geosuite.domain.datasets`). Reports name the edition they used in the
stamp and in the JSON summary, so a number can always be traced back to the
exact collection, even after a newer one becomes the default.

Example:
    >>> from geosuite.domain.catalog import DEFAULT_LAND_COVER, land_cover_dataset
    >>> land_cover_dataset(DEFAULT_LAND_COVER).edition
    'Coleção 11'
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from geosuite.domain.datasets import ClassificationDataset
from geosuite.domain.mapbiomas import LULC_C11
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
