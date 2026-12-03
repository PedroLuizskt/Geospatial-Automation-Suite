"""Legal Amazon boundary derived from state boundaries (LC 124/2007, art. 2).

The Legal Amazon is the whole of Acre, Amapá, Amazonas, Mato Grosso, Pará,
Rondônia, Roraima and Tocantins, plus the part of Maranhão west of the 44th
meridian west. Deriving it from the official state meshes replaces the
``Limites_Amazonia_Legal_*.shp`` file that v1 read from disk, and keeps the
limit consistent with whatever mesh year the state boundaries come from.

The functions take plain geometries keyed by UF acronym, so they stay pure:
fetching the states is the caller's job. :func:`legal_amazon_share` answers the
question the Forest Code asks of any area: how much of it lies in the Legal Amazon.
"""

from __future__ import annotations

from collections.abc import Mapping

import shapely
from shapely.geometry import box
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, CRSLike
from geosuite.core.forest_code import (
    LEGAL_AMAZON_FULL_STATES,
    LEGAL_AMAZON_MA_MERIDIAN_DEG,
    LEGAL_AMAZON_PARTIAL_STATE,
)
from geosuite.core.geometry import Polygonal, area_m2, to_polygonal, transform_geometry
from geosuite.exceptions import GeometryError, LegalRuleError

LEGAL_AMAZON_STATES: frozenset[str] = LEGAL_AMAZON_FULL_STATES | {LEGAL_AMAZON_PARTIAL_STATE}
"""Every UF with territory in the Legal Amazon (the eight full states and MA)."""

_WORLD_MIN_LAT = -90.0
_WORLD_MAX_LAT = 90.0
_WORLD_MIN_LON = -180.0


def west_of_meridian(geometry: Polygonal, meridian_deg: float) -> Polygonal:
    """Return the part of a geographic (lon/lat) geometry west of a meridian.

    Args:
        geometry: Polygon or MultiPolygon in degrees of longitude and latitude.
        meridian_deg: Longitude of the cut, negative west of Greenwich.

    Returns:
        The part with longitude at or below ``meridian_deg``.

    Raises:
        GeometryError: If nothing of ``geometry`` lies west of the meridian.
    """
    half_plane = box(_WORLD_MIN_LON, _WORLD_MIN_LAT, meridian_deg, _WORLD_MAX_LAT)
    return to_polygonal(shapely.intersection(geometry, half_plane))


def legal_amazon_geometry(states: Mapping[str, Polygonal]) -> Polygonal:
    """Assemble the Legal Amazon from the boundaries of its nine states.

    Args:
        states: Geographic (lon/lat, SIRGAS 2000) boundary of each state, keyed by
            UF acronym. Extra states are ignored.

    Returns:
        The union of the eight full states and Maranhão west of 44°W.

    Raises:
        LegalRuleError: If a required state is missing.

    Examples:
        >>> from shapely.geometry import box
        >>> states = {uf: box(-60, -10, -50, 0) for uf in LEGAL_AMAZON_FULL_STATES}
        >>> states["MA"] = box(-46, -6, -42, -2)
        >>> legal_amazon_geometry(states).bounds
        (-60.0, -10.0, -44.0, 0.0)
    """
    missing = sorted(LEGAL_AMAZON_STATES - states.keys())
    if missing:
        raise LegalRuleError(
            f"The Legal Amazon needs the boundaries of {', '.join(missing)} (LC 124/2007, art. 2)"
        )
    parts = [states[uf] for uf in sorted(LEGAL_AMAZON_FULL_STATES)]
    parts.append(west_of_meridian(states[LEGAL_AMAZON_PARTIAL_STATE], LEGAL_AMAZON_MA_MERIDIAN_DEG))
    return to_polygonal(shapely.union_all(parts))


def legal_amazon_share(
    uf: str, geometry: BaseGeometry, crs: CRSLike = SIRGAS2000_GEOGRAPHIC
) -> float:
    """Return the fraction of an area, located in state ``uf``, inside the Legal Amazon.

    The eight full states give 1, states outside give 0, and in Maranhão the
    answer is the area share west of 44°W, measured on the ellipsoid.

    Args:
        uf: Acronym of the state that contains ``geometry``.
        geometry: Area to classify (a municipality, a property...).
        crs: CRS of ``geometry``.

    Returns:
        A number from 0 to 1.

    Examples:
        >>> from shapely.geometry import box
        >>> round(legal_amazon_share("MA", box(-45, -5, -43, -4)), 3)
        0.5
    """
    if uf in LEGAL_AMAZON_FULL_STATES:
        return 1.0
    if uf != LEGAL_AMAZON_PARTIAL_STATE:
        return 0.0
    lonlat = to_polygonal(transform_geometry(geometry, crs, SIRGAS2000_GEOGRAPHIC))
    try:
        west = west_of_meridian(lonlat, LEGAL_AMAZON_MA_MERIDIAN_DEG)
    except GeometryError:
        return 0.0
    share = area_m2(west, SIRGAS2000_GEOGRAPHIC) / area_m2(lonlat, SIRGAS2000_GEOGRAPHIC)
    return min(share, 1.0)
