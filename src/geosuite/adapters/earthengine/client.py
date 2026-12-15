"""Earth Engine client: areas and sums on the server, pixels for maps, all cached.

This is the adapter behind :class:`geosuite.ports.EarthEngineGateway`.

**Areas** are never counted on the client. Each request groups
``ee.Image.pixelArea()`` by value with ``ee.Reducer.sum().group()`` on the
grid of the image (30 m for MapBiomas), so every pixel counts with its true
area on the ellipsoid. v1 multiplied pixel counts by a fixed 0.09 ha, which
overstates areas in degree-based rasters by the inverse of the cosine of the
latitude (about 6% in Minas Gerais). The same reduction gives the class areas
of land cover, the transitions (``from * 1000 + to``), the classes of any
recipe (:mod:`geosuite.domain.layers`) and the area histograms continuous
themes are summarized from.

**Sums per band** add the pixel area and the value times the pixel area,
band by band: means and totals that need no histogram (yearly rainfall,
carbon stock, people).

**Map pixels** come from ``ee.data.computePixels`` on the grid of the printed
map (:class:`~geosuite.core.raster.PixelGrid`), in the map CRS, so nothing is
reprojected on the client.

Large regions are cut into requests by :mod:`.planning`; a request that Earth
Engine abandons (time-out, memory) is retried with half the bands, then in
quarters. Every request is cached on disk under ``earthengine/``, keyed by
what was asked and a hash of the region, so a long run interrupted halfway
resumes where it stopped, and ``--offline`` works on anything computed before.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import CRS
from shapely.geometry import mapping

from geosuite.adapters.earthengine.errors import RequestTooLargeError, translate
from geosuite.adapters.earthengine.layers import AssetResolver, compile_layer, reduction_grid
from geosuite.adapters.earthengine.planning import plan_requests, quarter
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.core.geometry import Polygonal, to_polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.layers import Layer, analysis_scale
from geosuite.domain.statistics import BandIntegral, SceneCount, scene_counts
from geosuite.exceptions import EarthEngineError, GeoSuiteError
from geosuite.log import get_logger
from geosuite.ports import Cache, CacheKey, CacheParam, CachePolicy

log = get_logger(__name__)

TRANSITION_FACTOR: Final = 1000
"""``from * 1000 + to`` keeps both class values (below 1000) in one integer."""
MAX_PIXELS: Final = 1e13
TILE_SCALE: Final = 4
MAX_SPLIT_DEPTH: Final = 3
NOT_MAPPED: Final = 0
SIMPLIFY_PIXELS: Final = 0.5
"""Map regions are simplified to half a printed pixel before they are sent."""
SCENE_SEARCH_TOLERANCE: Final = 0.01
"""Scene searches use the region simplified to about 1 km (degrees): only footprints matter."""
METERS_PER_DEGREE: Final = 111_320.0
AREAS_NAMESPACE: Final = "earthengine/areas"
LAYERS_NAMESPACE: Final = "earthengine/layers"
PIXELS_NAMESPACE: Final = "earthengine/pixels"
SCENES_NAMESPACE: Final = "earthengine/scenes"
VALUE_GROUP: Final = "value"

type Expression = str | tuple[str, str]
"""A band (class areas) or a pair of bands (transition areas)."""
type Sums = dict[str, dict[str, float]]
"""``name -> key -> sum``: what one statistic returns (areas per class, area and integral...)."""


class EarthEngineBackend(Protocol):
    """The calls that actually reach Earth Engine (replaced by a stand-in in tests)."""

    def grouped_areas(
        self, asset_id: str, expressions: Mapping[str, Expression], region: dict[str, Any]
    ) -> dict[str, list[dict[str, float]]]:
        """Run one request: ``name -> [{"class": value, "sum": m²}, ...]``."""
        ...

    def pixels(
        self, asset_id: str, band: str, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        """Class values of ``band`` on ``grid``, 0 outside ``region``."""
        ...

    def value_areas(
        self, layer: Layer, region: dict[str, Any], scale_m: float | None
    ) -> list[dict[str, float]]:
        """Area per value of a one-band integer layer: ``[{"class": value, "sum": m²}, ...]``."""
        ...

    def band_integrals(
        self, layer: Layer, bands: Sequence[str], region: dict[str, Any], scale_m: float | None
    ) -> Sums:
        """``band -> {"area": m², "integral": value · m²}`` for ``bands`` of ``layer``."""
        ...

    def layer_pixels(
        self, layer: Layer, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        """Values of a one-band integer layer on ``grid``, 0 outside ``region``."""
        ...

    def monthly_scenes(
        self,
        collection_id: str,
        region: dict[str, Any],
        year: int,
        cloud_property: str,
        max_cloud: float,
    ) -> dict[str, list[int]]:
        """``month -> [scenes, clear scenes]`` for each month of ``year``."""
        ...


class EeBackend:
    """:class:`EarthEngineBackend` on the ``earthengine-api`` package."""

    def __init__(self, session: EarthEngineSession) -> None:
        """Use ``session`` (started on the first request)."""
        self._session = session
        self._resolver: AssetResolver | None = None

    def _module(self) -> tuple[Any, AssetResolver]:
        ee = self._session.module()
        if self._resolver is None:
            self._resolver = AssetResolver(ee)
        return ee, self._resolver

    def grouped_areas(
        self, asset_id: str, expressions: Mapping[str, Expression], region: dict[str, Any]
    ) -> dict[str, list[dict[str, float]]]:
        """Sum ``pixelArea`` by class value for every expression, in one ``getInfo``."""
        ee = self._session.module()
        image = ee.Image(asset_id)
        geometry = ee.Geometry(region, None, False)
        reducer = _grouped_reducer(ee)
        area = ee.Image.pixelArea()
        # pixelArea() has no grid of its own, so the reduction is pinned to the
        # native grid of the classification: each native pixel is counted once,
        # with its true area on the ellipsoid.
        native = image.select([0]).projection()
        statistics: dict[str, Any] = {}
        for name, expression in expressions.items():
            if isinstance(expression, str):
                classes = image.select([expression])
            else:
                start, end = expression
                classes = (
                    image.select([start])
                    .toInt32()
                    .multiply(TRANSITION_FACTOR)
                    .add(image.select([end]).toInt32())
                )
            reduced = area.addBands(classes).reduceRegion(
                reducer=reducer,
                geometry=geometry,
                crs=native,
                maxPixels=MAX_PIXELS,
                tileScale=TILE_SCALE,
            )
            statistics[name] = reduced.get("groups")
        info = ee.Dictionary(statistics).getInfo()
        return {name: list(info.get(name) or []) for name in expressions}

    def pixels(
        self, asset_id: str, band: str, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        """Fetch class values with ``computePixels``, trying the EPSG code, then the WKT."""
        ee = self._session.module()
        geometry = ee.Geometry(region, None, False)
        # sameFootprint=False: pixels outside the clip become 0 instead of staying masked.
        image = ee.Image(asset_id).select([band]).clip(geometry).unmask(0, False).toUint8()
        return _compute_pixels(ee, image, grid)

    def value_areas(
        self, layer: Layer, region: dict[str, Any], scale_m: float | None
    ) -> list[dict[str, float]]:
        """Sum ``pixelArea`` by value of ``layer`` (one band), in one ``getInfo``."""
        ee, resolver = self._module()
        geometry = ee.Geometry(region, None, False)
        compiled = compile_layer(ee, layer, resolver, geometry)
        # The group input comes last: [area, value], grouped by input 1.
        reduced = (
            ee.Image.pixelArea()
            .addBands(compiled.image.select([0]))
            .reduceRegion(
                reducer=_grouped_reducer(ee),
                geometry=geometry,
                maxPixels=MAX_PIXELS,
                tileScale=TILE_SCALE,
                **reduction_grid(compiled, layer, scale_m),
            )
        )
        return list(reduced.get("groups").getInfo() or [])

    def band_integrals(
        self, layer: Layer, bands: Sequence[str], region: dict[str, Any], scale_m: float | None
    ) -> Sums:
        """Sum the area with data and the value times the area, band by band."""
        ee, resolver = self._module()
        geometry = ee.Geometry(region, None, False)
        compiled = compile_layer(ee, layer, resolver, geometry)
        image = compiled.image.select(list(bands))
        area = ee.Image.pixelArea()
        # mask() is 0 where a band has no value and is itself unmasked, so the
        # first set of bands adds up only the area that has data.
        covered = image.mask().multiply(area).rename([f"area_{band}" for band in bands])
        weighted = image.multiply(area).rename([f"value_{band}" for band in bands])
        sums = (
            covered.addBands(weighted)
            .reduceRegion(
                reducer=ee.Reducer.sum(),
                geometry=geometry,
                maxPixels=MAX_PIXELS,
                tileScale=TILE_SCALE,
                **reduction_grid(compiled, layer, scale_m),
            )
            .getInfo()
            or {}
        )
        return {
            band: {
                "area": float(sums.get(f"area_{band}") or 0.0),
                "integral": float(sums.get(f"value_{band}") or 0.0),
            }
            for band in bands
        }

    def layer_pixels(
        self, layer: Layer, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        """Fetch the values of ``layer`` with ``computePixels`` on ``grid``."""
        ee, resolver = self._module()
        geometry = ee.Geometry(region, None, False)
        compiled = compile_layer(ee, layer, resolver, geometry)
        image = compiled.image.select([0]).clip(geometry).unmask(0, False).toUint8()
        return _compute_pixels(ee, image, grid)

    def monthly_scenes(
        self,
        collection_id: str,
        region: dict[str, Any],
        year: int,
        cloud_property: str,
        max_cloud: float,
    ) -> dict[str, list[int]]:
        """Count each month's scenes and those under the cloud threshold, in one ``getInfo``."""
        ee = self._session.module()
        geometry = ee.Geometry(region, None, False)
        scenes = (
            ee.ImageCollection(collection_id)
            .filterBounds(geometry)
            .filterDate(f"{year}-01-01", f"{year + 1}-01-01")
        )
        counts: dict[str, Any] = {}
        for month in range(1, 13):
            monthly = scenes.filter(ee.Filter.calendarRange(month, month, "month"))
            clear = monthly.filter(ee.Filter.lt(cloud_property, max_cloud))
            counts[str(month)] = [monthly.size(), clear.size()]
        return dict(ee.Dictionary(counts).getInfo() or {})


