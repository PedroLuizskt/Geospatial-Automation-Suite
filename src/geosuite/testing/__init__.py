"""Test doubles for the ports, shipped with the package so downstream code can use them too.

:class:`FakeEarthEngineGateway` answers like Earth Engine from data given in
advance, records every call and draws plausible map pixels, so analyses,
reports and the CLI run end to end without credentials or network.

Land cover reads ``areas`` (class areas per band). Every other theme reads
recipes (:mod:`geosuite.domain.layers`); for those the fake holds
``surfaces``: what each source layer contains, as patches of ``(value, m²)``,
under the name :func:`surface_name` gives the source. Classes, bins and sums
are computed from the patches with the same rules Earth Engine applies.

Example:
    >>> from shapely.geometry import box
    >>> fake = FakeEarthEngineGateway({"classification_2025": {3: 2.0e6, 15: 1.0e6}})
    >>> fake.class_areas("asset", ["classification_2025"], box(-44, -21, -43, -20))
    {'classification_2025': {3: 2000000.0, 15: 1000000.0}}
    >>> from geosuite.domain.layers import AssetLayer, ClassifiedLayer
    >>> dem = AssetLayer(asset_id="dem", native_scale_m=30)
    >>> fake = FakeEarthEngineGateway(surfaces={"dem": [(500.0, 2.0e6), (900.0, 1.0e6)]})
    >>> fake.value_areas(ClassifiedLayer(source=dem, breaks=(800.0,)), box(-44, -21, -43, -20))
    {1: 2000000.0, 2: 1000000.0}

:class:`FakeFeatureService` holds the features of each layer, by layer name,
and answers like a WFS or ArcGIS server: the features that meet the bounding
box of the region (every feature of a whole layer).

Example:
    >>> from geosuite.domain.features import Feature, FeatureLayer, ServiceKind
    >>> soils = FeatureLayer(ServiceKind.WFS, "https://wfs", "CREN:PD_ORDEM", ("legenda",))
    >>> features = FakeFeatureService({soils.name: [Feature(box(-44, -21, -43.9, -20.9))]})
    >>> len(features.features(soils, box(-43.95, -20.95, -43.5, -20.5)))
    1
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import Transformer

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.features import Feature, FeatureLayer
from geosuite.domain.layers import (
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    Layer,
    SlopeLayer,
    Source,
    class_of,
)
from geosuite.domain.statistics import BandIntegral, SceneCount, scene_counts

__all__ = [
    "FakeEarthEngineGateway",
    "FakeFeatureService",
    "FeatureCall",
    "GatewayCall",
    "surface_name",
]

type Patches = Sequence[tuple[float, float]]
"""``[(value, m²), ...]``: a surface as pieces of constant value."""


@dataclass(frozen=True, slots=True)
class GatewayCall:
    """One call received by the fake: the method, the bands, the region's bounds and the recipe.

    ``grid`` is the grid of a pixel request (``class_pixels``, ``layer_pixels``).
    """

    method: str
    bands: tuple[str, ...]
    bounds: tuple[float, float, float, float]
    label: str = ""
    layer: str = ""
    grid: PixelGrid | None = None


def surface_name(source: Source) -> str:
    """Name under which :class:`FakeEarthEngineGateway` looks up what a source layer holds.

    ``<asset>`` (``<asset>#<pick>`` for a picked image), ``slope:<dem asset>``,
    ``<collection>:<band>:<statistic>`` for composites and ``<index>`` for
    satellite indices. A band of a multi-band source is looked up first as
    ``<name>/<band>``, then as ``<name>``.

    Example:
        >>> surface_name(AssetLayer(asset_id="soil", pick="000_030", native_scale_m=30))
        'soil#000_030'
    """
    if isinstance(source, AssetLayer):
        return source.asset_id if source.pick is None else f"{source.asset_id}#{source.pick}"
    if isinstance(source, SlopeLayer):
        return f"slope:{surface_name(source.dem)}"
    if isinstance(source, CompositeLayer):
        return f"{source.collection_id}:{source.band}:{source.statistic}"
    return source.index


@dataclass
class FakeEarthEngineGateway:
    """In-memory :class:`geosuite.ports.EarthEngineGateway`.

    Attributes:
        areas: ``band -> class -> m²`` returned by :meth:`class_areas`
            (bands not listed have no classes).
        transitions: ``(band_from, band_to) -> (from, to) -> m²``.
        error: Raised by every method when set (to test failure paths).
        calls: Every call received, in order.
        surfaces: ``surface name -> [(value, m²), ...]``: the contents of the
            source layers of recipes (see :func:`surface_name`).
        scenes: ``month -> (scenes, clear scenes)`` returned by :meth:`monthly_scenes`.
    """

    areas: Mapping[str, Mapping[int, float]] = field(default_factory=dict)
    transitions: Mapping[tuple[str, str], Mapping[tuple[int, int], float]] = field(
        default_factory=dict
    )
    error: Exception | None = None
    calls: list[GatewayCall] = field(default_factory=list)
    surfaces: Mapping[str, Patches] = field(default_factory=dict)
    scenes: Mapping[int, tuple[int, int]] = field(default_factory=dict)

    def _record(  # noqa: PLR0913 - every field of the call
        self,
        method: str,
        bands: Sequence[str],
        region: Polygonal,
        label: str,
        layer: str = "",
        *,
        grid: PixelGrid | None = None,
    ) -> None:
        bounds = tuple(float(value) for value in region.bounds)
        self.calls.append(GatewayCall(method, tuple(bands), bounds, label, layer, grid))  # type: ignore[arg-type]
        if self.error is not None:
            raise self.error

    def class_areas(
        self, asset_id: str, bands: Sequence[str], region: Polygonal, *, label: str = ""
    ) -> dict[str, dict[int, float]]:
        """Return the configured areas of each band."""
        del asset_id
        self._record("class_areas", bands, region, label)
        return {band: dict(self.areas.get(band, {})) for band in bands}

    def transition_areas(
        self,
        asset_id: str,
        pairs: Sequence[tuple[str, str]],
        region: Polygonal,
        *,
        label: str = "",
    ) -> dict[tuple[str, str], dict[tuple[int, int], float]]:
        """Return the configured transitions of each pair."""
        del asset_id
        self._record("transition_areas", [f"{a}>{b}" for a, b in pairs], region, label)
        return {pair: dict(self.transitions.get(pair, {})) for pair in pairs}

    def class_pixels(
        self, asset_id: str, band: str, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Stripes of the band's classes, as wide as their area shares, 0 outside ``region``."""
        del asset_id
        self._record("class_pixels", [band], region, label, grid=grid)
        return _stripes(self.areas.get(band, {}), region, grid)

    def value_areas(self, layer: Layer, region: Polygonal, *, label: str = "") -> dict[int, float]:
        """Areas per value of the layer, computed from the surface patches."""
        self._record("value_areas", layer.bands, region, label, layer.key())
        return self._value_areas(layer)

    def band_integrals(
        self, layer: Layer, region: Polygonal, *, label: str = ""
    ) -> dict[str, BandIntegral]:
        """Area and integral of every band, from the surface patches."""
        self._record("band_integrals", layer.bands, region, label, layer.key())
        integrals: dict[str, BandIntegral] = {}
        for band in layer.bands:
            patches = self._values(layer, band)
            integrals[band] = BandIntegral(
                area_m2=math.fsum(area for _, area in patches),
                integral=math.fsum(value * area for value, area in patches),
            )
        return integrals

    def layer_pixels(
        self, layer: Layer, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Stripes of the layer's values, as wide as their area shares, 0 outside ``region``."""
        self._record("layer_pixels", layer.bands, region, label, layer.key(), grid=grid)
        return _stripes(self._value_areas(layer), region, grid)

    def monthly_scenes(  # noqa: PLR0913 - mirrors the port
        self,
        collection_id: str,
        region: Polygonal,
        year: int,
        *,
        cloud_property: str,
        max_cloud: float,
        label: str = "",
    ) -> tuple[SceneCount, ...]:
        """Return the configured scene counts (zero for months not listed)."""
        del cloud_property, max_cloud
        self._record("monthly_scenes", [str(year)], region, label, collection_id)
        return scene_counts(self.scenes)

    def _patches(self, source: Source, band: str) -> Patches:
        name = surface_name(source)
        return self.surfaces.get(f"{name}/{band}", self.surfaces.get(name, ()))

    def _values(self, layer: Layer, band: str) -> list[tuple[float, float]]:
        """Patches of ``band`` of ``layer``, with classes or bins for derived layers."""
        if isinstance(layer, ClassifiedLayer):
            patches = self._patches(layer.source, layer.source_band)
            return [(float(class_of(value, layer.breaks)), area) for value, area in patches]
        if isinstance(layer, BinnedLayer):
            patches = self._patches(layer.source, layer.source_band)
            return [(float(layer.binning.bin_of(value)), area) for value, area in patches]
        return list(self._patches(layer, band))

    def _value_areas(self, layer: Layer) -> dict[int, float]:
        areas: dict[int, float] = {}
        for value, area in self._values(layer, layer.bands[0]):
            key = int(value)
            if key != 0:
                areas[key] = areas.get(key, 0.0) + area
        return dict(sorted(areas.items()))


def _stripes(areas: Mapping[int, float], region: Polygonal, grid: PixelGrid) -> NDArray[np.uint8]:
    """Vertical stripes of each value, as wide as its share of the area, 0 outside ``region``."""
    values = np.zeros((grid.height, grid.width), dtype=np.uint8)
    total = sum(areas.values())
    if total <= 0:
        return values
    start = 0
    ordered = sorted(areas.items(), key=lambda item: (-item[1], item[0]))
    for position, (class_id, area) in enumerate(ordered):
        end = (
            grid.width if position == len(ordered) - 1 else start + round(grid.width * area / total)
        )
        values[:, start:end] = class_id
        start = end
    columns = grid.x_min + (np.arange(grid.width) + 0.5) * grid.pixel_width
    rows = grid.y_max - (np.arange(grid.height) + 0.5) * grid.pixel_height
    xs, ys = np.meshgrid(columns, rows)
    to_lonlat = Transformer.from_crs(
        grid.crs_code or grid.crs_wkt, SIRGAS2000_GEOGRAPHIC, always_xy=True
    )
    lons, lats = to_lonlat.transform(xs, ys)
    inside = shapely.contains_xy(region, lons, lats)
    values[~inside] = 0
    return values


@dataclass(frozen=True, slots=True)
class FeatureCall:
    """One call received by :class:`FakeFeatureService`."""

    method: str
    layer: str
    bounds: tuple[float, float, float, float] | None
    label: str = ""


@dataclass
class FakeFeatureService:
    """In-memory :class:`~geosuite.ports.FeatureService`.

    Attributes:
        layers: Features of each layer, by layer name; unknown layers are empty.
        calls: Every call received, in order.
    """

    layers: Mapping[str, Sequence[Feature]] = field(default_factory=dict)
    calls: list[FeatureCall] = field(default_factory=list)

    def features(
        self, layer: FeatureLayer, region: Polygonal, *, label: str = ""
    ) -> tuple[Feature, ...]:
        """Features of ``layer`` meeting the bounding box of ``region`` (all, for a whole layer)."""
        bounds = None if layer.whole else tuple(float(v) for v in region.bounds)
        self.calls.append(FeatureCall("features", layer.name, bounds, label))  # type: ignore[arg-type]
        stored = tuple(self.layers.get(layer.name, ()))
        if layer.whole:
            return stored
        envelope = shapely.box(*region.bounds)
        return tuple(item for item in stored if item.geometry.intersects(envelope))
