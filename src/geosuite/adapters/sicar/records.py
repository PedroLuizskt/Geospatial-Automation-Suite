"""What the SICAR adapters share: cached GeoJSON pages, geometries and registry records.

The web services answer GeoJSON FeatureCollections (an OGC exception, even
with status 200, is an error and is never cached). Pages are stored gzipped in
the cache with the regular lifetime, because the registry changes every day.
Perimeters become :class:`~geosuite.domain.car.CarProperty` records here, one
per CAR code: a code read twice (pages of a copy, history) is kept once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from shapely.errors import ShapelyError
from shapely.geometry import shape

from geosuite.adapters.geojson import checked_collection, compress, decompress
from geosuite.adapters.http import HttpGetter, QueryParams
from geosuite.core.geometry import Polygonal, to_polygonal
from geosuite.domain.car import CarProperty
from geosuite.exceptions import GeometryError
from geosuite.ports import Cache, CacheKey, CachePolicy

SICAR_PUBLISHER: Final = "SICAR - Serviço Florestal Brasileiro"
CACHE_VERSION: Final = "1"
CRS: Final = "EPSG:4674"


def cql_literal(value: str) -> str:
    """``value`` as a CQL string literal (single quotes doubled).

    Example:
        >>> cql_literal("MG-3121605-0C5F"), cql_literal("d'Oeste")
        ("'MG-3121605-0C5F'", "'d''Oeste'")
    """
    return "'" + value.replace("'", "''") + "'"


def polygonal(raw: object) -> Polygonal | None:
    """A GeoJSON polygon or multipolygon, repaired; ``None`` when missing or unreadable."""
    if not isinstance(raw, dict) or not raw.get("coordinates"):
        return None
    try:
        return to_polygonal(shape(raw))
    except (ShapelyError, GeometryError, ValueError, TypeError, AttributeError):
        return None


@dataclass(frozen=True, slots=True)
class Page:
    """A GeoJSON page from the cache: its features and when it was downloaded."""

    features: list[Any]
    stored_at: datetime
    matched: int | None


def _matched(payload: Mapping[str, Any]) -> int | None:
    value = payload.get("numberMatched", payload.get("totalFeatures"))
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class PageReader:
    """Downloads GeoJSON pages of one service through the cache."""

    def __init__(
        self,
        http: HttpGetter,
        cache: Cache,
        *,
        namespace: str,
        policy: CachePolicy = CachePolicy.DEFAULT,
    ) -> None:
        """Keep the HTTP client, the cache and the folder of the pages in the cache."""
        self._http = http
        self._cache = cache
        self._namespace = namespace
        self._policy = policy

    def page(self, url: str, params: QueryParams, what: str) -> Page:
        """One page: from the cache, or downloaded, checked and stored.

        Raises:
            DataSourceError: If the request fails or the answer is not a FeatureCollection.
        """
        key = CacheKey(
            self._namespace,
            {"url": url, **{name: str(value) for name, value in params.items()}},
            version=CACHE_VERSION,
            suffix=".gz",
        )

        def load() -> bytes:
            data = self._http.get_bytes(url, params=params)
            checked_collection(data, what)
            return compress(data)

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        collection = checked_collection(decompress(payload.data), what)
        return Page(collection["features"], payload.stored_at, _matched(collection))


def unique_properties(
    records: Iterable[CarProperty | None], what: str
) -> tuple[tuple[CarProperty, ...], tuple[str, ...]]:
    """Records with one entry per CAR code (the first one read), and the warnings.

    ``None`` stands for a feature without a readable geometry or CAR code.
    """
    kept: dict[str, CarProperty] = {}
    repeated = unreadable = 0
    for record in records:
        if record is None:
            unreadable += 1
        elif record.code in kept:
            repeated += 1
        else:
            kept[record.code] = record
    warnings: list[str] = []
    if repeated:
        warnings.append(f"{what}: {repeated} repeated CAR code(s) kept once")
    if unreadable:
        warnings.append(
            f"{what}: {unreadable} feature(s) without a readable geometry or code left out"
        )
    return tuple(kept.values()), tuple(warnings)


type RecordOf = Callable[[Mapping[str, Any], Polygonal], CarProperty]
"""Builds a record from the attributes of a feature and its geometry."""


def records_of(features: Iterable[Any], record: RecordOf) -> list[CarProperty | None]:
    """A record per GeoJSON feature, ``None`` for those without a geometry or a code."""
    found: list[CarProperty | None] = []
    for raw in features:
        if not isinstance(raw, dict):
            found.append(None)
            continue
        geometry = polygonal(raw.get("geometry"))
        properties = raw.get("properties") or {}
        code = properties.get("cod_imovel")
        if geometry is None or not isinstance(code, str) or not code.strip():
            found.append(None)
            continue
        found.append(record(properties, geometry))
    return found
