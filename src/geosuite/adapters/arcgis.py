"""ArcGIS REST client for map and feature service layers (the ANA SNIRH servers).

Features are read with the layer's ``query`` operation:

* an envelope (``geometryType=esriGeometryEnvelope``) in SIRGAS 2000
  (``inSR=4674``), answered in the same CRS (``outSR=4674``) as GeoJSON;
* ``resultOffset`` and ``resultRecordCount`` for paging, ordered by
  ``orderByFields`` so pages do not overlap, while the server says
  ``exceededTransferLimit``;
* ``maxAllowableOffset`` when the layer asks for lines generalized on the
  server (the 50k drainage network of a state).
"""

from __future__ import annotations

from typing import Any, Final

from geosuite.adapters.geojson import checked_collection, compress, decompress, to_features
from geosuite.adapters.http import HttpGetter
from geosuite.core.geometry import Polygonal
from geosuite.domain.features import Feature, FeatureLayer, request_box
from geosuite.log import get_logger
from geosuite.ports import Cache, CacheKey, CachePolicy

log = get_logger(__name__)

SIRGAS2000_WKID: Final = 4674
CACHE_VERSION: Final = "1"
MAX_PAGES: Final = 10_000
"""Guard against a server that never stops saying there is more."""


def _exceeded(payload: dict[str, Any]) -> bool:
    properties = payload.get("properties")
    nested = properties.get("exceededTransferLimit") if isinstance(properties, dict) else None
    return bool(payload.get("exceededTransferLimit") or nested)


class ArcGisClient:
    """Features of ArcGIS REST layers, page by page, through the cache."""

    def __init__(
        self, http: HttpGetter, cache: Cache, *, policy: CachePolicy = CachePolicy.DEFAULT
    ) -> None:
        """Prepare the client.

        Args:
            http: Client used for downloads.
            cache: Stores each page, compressed.
            policy: Cache behaviour (default, refresh or offline).
        """
        self._http = http
        self._cache = cache
        self._policy = policy

    def params(self, layer: FeatureLayer, box: str, offset: int) -> dict[str, str | int | float]:
        """Query parameters of one page of features."""
        params: dict[str, str | int | float] = {
            "where": "1=1",
            "geometry": box,
            "geometryType": "esriGeometryEnvelope",
            "inSR": SIRGAS2000_WKID,
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": ",".join(layer.fields),
            "outSR": SIRGAS2000_WKID,
            "returnGeometry": "true",
            "resultOffset": offset,
            "resultRecordCount": layer.page_size,
            "f": "geojson",
        }
        if layer.order_by is not None:
            params["orderByFields"] = layer.order_by
        if layer.max_offset_deg is not None:
            params["maxAllowableOffset"] = layer.max_offset_deg
        return params

    def _fetch(
        self, layer: FeatureLayer, params: dict[str, str | int | float], what: str
    ) -> dict[str, Any]:
        key = CacheKey(
            f"arcgis/{layer.slug}",
            {"url": layer.url, **params},
            version=CACHE_VERSION,
            suffix=".gz",
        )

        def load() -> bytes:
            data = self._http.get_bytes(f"{layer.url}/query", params=params)
            checked_collection(data, what)
            return compress(data)

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        return checked_collection(decompress(payload.data), what)

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        """Every feature of ``layer`` that meets the bounding box of ``region``.

        Raises:
            DataSourceError: If a page cannot be read.
        """
        box = ",".join(f"{value:.4f}" for value in request_box(region.bounds))
        where = label or "region"
        seen: set[object] = set()
        found: list[Feature] = []
        offset, page = 0, 0
        while page < MAX_PAGES:
            page += 1
            what = f"ANA {layer.name} of {where} [page {page}]"
            payload = self._fetch(layer, self.params(layer, box, offset), what)
            features = payload["features"]
            found += to_features(features, layer.fields, seen)
            if not features or not _exceeded(payload):
                break
            offset += layer.page_size
        if page > 1:
            log.info(
                "ANA: %s of %s read in %d pages (%d features)", layer.name, where, page, len(found)
            )
        return tuple(found)
