""":class:`~geosuite.ports.FeatureService` over the WFS and ArcGIS REST clients.

The layer says which protocol it speaks (:class:`~geosuite.domain.features.ServiceKind`);
this adapter sends each request to the matching client, which share one
cache and one HTTP client.

Example:
    >>> from geosuite.adapters.cache import DiskCache  # doctest: +SKIP
    >>> from geosuite.adapters.http import HttpClient  # doctest: +SKIP
    >>> from geosuite.domain.vector_themes.soils import SOILS  # doctest: +SKIP
    >>> with HttpClient() as http:  # doctest: +SKIP
    ...     service = FeatureClient(http, DiskCache(Path("cache"), ttl=None))
    ...     service.features(SOILS.layer, aoi.geometry, label=aoi.label)
"""

from __future__ import annotations

from geosuite.adapters.arcgis import ArcGisClient
from geosuite.adapters.http import HttpGetter
from geosuite.adapters.wfs import WfsClient
from geosuite.core.geometry import Polygonal
from geosuite.domain.features import Feature, FeatureLayer, ServiceKind
from geosuite.ports import Cache, CachePolicy


class FeatureClient:
    """Features of WFS and ArcGIS REST layers, by the layer's protocol."""

    def __init__(
        self, http: HttpGetter, cache: Cache, *, policy: CachePolicy = CachePolicy.DEFAULT
    ) -> None:
        """Share ``http`` and ``cache`` between both clients.

        Args:
            http: Client used for downloads.
            cache: Stores each page, compressed.
            policy: Cache behaviour (default, refresh or offline).
        """
        self.wfs = WfsClient(http, cache, policy=policy)
        self.arcgis = ArcGisClient(http, cache, policy=policy)

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        """Features of ``layer`` around ``region`` (see :class:`~geosuite.ports.FeatureService`)."""
        if layer.service is ServiceKind.WFS:
            return self.wfs.features(layer, region, label=label)
        return self.arcgis.features(layer, region, label=label)
