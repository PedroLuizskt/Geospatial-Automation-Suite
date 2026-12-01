"""Automated geospatial characterization of Brazilian territorial units.

``geosuite`` builds technical dossiers (maps, area tables and provenance) for
regions, states, municipalities and CAR rural properties, pulling data from
public APIs and Google Earth Engine instead of manually downloaded files.
"""

import logging
from importlib.metadata import PackageNotFoundError, version

DISTRIBUTION_NAME = "geospatial-automation-suite"

try:
    __version__ = version(DISTRIBUTION_NAME)
except PackageNotFoundError:  # pragma: no cover - only when running from a raw checkout
    __version__ = "0.0.0+unknown"

# Library convention: emit nothing unless the application configures logging.
logging.getLogger("geosuite").addHandler(logging.NullHandler())

__all__ = ["DISTRIBUTION_NAME", "__version__"]