def _grouped_reducer(ee: Any) -> Any:
    # A grouped reducer takes the summed (weighted) inputs first and the group
    # band last: [area, class], grouped by input 1.
    return ee.Reducer.sum().group(groupField=1, groupName="class")


def _compute_pixels(ee: Any, image: Any, grid: PixelGrid) -> NDArray[np.uint8]:
    """Run ``computePixels`` on ``grid``, trying its EPSG code first, then its WKT."""
    attempts: list[dict[str, str]] = []
    if grid.crs_code:
        attempts.append({"crsCode": grid.crs_code})
    attempts.append({"crsWkt": grid.crs_wkt})
    failures: list[Exception] = []
    for crs in attempts:
        request = {
            "expression": image,
            "fileFormat": "NUMPY_NDARRAY",
            "grid": {
                "dimensions": {"width": grid.width, "height": grid.height},
                "affineTransform": grid.affine(),
                **crs,
            },
        }
        try:
            result = ee.data.computePixels(request)
        except ee.EEException as exc:  # an unknown CRS code: retry with the WKT
            failures.append(exc)
            continue
        values = result[result.dtype.names[0]] if result.dtype.names else result
        return np.ascontiguousarray(values, dtype=np.uint8)
    raise failures[-1]


def region_digest(region: Polygonal) -> str:
    """Stable SHA-256 of a region (normalized WKB), the region part of cache keys."""
    wkb = shapely.to_wkb(shapely.normalize(region), output_dimension=2)
    return hashlib.sha256(wkb).hexdigest()


