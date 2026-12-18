"""WFS 2.0 client for GeoServer (the IBGE ``geoservicos`` server), paged and cached.

Each request is a ``GetFeature`` for one layer, with:

* ``bbox=minx,miny,maxx,maxy,EPSG:4674``: GeoServer reads the short CRS form
  in x/y (longitude, latitude) order, which the probe of the IBGE server
  confirmed against the URN form;
* ``srsName=EPSG:4674`` and ``outputFormat=application/json``: GeoJSON in
  SIRGAS 2000 longitude/latitude;
* ``propertyName``: only the attributes the theme needs, plus the geometry;
* ``count`` and ``startIndex``: one page at a time, until ``numberMatched``.

Layers flagged :attr:`~geosuite.domain.features.FeatureLayer.whole` (the
biomes: six polygons for the country) are read without a box, once, and the
same pages serve every unit. Pages are cached compressed and never expire,
since a published edition does not change (``--refresh`` reads them again).
"""

from __future__ import annotations

import math
from typing import Any, Final

from geosuite.adapters.geojson import checked_collection, compress, decompress, to_features
from geosuite.adapters.http import HttpGetter
from geosuite.core.geometry import Polygonal
from geosuite.domain.features import Feature, FeatureLayer, request_box
from geosuite.log import get_logger
from geosuite.ports import Cache, CacheKey, CachePolicy

log = get_logger(__name__)

WFS_VERSION: Final = "2.0.0"
CRS: Final = "EPSG:4674"
CACHE_VERSION: Final = "1"


def _matched(payload: dict[str, Any]) -> int | None:
    value = payload.get("numberMatched", payload.get("totalFeatures"))
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class WfsClient:
    """Features of WFS layers, page by page, through the cache."""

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

    def params(self, layer: FeatureLayer, box: str | None, start: int) -> dict[str, str | int]:
        """Query parameters of one ``GetFeature`` page."""
        params: dict[str, str | int] = {
            "service": "WFS",
            "version": WFS_VERSION,
            "request": "GetFeature",
            "typeNames": layer.name,
            "outputFormat": "application/json",
            "srsName": CRS,
            "propertyName": ",".join((*layer.fields, layer.geometry_field)),
            "count": layer.page_size,
            "startIndex": start,
        }
        if box is not None:
            params["bbox"] = f"{box},{CRS}"
        if layer.order_by is not None:
            params["sortBy"] = layer.order_by
        return params

    def _page(self, layer: FeatureLayer, box: str | None, start: int, what: str) -> dict[str, Any]:
        params = self.params(layer, box, start)
        key = CacheKey(
            f"wfs/{layer.slug}",
            {
                "url": layer.url,
                "layer": layer.name,
                "box": box or "all",
                "start": start,
                "count": layer.page_size,
                "fields": ",".join(layer.fields),
                "sort": layer.order_by,
            },
            version=CACHE_VERSION,
            suffix=".gz",
        )

        def load() -> bytes:
            data = self._http.get_bytes(layer.url, params=params)
            checked_collection(data, what)
            return compress(data)

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        return checked_collection(decompress(payload.data), what)

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        """Every feature of ``layer`` in the bounding box of ``region``.

        Raises:
            DataSourceError: If a page cannot be read.
        """
        box = None if layer.whole else ",".join(f"{v:.4f}" for v in request_box(region.bounds))
        where = "Brasil" if layer.whole else (label or "region")
        seen: set[object] = set()
        first = self._page(layer, box, 0, f"IBGE WFS {layer.name} of {where} [page 1]")
        matched = _matched(first)
        found = to_features(first["features"], layer.fields, seen)
        pages = math.ceil(matched / layer.page_size) if matched is not None else None
        if pages is not None and pages > 1:
            log.info(
                "IBGE WFS: %s of %s has %d feature(s), read in %d pages",
                layer.name,
                where,
                matched,
                pages,
            )
        returned = len(first["features"])
        start = returned
        number = 1
        while returned >= layer.page_size and (matched is None or start < matched):
            number += 1
            total = f"/{pages}" if pages is not None else ""
            page = self._page(
                layer, box, start, f"IBGE WFS {layer.name} of {where} [page {number}{total}]"
            )
            returned = len(page["features"])
            found += to_features(page["features"], layer.fields, seen)
            start += returned
        return tuple(found)
