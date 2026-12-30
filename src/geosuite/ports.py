"""Ports: the interfaces the application depends on (hexagonal architecture).

Adapters in :mod:`geosuite.adapters` implement these protocols; workflows and
analyses receive them as constructor arguments. Tests therefore pass small fakes,
and no analysis ever imports an HTTP client, a cache directory or Earth Engine.

The cache vocabulary (:class:`CacheKey`, :class:`CachePolicy`,
:class:`CachedPayload`) lives here too, because adapters of different services
share one cache and must agree on what a key is.

:class:`EarthEngineGateway` is the only way analyses reach Google Earth Engine.
Land cover asks for areas per class and per transition of a classified asset;
the other themes describe the image they need as a recipe
(:mod:`geosuite.domain.layers`) and ask for areas per value, sums per band,
pixels for a map or the satellite scenes of each month. Every answer is plain
Python and NumPy.

:class:`FeatureService` is how vector themes read web feature services (the
IBGE GeoServer, the ANA ArcGIS servers): the features of a layer around a
region.

The CAR reports read the registry through :class:`CarRepository` (perimeters
of a property or of every property of a municipality) and
:class:`CarThemeSource` (the themes declared in a property); the zip of one
property only answers :class:`CarPropertySource`, the first half of the
repository.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from geosuite.core.geometry import Polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarRead, CarThemes
from geosuite.domain.features import Feature, FeatureLayer
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.layers import Layer
from geosuite.domain.statistics import BandIntegral, SceneCount
from geosuite.domain.territory import Municipality, Region, State

type CacheParam = str | int | float | bool | None
type BoundaryUnit = Region | State | Municipality

_NAMESPACE: Final = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")
_SUFFIX: Final = re.compile(r"^\.[a-z0-9]+$")


class CachePolicy(StrEnum):
    """How a cached read behaves; one policy per run, chosen by the CLI flags.

    Attributes:
        DEFAULT: Use a fresh entry; download when it is missing or expired. If
            the download fails and an expired copy exists, use the copy.
        REFRESH: Always download and overwrite the entry (``--refresh``).
        OFFLINE: Never download; use any entry, expired or not (``--offline``).
    """

    DEFAULT = "default"
    REFRESH = "refresh"
    OFFLINE = "offline"


@dataclass(frozen=True, slots=True)
class CacheKey:
    """Identity of one cached payload: the request that produced it, not its bytes.

    Two keys with the same namespace, parameters and version address the same
    file, whatever the order of the parameters.

    Attributes:
        namespace: Source of the data, as slash-separated lowercase tokens,
            e.g. ``"ibge/malhas"``. It becomes the folder inside the cache.
        params: Request parameters (JSON scalars only).
        version: Bumped when the meaning of the stored bytes changes.
        suffix: File extension of the payload, e.g. ``".geojson"``.
    """

    namespace: str
    params: Mapping[str, CacheParam] = field(default_factory=dict)
    version: str = "1"
    suffix: str = ".bin"

    def __post_init__(self) -> None:
        """Validate the namespace and suffix, which become path components."""
        if not _NAMESPACE.fullmatch(self.namespace):
            raise ValueError(
                f"Invalid cache namespace {self.namespace!r}: use lowercase tokens "
                "separated by '/' (letters, digits, '-' and '_')"
            )
        if not _SUFFIX.fullmatch(self.suffix):
            raise ValueError(f"Invalid cache suffix {self.suffix!r}: expected e.g. '.json'")

    @property
    def digest(self) -> str:
        """SHA-256 of the canonical JSON form of namespace, parameters and version."""
        canonical = json.dumps(
            {"namespace": self.namespace, "params": dict(self.params), "version": self.version},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CachedPayload:
    """Bytes returned by :meth:`Cache.fetch`, with where they came from.

    Attributes:
        data: The payload.
        stored_at: When the payload was downloaded (UTC), also for cache hits.
        from_cache: ``False`` when it was downloaded during this call.
        stale: ``True`` when an expired entry was used (offline, or the source failed).
    """

    data: bytes
    stored_at: datetime
    from_cache: bool
    stale: bool = False


class Cache(Protocol):
    """Read-through cache for downloaded payloads."""

    def fetch(
        self,
        key: CacheKey,
        loader: Callable[[], bytes],
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        label: str | None = None,
    ) -> CachedPayload:
        """Return the payload for ``key``, calling ``loader`` when it must be downloaded.

        Args:
            key: Identity of the payload.
            loader: Downloads the payload; called at most once.
            policy: Cache behaviour for this call.
            label: Human-readable description for log lines.
        """
        ...


class MunicipalityDirectory(Protocol):
    """Source of the official list of municipalities."""

    def gazetteer(self) -> Gazetteer:
        """Return an index of every municipality, for name and code lookups."""
        ...


class BoundaryProvider(Protocol):
    """Source of official boundaries for regions, states and municipalities."""

    def boundary(self, unit: BoundaryUnit) -> AOI:
        """Return the unit with its boundary, CRS and provenance."""
        ...


class EarthEngineGateway(Protocol):
    """Server-side statistics and pixels of Earth Engine images.

    Regions are polygons in SIRGAS 2000 longitude/latitude (Earth Engine reads
    them as WGS 84, less than a meter apart), and areas are square meters of
    the ellipsoid, computed per pixel (``ee.Image.pixelArea``). Pixel value 0
    (not mapped, no class) is never returned as a class or value.
    """

    def class_areas(
        self, asset_id: str, bands: Sequence[str], region: Polygonal, *, label: str = ""
    ) -> dict[str, dict[int, float]]:
        """Area of each class value inside ``region``, for every band.

        Args:
            asset_id: Image asset, one band per year.
            bands: Bands to summarize, e.g. ``["classification_1985"]``.
            region: Area of interest, longitude/latitude.
            label: What the region is, for log lines.

        Returns:
            ``band -> class value -> m²``.
        """
        ...

    def transition_areas(
        self,
        asset_id: str,
        pairs: Sequence[tuple[str, str]],
        region: Polygonal,
        *,
        label: str = "",
    ) -> dict[tuple[str, str], dict[tuple[int, int], float]]:
        """Area that went from each class to each class between two bands.

        Returns:
            ``(band_from, band_to) -> (class_from, class_to) -> m²``, persistence
            (same class) included.
        """
        ...

    def class_pixels(
        self, asset_id: str, band: str, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Class values of ``band`` resampled onto ``grid``, 0 outside ``region``.

        Returns:
            An array of ``grid.height`` rows by ``grid.width`` columns.
        """
        ...

    def value_areas(self, layer: Layer, region: Polygonal, *, label: str = "") -> dict[int, float]:
        """Area of each value of a one-band integer layer (classes or bins) inside ``region``.

        Args:
            layer: A layer whose values are integers, e.g. a
                :class:`~geosuite.domain.layers.ClassifiedLayer` or
                :class:`~geosuite.domain.layers.BinnedLayer`.
            region: Area of interest, longitude/latitude.
            label: What the region is, for log lines.

        Returns:
            ``value -> m²``.
        """
        ...

    def band_integrals(
        self, layer: Layer, region: Polygonal, *, label: str = ""
    ) -> dict[str, BandIntegral]:
        """For every band of ``layer``: the area with data and the integral of the value over it.

        Returns:
            ``band -> (m², value · m²)``; the mean is their ratio.
        """
        ...

    def layer_pixels(
        self, layer: Layer, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Values (1-255) of a one-band integer layer on ``grid``, 0 outside ``region``.

        Returns:
            An array of ``grid.height`` rows by ``grid.width`` columns.
        """
        ...

    def monthly_scenes(  # noqa: PLR0913 - the cloud filter is part of the question
        self,
        collection_id: str,
        region: Polygonal,
        year: int,
        *,
        cloud_property: str,
        max_cloud: float,
        label: str = "",
    ) -> tuple[SceneCount, ...]:
        """Scenes of an image collection over ``region`` in each month of ``year``.

        Args:
            collection_id: Image collection, e.g. Sentinel-2 surface reflectance.
            region: Area of interest, longitude/latitude.
            year: Calendar year.
            cloud_property: Image property with the cloud percentage of a scene.
            max_cloud: Scenes under this percentage count as clear.
            label: What the region is, for log lines.

        Returns:
            Twelve counts, January first.
        """
        ...


class FeatureService(Protocol):
    """Features of web feature service layers (WFS 2.0, ArcGIS REST).

    Geometries are SIRGAS 2000 longitude/latitude, as the services send them,
    and are not clipped: analyses cut them to the unit.
    """

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        """Features of ``layer`` that meet the bounding box of ``region``.

        A :attr:`~geosuite.domain.features.FeatureLayer.whole` layer returns
        every feature, whatever the region.

        Args:
            layer: The layer and how it is paged.
            region: Area of interest, longitude/latitude.
            label: What the region is, for log lines.
        """
        ...


class CarPropertySource(Protocol):
    """Source of the perimeter and registry attributes of one CAR property."""

    def property(self, code: str) -> CarRead:
        """The registration of ``code`` (one property in the answer).

        Args:
            code: CAR code, ``UF-GEOCODE-HASH``.

        Raises:
            AOINotFoundError: If the registry has no property with this code.
            DataSourceError: If the source fails.
        """
        ...


class CarRepository(CarPropertySource, Protocol):
    """Perimeters of the CAR: one property, or every property of a municipality."""

    def municipality(self, unit: Municipality, region: Polygonal) -> CarRead:
        """Every property registered in ``unit``, whatever its status.

        Args:
            unit: The municipality (its IBGE geocode selects the properties).
            region: Its boundary, longitude/latitude (sources that filter by
                box use its bounds).

        Raises:
            DataSourceError: If the source fails.
        """
        ...


class CarThemeSource(Protocol):
    """Themes declared in a CAR property (vegetation, APP, Legal Reserve...)."""

    def themes(self, code: str) -> CarThemes:
        """Every theme polygon declared in the property ``code``, derived themes left out.

        Raises:
            DataSourceError: If the source fails.
        """
        ...
