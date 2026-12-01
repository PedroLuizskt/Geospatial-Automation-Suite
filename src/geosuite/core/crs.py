"""Coordinate reference systems used across ``geosuite`` and how to pick one.

Three roles, three choices:

* **Storage and exchange:** SIRGAS 2000 geographic (EPSG:4674), Brazil's
  official datum and the CRS of IBGE and SICAR data.
* **Areas:** an equal-area projection. Large units use SIRGAS 2000 / Brazil
  Albers (EPSG:10857), with the parameters IBGE uses for official areas.
* **Distances and buffers** (e.g. riparian APP widths): SIRGAS 2000 / UTM in
  the zone of the area, when the area fits in about one zone; otherwise Albers.

Web Mercator (EPSG:3857) is only ever a display CRS for basemap tiles.
"""

from __future__ import annotations

import math
from typing import Final, Literal, NamedTuple

from pyproj import CRS
from pyproj.exceptions import CRSError as ProjCRSError

from geosuite.exceptions import CRSError

type CRSLike = CRS | str | int
"""What :func:`normalize_crs` accepts: a ``pyproj.CRS``, ``"AUTHORITY:CODE"`` or an EPSG code."""

SIRGAS2000_GEOGRAPHIC: Final = "EPSG:4674"
WGS84_GEOGRAPHIC: Final = "EPSG:4326"
WEB_MERCATOR: Final = "EPSG:3857"
BRAZIL_ALBERS: Final = "EPSG:10857"
"""SIRGAS 2000 / Brazil Albers: lat_0=-12, lon_0=-54, standard parallels -2 and -22."""

UTM_ZONE_WIDTH_DEG: Final = 6.0
UTM_MIN_LAT_DEG: Final = -80.0
UTM_MAX_LAT_DEG: Final = 84.0
MAX_LON_DEG: Final = 180.0
UTM_ZONE_COUNT: Final = 60
MAX_UTM_SPAN_DEG: Final = 7.0
"""Widest longitude span (one zone plus a margin) still handled in UTM."""


class UTMZone(NamedTuple):
    """A UTM zone number (1-60) and hemisphere."""

    number: int
    hemisphere: Literal["N", "S"]

    def __str__(self) -> str:
        """Render as e.g. ``23S``."""
        return f"{self.number}{self.hemisphere}"


def _sirgas_utm_codes() -> dict[UTMZone, int]:
    """EPSG codes of SIRGAS 2000 / UTM, as defined in the EPSG registry.

    South zones 17S-25S are 31977-31985; north zones 17N-22N are 31971-31976.
    The table is checked against the PROJ database by the unit tests.
    """
    south = {UTMZone(zone, "S"): 31960 + zone for zone in range(17, 26)}
    north = {UTMZone(zone, "N"): 31954 + zone for zone in range(17, 23)}
    return south | north


SIRGAS2000_UTM_EPSG: Final[dict[UTMZone, int]] = _sirgas_utm_codes()


def normalize_crs(crs: CRSLike) -> CRS:
    """Parse any CRS description into a :class:`pyproj.CRS`.

    Args:
        crs: A ``pyproj.CRS``, an authority string such as ``"EPSG:4674"``, a WKT
            or PROJ string, or a bare EPSG integer.

    Returns:
        The parsed CRS.

    Raises:
        CRSError: If PROJ cannot parse the description.
    """
    if isinstance(crs, CRS):
        return crs
    try:
        return CRS.from_user_input(crs)
    except ProjCRSError as exc:
        raise CRSError(f"Invalid CRS {crs!r}: {exc}") from exc


def crs_label(crs: CRSLike) -> str:
    """Return ``AUTHORITY:CODE`` when the CRS has one, else its name."""
    parsed = normalize_crs(crs)
    authority = parsed.to_authority()
    return f"{authority[0]}:{authority[1]}" if authority else parsed.name


def utm_zone(lon: float, lat: float) -> UTMZone:
    """Return the standard UTM zone of a point (no Norway or Svalbard exceptions).

    Args:
        lon: Longitude in degrees, in [-180, 180].
        lat: Latitude in degrees, in [-80, 84].

    Returns:
        The zone number and hemisphere.

    Raises:
        CRSError: If the coordinates are outside the UTM domain.
    """
    if not (-MAX_LON_DEG <= lon <= MAX_LON_DEG and UTM_MIN_LAT_DEG <= lat <= UTM_MAX_LAT_DEG):
        raise CRSError(f"Point ({lon}, {lat}) is outside the UTM domain")
    number = min(math.floor((lon + MAX_LON_DEG) / UTM_ZONE_WIDTH_DEG) + 1, UTM_ZONE_COUNT)
    return UTMZone(number, "N" if lat >= 0 else "S")


def sirgas2000_utm(lon: float, lat: float) -> CRS:
    """Return the SIRGAS 2000 / UTM CRS of the zone containing a point.

    Args:
        lon: Longitude in degrees (SIRGAS 2000).
        lat: Latitude in degrees (SIRGAS 2000).

    Returns:
        The projected CRS, e.g. EPSG:31983 for most of Minas Gerais.

    Raises:
        CRSError: If EPSG defines no SIRGAS 2000 / UTM CRS for that zone.
    """
    zone = utm_zone(lon, lat)
    try:
        return CRS.from_epsg(SIRGAS2000_UTM_EPSG[zone])
    except KeyError:
        raise CRSError(f"EPSG has no SIRGAS 2000 / UTM CRS for zone {zone}") from None


def select_metric_crs(bounds: tuple[float, float, float, float]) -> CRS:
    """Pick the projected CRS for distance-based work on an area.

    Args:
        bounds: ``(min_lon, min_lat, max_lon, max_lat)`` in SIRGAS 2000 degrees.

    Returns:
        SIRGAS 2000 / UTM of the center when the area spans at most
        ``MAX_UTM_SPAN_DEG`` of longitude and EPSG defines that zone; otherwise
        SIRGAS 2000 / Brazil Albers.

    Raises:
        CRSError: If the bounds are inverted.
    """
    min_lon, min_lat, max_lon, max_lat = bounds
    if min_lon > max_lon or min_lat > max_lat:
        raise CRSError(f"Inverted bounds: {bounds}")
    if max_lon - min_lon <= MAX_UTM_SPAN_DEG:
        try:
            return sirgas2000_utm((min_lon + max_lon) / 2.0, (min_lat + max_lat) / 2.0)
        except CRSError:
            pass
    return CRS.from_user_input(BRAZIL_ALBERS)