def simplify_for_grid(region: Polygonal, grid: PixelGrid) -> Polygonal:
    """Drop vertices of a lon/lat ``region`` that a map on ``grid`` cannot show.

    A state boundary at full detail has hundreds of thousands of vertices;
    clipping a map image to it costs Earth Engine more than the image itself.
    Half a printed pixel of tolerance leaves the colored area unchanged on
    paper (the detailed outline is drawn over it anyway).

    Example:
        >>> from shapely.geometry import Polygon
        >>> from geosuite.core.raster import PixelGrid
        >>> grid = PixelGrid.covering("EPSG:4674", (-44.0, -43.0, -21.0, -20.0), (10, 10))
        >>> ring = [(-44 + i / 1000, -21 + (i % 2) / 10_000) for i in range(1001)]
        >>> wiggly = Polygon([*ring, (-43, -20), (-44, -20)])
        >>> len(wiggly.exterior.coords), len(simplify_for_grid(wiggly, grid).exterior.coords)
        (1004, 5)
    """
    size = min(grid.pixel_width, grid.pixel_height)
    if not CRS.from_wkt(grid.crs_wkt).is_geographic:
        size /= METERS_PER_DEGREE
    return to_polygonal(region.simplify(SIMPLIFY_PIXELS * size, preserve_topology=True))


