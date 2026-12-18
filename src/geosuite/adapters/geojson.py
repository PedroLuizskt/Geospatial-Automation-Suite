"""GeoJSON pages of feature services: validation, compression and parsing.

Both the GeoServer WFS and the ArcGIS REST servers answer with a GeoJSON
FeatureCollection, but report errors differently, and not always with an HTTP
error status: GeoServer may send an OGC ``ExceptionReport`` (XML) with status
200, ArcGIS a JSON ``{"error": ...}``. :func:`checked_page` rejects both
before a page reaches the cache, so a failure is never stored as data.

Pages are cached gzip-compressed (GeoJSON shrinks five to ten times): a state
at 1:250,000 is hundreds of megabytes of text.
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterable
from typing import Any, Final

from shapely.errors import ShapelyError
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from geosuite.domain.features import Feature
from geosuite.exceptions import DataSourceError

MAX_ERROR_CHARS: Final = 300
_OGC_TEXT: Final = re.compile(rb"<(?:\w+:)?(?:ExceptionText|ServiceException)[^>]*>(.*?)</", re.S)


def compress(data: bytes) -> bytes:
    """Gzip ``data`` reproducibly (no timestamp), for the cache."""
    return gzip.compress(data, compresslevel=6, mtime=0)


def decompress(data: bytes) -> bytes:
    """Inverse of :func:`compress`."""
    return gzip.decompress(data)


def _ogc_message(data: bytes) -> str:
    found = _OGC_TEXT.search(data)
    text = found.group(1) if found else data
    return " ".join(text.decode("utf-8", "replace").split())[:MAX_ERROR_CHARS]


def checked_page(data: bytes, what: str) -> dict[str, Any]:
    """Decode a GeoJSON page, raising on service errors and malformed answers.

    Args:
        data: Response body.
        what: Description of the request, for error messages.

    Returns:
        The decoded FeatureCollection.

    Raises:
        DataSourceError: For an OGC exception, an ArcGIS error or a body that
            is not a FeatureCollection.
    """
    if data.lstrip().startswith(b"<"):
        raise DataSourceError(f"{what}: the service answered an error: {_ogc_message(data)}")
    try:
        payload = json.loads(data)
    except ValueError as exc:
        raise DataSourceError(f"{what}: the answer is not JSON ({exc})") from exc
    if not isinstance(payload, dict):
        raise DataSourceError(f"{what}: expected a JSON object, got {type(payload).__name__}")
    error = payload.get("error")
    if error is not None:
        message = error.get("message") if isinstance(error, dict) else error
        details = error.get("details") if isinstance(error, dict) else None
        extra = f" ({'; '.join(map(str, details))})" if details else ""
        raise DataSourceError(f"{what}: the service answered an error: {message}{extra}")
    return payload


def checked_collection(data: bytes, what: str) -> dict[str, Any]:
    """Like :func:`checked_page`, also requiring a ``features`` list."""
    payload = checked_page(data, what)
    if payload.get("type") != "FeatureCollection" or not isinstance(payload.get("features"), list):
        raise DataSourceError(f"{what}: the answer is not a GeoJSON FeatureCollection")
    return payload


def _geometry(raw: Any) -> BaseGeometry | None:
    if not isinstance(raw, dict) or not raw.get("coordinates"):
        return None
    try:
        geometry = shape(raw)
    except (ShapelyError, ValueError, TypeError, AttributeError):
        return None
    return None if geometry.is_empty else geometry


def to_features(
    raw_features: Iterable[Any], fields: Iterable[str], seen: set[object] | None = None
) -> list[Feature]:
    """Features of a GeoJSON page with the attributes in ``fields``.

    Features without a geometry are dropped; so are those whose ``id`` is in
    ``seen`` (pages may overlap), and new ids are added to it.

    Example:
        >>> page = [
        ...     {
        ...         "type": "Feature",
        ...         "id": "x.1",
        ...         "properties": {"legenda": "Latossolo", "area_km": 9.5},
        ...         "geometry": {"type": "Point", "coordinates": [-43, -21]},
        ...     }
        ... ]
        >>> [f.text("legenda") for f in to_features(page, ["legenda"])]
        ['Latossolo']
    """
    names = tuple(fields)
    found: list[Feature] = []
    for raw in raw_features:
        if not isinstance(raw, dict):
            continue
        identifier = raw.get("id")
        if seen is not None and identifier is not None:
            if identifier in seen:
                continue
            seen.add(identifier)
        geometry = _geometry(raw.get("geometry"))
        if geometry is None:
            continue
        properties = raw.get("properties") or {}
        found.append(Feature(geometry, {name: properties.get(name) for name in names}))
    return found
