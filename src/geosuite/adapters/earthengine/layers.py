"""Compile layer recipes (:mod:`geosuite.domain.layers`) into Earth Engine images.

Each recipe becomes one ``ee.Image`` whose bands carry the names the recipe
declares, together with the projection its statistics are computed in:

* stored images keep their native grid (the projection of their first band),
  so every native pixel counts once with its true area;
* image collections reduced over time (CHIRPS, MODIS) are pinned to the grid
  of their first image, since a reduced collection has no grid of its own;
* satellite composites (Sentinel-2) have no single native grid at all: they
  are summarized on a longitude/latitude grid at the analysis scale.

Nothing here contacts Earth Engine except :class:`AssetResolver`, which looks
an asset up once to find the image or band a recipe names with ``pick``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from geosuite.domain.layers import (
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    IndexLayer,
    Layer,
    SlopeLayer,
)
from geosuite.exceptions import EarthEngineError

GEOGRAPHIC_CRS: Final = "EPSG:4326"
"""Grid of composites without a native projection (WGS 84, as Earth Engine reads SIRGAS 2000)."""
REFLECTANCE_SCALE: Final = 10_000.0
"""Sentinel-2 surface reflectance is stored as reflectance times 10,000."""
NIR, RED, BLUE = "B8", "B4", "B2"
EVI_EXPRESSION: Final = "2.5 * (N - R) / (N + 6 * R - 7.5 * B + 1)"
INDEX_BANDS: Final = {"ndvi": [NIR, RED], "evi": [NIR, RED, BLUE]}
DEGREES_TO_RADIANS: Final = math.pi / 180.0
PERCENT: Final = 100.0
MAX_LISTED: Final = 12
"""Candidates listed in the error when a ``pick`` matches nothing."""


@dataclass(frozen=True, slots=True)
class Compiled:
    """A compiled recipe.

    Attributes:
        image: ``ee.Image`` with the bands the recipe declares.
        projection: ``ee.Projection`` of the native grid, or ``None`` for
            composites summarized on a longitude/latitude grid.
    """

    image: Any
    projection: Any | None


class AssetResolver:
    """Find, once per asset, the image or band that a recipe's ``pick`` names.

    Publishers store a product as a multi-band image, an image collection or
    a folder of images, and sometimes change from one to the other between
    editions. A ``pick`` (``"000_030"``) names the depth, year or variant in
    any of them; the asset is looked up the first time and the answer reused.
    """

    def __init__(self, ee: Any) -> None:
        """Use the initialized ``ee`` module."""
        self._ee = ee
        self._found: dict[tuple[str, str], tuple[str, str | None]] = {}

    def image(self, asset_id: str, pick: str) -> Any:
        """The ``ee.Image`` (one band, or a whole image) that ``pick`` names in ``asset_id``.

        Raises:
            EarthEngineError: If nothing in the asset matches, or the asset is
                not an image, collection or folder.
        """
        key = (asset_id, pick)
        if key not in self._found:
            self._found[key] = self._find(asset_id, pick)
        image_id, band = self._found[key]
        image = self._ee.Image(image_id)
        return image if band is None else image.select([band])

    def _find(self, asset_id: str, pick: str) -> tuple[str, str | None]:
        info = self._ee.data.getAsset(asset_id) or {}
        kind = str(info.get("type", "")).upper()
        if kind == "IMAGE":
            bands = [str(band.get("id", "")) for band in info.get("bands", [])]
            band = _first_match(bands, pick, f"band of {asset_id}")
            return asset_id, band
        if kind in {"IMAGE_COLLECTION", "FOLDER"}:
            listed = self._ee.data.listAssets({"parent": asset_id}) or {}
            children = [
                str(child.get("id") or child.get("name") or "")
                for child in listed.get("assets", [])
            ]
            return _first_match(children, pick, f"image in {asset_id}"), None
        raise EarthEngineError(
            f"{asset_id} is {kind or 'an unknown asset'}, not an image, image collection or folder"
        )


def _first_match(candidates: Sequence[str], pick: str, what: str) -> str:
    for candidate in candidates:
        if candidate and pick in candidate.rsplit("/", 1)[-1]:
            return candidate
    shown = ", ".join(name.rsplit("/", 1)[-1] for name in candidates[:MAX_LISTED]) or "none"
    raise EarthEngineError(f"No {what} matches {pick!r}; found: {shown}")


def clear_pixels(bands: Sequence[str], cloud_band: str, threshold: float) -> Callable[[Any], Any]:
    """Function mapped over a scene collection: keep ``bands`` where the clear score passes."""

    def keep_clear(image: Any) -> Any:
        return image.select(list(bands)).updateMask(image.select(cloud_band).gte(threshold))

    return keep_clear


def compile_layer(
    ee: Any, layer: Layer, resolver: AssetResolver, region: Any | None = None
) -> Compiled:
    """Build the Earth Engine image of ``layer``.

    Args:
        ee: The initialized ``ee`` module.
        layer: The recipe.
        resolver: Looks assets up for ``pick``.
        region: ``ee.Geometry`` of the area of interest; scene collections are
            filtered to it (other recipes ignore it).
    """
    if isinstance(layer, AssetLayer):
        return _asset(ee, layer, resolver)
    if isinstance(layer, SlopeLayer):
        return _slope(ee, layer, resolver)
    if isinstance(layer, CompositeLayer):
        return _composite(ee, layer)
    if isinstance(layer, IndexLayer):
        return _index(ee, layer, region)
    if isinstance(layer, ClassifiedLayer):
        return _classified(ee, layer, resolver, region)
    return _binned(ee, layer, resolver, region)


def _asset(ee: Any, layer: AssetLayer, resolver: AssetResolver) -> Compiled:
    if layer.mosaic:
        collection = ee.ImageCollection(layer.asset_id)
        image, native = collection.mosaic(), collection.first()
    elif layer.pick is not None:
        image = native = resolver.image(layer.asset_id, layer.pick)
    else:
        image = native = ee.Image(layer.asset_id)
    image = image.select(list(layer.select)) if layer.select else image.select([0])
    if layer.multiply != 1.0:
        image = image.multiply(layer.multiply)
    if layer.add != 0.0:
        image = image.add(layer.add)
    return Compiled(image.rename(list(layer.bands)), native.select([0]).projection())


def _slope(ee: Any, layer: SlopeLayer, resolver: AssetResolver) -> Compiled:
    dem = _asset(ee, layer.dem, resolver)
    degrees = ee.Terrain.slope(dem.image)
    percent = degrees.multiply(DEGREES_TO_RADIANS).tan().multiply(PERCENT)
    return Compiled(percent.rename(list(layer.bands)), dem.projection)


def _composite(ee: Any, layer: CompositeLayer) -> Compiled:
    end = f"{layer.last_year + 1}-01-01"
    collection = (
        ee.ImageCollection(layer.collection_id)
        .filterDate(f"{layer.first_year}-01-01", end)
        .select([layer.band])
    )
    years = len(layer.years)

    def reduce(images: Any, *, per_year: bool) -> Any:
        if layer.statistic == "mean":
            return images.mean()
        return images.sum() if per_year else images.sum().divide(years)

    if layer.grouping == "year":
        parts = [
            reduce(collection.filter(ee.Filter.calendarRange(year, year, "year")), per_year=True)
            for year in layer.years
        ]
        image = ee.Image.cat(parts)
    elif layer.grouping == "month":
        parts = [
            reduce(
                collection.filter(ee.Filter.calendarRange(month, month, "month")), per_year=False
            )
            for month in range(1, len(layer.bands) + 1)
        ]
        image = ee.Image.cat(parts)
    else:
        image = reduce(collection, per_year=False)
    if layer.multiply != 1.0:
        image = image.multiply(layer.multiply)
    if layer.add != 0.0:
        image = image.add(layer.add)
    native = collection.first().select([0]).projection()
    return Compiled(image.rename(list(layer.bands)), native)


def _index(ee: Any, layer: IndexLayer, region: Any | None) -> Compiled:
    scenes = ee.ImageCollection(layer.collection_id).filterDate(
        layer.start.isoformat(), layer.end.isoformat()
    )
    if region is not None:
        scenes = scenes.filterBounds(region)
    bands = INDEX_BANDS[layer.index]
    scores = ee.ImageCollection(layer.cloud_collection_id)
    clear = clear_pixels(bands, layer.cloud_band, layer.clear_threshold)
    composite = scenes.linkCollection(scores, [layer.cloud_band]).map(clear).median()
    reflectance = composite.divide(REFLECTANCE_SCALE)
    if layer.index == "ndvi":
        value = reflectance.normalizedDifference([NIR, RED])
    else:
        value = reflectance.expression(
            EVI_EXPRESSION,
            {
                "N": reflectance.select(NIR),
                "R": reflectance.select(RED),
                "B": reflectance.select(BLUE),
            },
        ).clamp(-1, 1)
    return Compiled(value.rename(list(layer.bands)), None)


def _source_band(
    ee: Any, layer: ClassifiedLayer | BinnedLayer, resolver: AssetResolver, region: Any | None
) -> Compiled:
    source = compile_layer(ee, layer.source, resolver, region)
    return Compiled(source.image.select([layer.source_band]), source.projection)


def _classified(
    ee: Any, layer: ClassifiedLayer, resolver: AssetResolver, region: Any | None
) -> Compiled:
    source = _source_band(ee, layer, resolver, region)
    count = source.image.gte(layer.breaks[0])
    for limit in layer.breaks[1:]:
        count = count.add(source.image.gte(limit))
    classes = count.add(1).toUint8().rename(list(layer.bands))
    return Compiled(classes, source.projection)


def _binned(ee: Any, layer: BinnedLayer, resolver: AssetResolver, region: Any | None) -> Compiled:
    source = _source_band(ee, layer, resolver, region)
    binning = layer.binning
    bins = (
        source.image.subtract(binning.origin)
        .divide(binning.width)
        .floor()
        .add(1)
        .clamp(1, binning.count)
        .toInt32()
        .rename(list(layer.bands))
    )
    return Compiled(bins, source.projection)


def reduction_grid(compiled: Compiled, layer: Layer, scale_m: float | None) -> dict[str, Any]:
    """``reduceRegion`` arguments that fix the grid statistics are computed on.

    Args:
        compiled: The compiled recipe.
        layer: The recipe (its native pixel size).
        scale_m: Coarser analysis scale, or ``None`` for the native grid.
    """
    if compiled.projection is None:
        return {"crs": GEOGRAPHIC_CRS, "scale": scale_m or layer.scale_m}
    if scale_m is None:
        return {"crs": compiled.projection}
    return {"crs": compiled.projection, "scale": scale_m}