def _expression_key(expressions: Mapping[str, Expression]) -> str:
    return json.dumps({name: expressions[name] for name in sorted(expressions)}, sort_keys=True)


def _group_sums(groups: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """``[{"class": v, "sum": m²}, ...]`` as ``{"v": m²}`` (repeated values added up)."""
    areas: dict[str, float] = {}
    for group in groups:
        value, total = group.get("class"), group.get("sum")
        if value is None or total is None:
            continue
        key = str(int(value))
        areas[key] = areas.get(key, 0.0) + float(total)
    return areas


def _decode_transitions(areas: Mapping[str, float]) -> dict[tuple[int, int], float]:
    decoded: dict[tuple[int, int], float] = {}
    for value, area in areas.items():
        start, end = divmod(int(value), TRANSITION_FACTOR)
        if NOT_MAPPED not in (start, end):
            decoded[(start, end)] = decoded.get((start, end), 0.0) + area
    return decoded


@dataclass(frozen=True, slots=True)
class _Statistic:
    """One kind of server-side sum that can be cut into requests and cached.

    Attributes:
        what: Words for log lines and errors (``"class areas"``).
        namespace: Cache folder.
        params: What identifies the statistic in the cache, besides the names
            and the region (asset or recipe, scale).
        names_param: Cache parameter that lists the names asked in one request.
        names_key: Text of that parameter for a batch of names.
        run: Asks Earth Engine for a batch of names over one part of the region.
    """

    what: str
    namespace: str
    params: Mapping[str, CacheParam]
    names_param: str
    names_key: Callable[[Sequence[str]], str]
    run: Callable[[Sequence[str], dict[str, Any]], Mapping[str, Mapping[str, float]]]


def _bands_key(names: Sequence[str]) -> str:
    return json.dumps(sorted(names))


class EarthEngineClient:
    """:class:`geosuite.ports.EarthEngineGateway` on Earth Engine, with a disk cache."""

    def __init__(
        self,
        backend: EarthEngineBackend,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        scale_m: float = 30.0,
    ) -> None:
        """Create a client.

        Args:
            backend: Runs the requests (:class:`EeBackend` in production).
            cache: Where request results are kept.
            policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
            scale_m: Native pixel size of the classified assets read by
                :meth:`class_areas` (recipes carry their own).
        """
        self._backend = backend
        self._cache = cache
        self._policy = policy
        self._scale_m = scale_m

    @classmethod
    def on(
        cls,
        session: EarthEngineSession,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        scale_m: float = 30.0,
    ) -> EarthEngineClient:
        """Client on the real Earth Engine, through ``session``."""
        return cls(EeBackend(session), cache, policy=policy, scale_m=scale_m)

    # -- classified assets (land cover) ---------------------------------------

    def class_areas(
        self, asset_id: str, bands: Sequence[str], region: Polygonal, *, label: str = ""
    ) -> dict[str, dict[int, float]]:
        """Area of each class value of every band inside ``region``, in m² (see the port)."""
        expressions: dict[str, Expression] = {band: band for band in bands}
        raw = self._sum(
            self._asset_areas(asset_id, expressions), list(bands), region, label, self._scale_m
        )
        return {
            band: {
                int(value): area for value, area in raw[band].items() if int(value) != NOT_MAPPED
            }
            for band in bands
        }

    def transition_areas(
        self,
        asset_id: str,
        pairs: Sequence[tuple[str, str]],
        region: Polygonal,
        *,
        label: str = "",
    ) -> dict[tuple[str, str], dict[tuple[int, int], float]]:
        """Area per class change between each pair of bands, in m² (see the port)."""
        expressions: dict[str, Expression] = {
            f"{start}>{end}": (start, end) for start, end in pairs
        }
        names = list(expressions)
        raw = self._sum(
            self._asset_areas(asset_id, expressions), names, region, label, self._scale_m
        )
        return {(start, end): _decode_transitions(raw[f"{start}>{end}"]) for start, end in pairs}

    def class_pixels(
        self, asset_id: str, band: str, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Class values of ``band`` on ``grid``, 0 outside ``region`` (see the port)."""
        params = {"asset": asset_id, "band": band}
        what = (
            f"Earth Engine map pixels of {label or 'region'} ({band}, {grid.width}x{grid.height})"
        )
        return self._pixels(
            params,
            lambda shape: self._backend.pixels(asset_id, band, shape, grid),
            region,
            grid,
            what,
        )

    def _asset_areas(self, asset_id: str, expressions: Mapping[str, Expression]) -> _Statistic:
        def run(names: Sequence[str], part: dict[str, Any]) -> Sums:
            chosen = {name: expressions[name] for name in names}
            raw = self._backend.grouped_areas(asset_id, chosen, part)
            return {name: _group_sums(raw.get(name, [])) for name in names}

        return _Statistic(
            what="class areas",
            namespace=AREAS_NAMESPACE,
            params={"asset": asset_id},
            names_param="expressions",
            names_key=lambda names: _expression_key({n: expressions[n] for n in names}),
            run=run,
        )

    # -- recipes (every other theme) ------------------------------------------

    def value_areas(self, layer: Layer, region: Polygonal, *, label: str = "") -> dict[int, float]:
        """Area of each value of a one-band integer layer, in m² (see the port)."""
        scale = self._scale_for(layer, region)

        def run(_names: Sequence[str], part: dict[str, Any]) -> Sums:
            return {VALUE_GROUP: _group_sums(self._backend.value_areas(layer, part, scale))}

        statistic = self._layer_statistic("value areas", layer, scale, run)
        raw = self._sum(
            statistic, [VALUE_GROUP], region, label, layer.scale_m, weight=layer.cost, scale_m=scale
        )
        return {
            int(value): area
            for value, area in sorted(raw[VALUE_GROUP].items(), key=lambda item: int(item[0]))
            if int(value) != NOT_MAPPED
        }

    def band_integrals(
        self, layer: Layer, region: Polygonal, *, label: str = ""
    ) -> dict[str, BandIntegral]:
        """Area with data and integral of the value, per band (see the port)."""
        scale = self._scale_for(layer, region)

        def run(names: Sequence[str], part: dict[str, Any]) -> Sums:
            return self._backend.band_integrals(layer, names, part, scale)

        statistic = self._layer_statistic("band sums", layer, scale, run)
        names = list(layer.bands)
        raw = self._sum(
            statistic, names, region, label, layer.scale_m, weight=layer.cost, scale_m=scale
        )
        return {
            band: BandIntegral(
                area_m2=raw[band].get("area", 0.0), integral=raw[band].get("integral", 0.0)
            )
            for band in names
        }

    def layer_pixels(
        self, layer: Layer, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Values of a one-band integer layer on ``grid``, 0 outside ``region`` (see the port)."""
        what = (
            f"Earth Engine map pixels of {label or 'region'} "
            f"({layer.kind}, {grid.width}x{grid.height})"
        )
        return self._pixels(
            {"layer": layer.key()},
            lambda shape: self._backend.layer_pixels(layer, shape, grid),
            region,
            grid,
            what,
        )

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
        """Scenes and clear scenes of each month of ``year`` over ``region`` (see the port)."""
        footprint = to_polygonal(region.simplify(SCENE_SEARCH_TOLERANCE, preserve_topology=True))
        key = CacheKey(
            SCENES_NAMESPACE,
            {
                "collection": collection_id,
                "year": year,
                "cloud_property": cloud_property,
                "max_cloud": max_cloud,
                "region": region_digest(footprint),
            },
            suffix=".json",
        )
        what = f"Earth Engine scenes of {label or 'region'} in {year} ({collection_id})"

        def load() -> bytes:
            try:
                raw = self._backend.monthly_scenes(
                    collection_id, mapping(footprint), year, cloud_property, max_cloud
                )
            except GeoSuiteError:  # already explained (session, configuration)
                raise
            except Exception as exc:  # ee.EEException and HTTP errors
                raise translate(exc, f"scene counts of {label or 'region'}") from exc
            return json.dumps(raw, sort_keys=True).encode("utf-8")

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        stored = json.loads(payload.data)
        return scene_counts(
            {int(month): (int(values[0]), int(values[1])) for month, values in stored.items()}
        )

    def _scale_for(self, layer: Layer, region: Polygonal) -> float | None:
        """Coarser analysis scale for ``layer`` over ``region``, ``None`` for its native grid."""
        scale = analysis_scale(layer, region)
        return None if scale == layer.scale_m else scale

    def _layer_statistic(
        self,
        what: str,
        layer: Layer,
        scale: float | None,
        run: Callable[[Sequence[str], dict[str, Any]], Sums],
    ) -> _Statistic:
        return _Statistic(
            what=what,
            namespace=LAYERS_NAMESPACE,
            params={"statistic": what, "layer": layer.key(), "scale": scale},
            names_param="bands",
            names_key=_bands_key,
            run=run,
        )

    # -- shared machinery ---------------------------------------------------

    def _pixels(
        self,
        params: Mapping[str, CacheParam],
        fetch: Callable[[dict[str, Any]], NDArray[np.uint8]],
        region: Polygonal,
        grid: PixelGrid,
        what: str,
    ) -> NDArray[np.uint8]:
        key = CacheKey(
            PIXELS_NAMESPACE,
            {**params, "region": region_digest(region), "grid": grid.describe()},
            suffix=".npy",
        )

        def load() -> bytes:
            try:
                values = fetch(mapping(simplify_for_grid(region, grid)))
            except GeoSuiteError:  # already explained (session, configuration)
                raise
            except Exception as exc:  # ee.EEException and HTTP errors
                raise translate(exc, what) from exc
            buffer = io.BytesIO()
            np.save(buffer, np.asarray(values, dtype=np.uint8), allow_pickle=False)
            return buffer.getvalue()

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        array = np.load(io.BytesIO(payload.data), allow_pickle=False)
        if array.shape != (grid.height, grid.width):
            raise EarthEngineError(
                f"{what}: expected {grid.height}x{grid.width} pixels, got {array.shape}"
            )
        return np.asarray(array, dtype=np.uint8)

    def _sum(  # noqa: PLR0913 - the plan needs the pixel size, weight and scale
        self,
        statistic: _Statistic,
        names: Sequence[str],
        region: Polygonal,
        label: str,
        native_scale_m: float,
        *,
        weight: float = 1.0,
        scale_m: float | None = None,
    ) -> Sums:
        label = label or "region"
        plan = plan_requests(region, len(names), scale_m or native_scale_m, weight=weight)
        batches = plan.batches(list(names))
        total = len(plan.parts) * len(batches)
        if total > 1:
            log.info(
                "Earth Engine: %s of %s split into %d part(s) x %d batch(es) of up to %d band(s)",
                statistic.what,
                label,
                len(plan.parts),
                len(batches),
                plan.bands_per_request,
            )
        sums: defaultdict[str, defaultdict[str, float]] = defaultdict(lambda: defaultdict(float))
        done = 0
        for index, part in enumerate(plan.parts, start=1):
            for batch in batches:
                done += 1
                step = f"{label} [{done}/{total}]" if total > 1 else label
                part_label = step if len(plan.parts) == 1 else f"{step}, part {index}"
                for name, values in self._reduce(statistic, batch, part, part_label).items():
                    for key, value in values.items():
                        sums[name][key] += value
        return {name: dict(sums[name]) for name in names}

    def _reduce(
        self,
        statistic: _Statistic,
        names: Sequence[str],
        part: Polygonal,
        label: str,
        depth: int = 0,
    ) -> Sums:
        try:
            return self._reduce_cached(statistic, names, part, label)
        except RequestTooLargeError:
            if len(names) > 1:
                half = len(names) // 2
                log.warning("%s: too much for one request; retrying with half the bands", label)
                return {
                    **self._reduce(statistic, names[:half], part, label, depth),
                    **self._reduce(statistic, names[half:], part, label, depth),
                }
            if depth >= MAX_SPLIT_DEPTH:
                raise
            log.warning("%s: too much for one request; retrying in four parts", label)
            merged: defaultdict[str, defaultdict[str, float]] = defaultdict(
                lambda: defaultdict(float)
            )
            for piece in quarter(part):
                for name, values in self._reduce(statistic, names, piece, label, depth + 1).items():
                    for key, value in values.items():
                        merged[name][key] += value
            return {name: dict(merged[name]) for name in names}

    def _reduce_cached(
        self, statistic: _Statistic, names: Sequence[str], part: Polygonal, label: str
    ) -> Sums:
        key = CacheKey(
            statistic.namespace,
            {
                **statistic.params,
                statistic.names_param: statistic.names_key(names),
                "region": region_digest(part),
            },
            suffix=".json",
        )
        what = f"Earth Engine {statistic.what} of {label} ({', '.join(names)})"

        def load() -> bytes:
            try:
                raw = statistic.run(names, mapping(part))
            except GeoSuiteError:  # already explained (session, configuration)
                raise
            except Exception as exc:  # ee.EEException and HTTP errors
                raise translate(exc, f"{statistic.what} of {label}") from exc
            return json.dumps(raw, sort_keys=True).encode("utf-8")

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        stored = json.loads(payload.data)
        return {
            name: {str(key): float(value) for key, value in stored.get(name, {}).items()}
            for name in names
        }
