"""Earth Engine client: areas per class on the server, pixels for maps, both cached.

This is the adapter behind :class:`geosuite.ports.EarthEngineGateway`.

**Areas** are never counted on the client. Each request groups
``ee.Image.pixelArea()`` by class value with ``ee.Reducer.sum().group()`` in
the native projection of the image (30 m for MapBiomas), so every pixel
counts with its true area on the ellipsoid. v1 multiplied pixel counts by a
fixed 0.09 ha, which overstates areas in degree-based rasters by the inverse
of the cosine of the latitude (about 6% in Minas Gerais).

**Transitions** use the same reduction on ``from * 1000 + to``.

**Map pixels** come from ``ee.data.computePixels`` on the grid of the printed
map (:class:`~geosuite.core.raster.PixelGrid`), in the map CRS, so nothing is
reprojected on the client.

Large regions are cut into requests by :mod:`.planning`; a request that Earth
Engine abandons (time-out, memory) is retried with half the bands, then in
quarters. Every request is cached on disk under ``earthengine/``, keyed by the
asset, the bands and a hash of the region, so a long run interrupted halfway
resumes where it stopped, and ``--offline`` works on anything computed before.
"""

from __future__ import annotations

import hashlib
import io
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Final, Protocol

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import CRS
from shapely.geometry import mapping

from geosuite.adapters.earthengine.errors import RequestTooLargeError, translate
from geosuite.adapters.earthengine.planning import plan_requests, quarter
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.core.geometry import Polygonal, to_polygonal
from geosuite.core.raster import PixelGrid
from geosuite.exceptions import EarthEngineError, GeoSuiteError
from geosuite.log import get_logger
from geosuite.ports import Cache, CacheKey, CachePolicy

log = get_logger(__name__)

TRANSITION_FACTOR: Final = 1000
"""``from * 1000 + to`` keeps both class values (below 1000) in one integer."""
MAX_PIXELS: Final = 1e13
TILE_SCALE: Final = 4
MAX_SPLIT_DEPTH: Final = 3
NOT_MAPPED: Final = 0
SIMPLIFY_PIXELS: Final = 0.5
"""Map regions are simplified to half a printed pixel before they are sent."""
METERS_PER_DEGREE: Final = 111_320.0
AREAS_NAMESPACE: Final = "earthengine/areas"
PIXELS_NAMESPACE: Final = "earthengine/pixels"

type Expression = str | tuple[str, str]
"""A band (class areas) or a pair of bands (transition areas)."""
type GroupedAreas = dict[str, dict[int, float]]


class EarthEngineBackend(Protocol):
    """The two calls that actually reach Earth Engine (replaced by a stand-in in tests)."""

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


class EeBackend:
    """:class:`EarthEngineBackend` on the ``earthengine-api`` package."""

    def __init__(self, session: EarthEngineSession) -> None:
        """Use ``session`` (started on the first request)."""
        self._session = session

    def grouped_areas(
        self, asset_id: str, expressions: Mapping[str, Expression], region: dict[str, Any]
    ) -> dict[str, list[dict[str, float]]]:
        """Sum ``pixelArea`` by class value for every expression, in one ``getInfo``."""
        ee = self._session.module()
        image = ee.Image(asset_id)
        geometry = ee.Geometry(region, None, False)
        # A grouped reducer takes the summed (weighted) inputs first and the group
        # band last: [area, class], grouped by input 1.
        reducer = ee.Reducer.sum().group(groupField=1, groupName="class")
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


def _parse_groups(raw: Mapping[str, Sequence[Mapping[str, Any]]]) -> GroupedAreas:
    parsed: GroupedAreas = {}
    for name, groups in raw.items():
        areas: dict[int, float] = {}
        for group in groups:
            value, total = group.get("class"), group.get("sum")
            if value is None or total is None:
                continue
            areas[int(value)] = areas.get(int(value), 0.0) + float(total)
        parsed[name] = areas
    return parsed


def _decode_transitions(areas: Mapping[int, float]) -> dict[tuple[int, int], float]:
    decoded: dict[tuple[int, int], float] = {}
    for value, area in areas.items():
        start, end = divmod(value, TRANSITION_FACTOR)
        if NOT_MAPPED not in (start, end):
            decoded[(start, end)] = decoded.get((start, end), 0.0) + area
    return decoded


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
            scale_m: Native pixel size of the images read, used to plan requests.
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

    def class_areas(
        self, asset_id: str, bands: Sequence[str], region: Polygonal, *, label: str = ""
    ) -> dict[str, dict[int, float]]:
        """Area of each class value of every band inside ``region``, in m² (see the port)."""
        expressions: dict[str, Expression] = {band: band for band in bands}
        raw = self._areas(asset_id, expressions, region, label or "region")
        return {
            band: {value: area for value, area in raw[band].items() if value != NOT_MAPPED}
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
        raw = self._areas(asset_id, expressions, region, label or "region")
        return {(start, end): _decode_transitions(raw[f"{start}>{end}"]) for start, end in pairs}

    def class_pixels(
        self, asset_id: str, band: str, region: Polygonal, grid: PixelGrid, *, label: str = ""
    ) -> NDArray[np.uint8]:
        """Class values of ``band`` on ``grid``, 0 outside ``region`` (see the port)."""
        key = CacheKey(
            PIXELS_NAMESPACE,
            {
                "asset": asset_id,
                "band": band,
                "region": region_digest(region),
                "grid": grid.describe(),
            },
            suffix=".npy",
        )
        what = (
            f"Earth Engine map pixels of {label or 'region'} ({band}, {grid.width}x{grid.height})"
        )

        def load() -> bytes:
            try:
                shape = mapping(simplify_for_grid(region, grid))
                values = self._backend.pixels(asset_id, band, shape, grid)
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

    def _areas(
        self, asset_id: str, expressions: Mapping[str, Expression], region: Polygonal, label: str
    ) -> GroupedAreas:
        names = list(expressions)
        plan = plan_requests(region, len(names), self._scale_m)
        batches = plan.batches(names)
        total = len(plan.parts) * len(batches)
        if total > 1:
            log.info(
                "Earth Engine: %s split into %d part(s) x %d batch(es) of up to %d band(s)",
                label,
                len(plan.parts),
                len(batches),
                plan.bands_per_request,
            )
        sums: defaultdict[str, defaultdict[int, float]] = defaultdict(lambda: defaultdict(float))
        done = 0
        for index, part in enumerate(plan.parts, start=1):
            for batch in batches:
                done += 1
                step = f"{label} [{done}/{total}]" if total > 1 else label
                part_label = step if len(plan.parts) == 1 else f"{step}, part {index}"
                result = self._reduce(
                    asset_id, {n: expressions[n] for n in batch}, part, part_label
                )
                for name, areas in result.items():
                    for value, area in areas.items():
                        sums[name][value] += area
        return {name: dict(sums[name]) for name in names}

    def _reduce(
        self,
        asset_id: str,
        expressions: Mapping[str, Expression],
        part: Polygonal,
        label: str,
        depth: int = 0,
    ) -> GroupedAreas:
        try:
            return self._reduce_cached(asset_id, expressions, part, label)
        except RequestTooLargeError:
            names = list(expressions)
            if len(names) > 1:
                half = len(names) // 2
                log.warning("%s: too much for one request; retrying with half the bands", label)
                first = {n: expressions[n] for n in names[:half]}
                second = {n: expressions[n] for n in names[half:]}
                return {
                    **self._reduce(asset_id, first, part, label, depth),
                    **self._reduce(asset_id, second, part, label, depth),
                }
            if depth >= MAX_SPLIT_DEPTH:
                raise
            log.warning("%s: too much for one request; retrying in four parts", label)
            merged: defaultdict[str, defaultdict[int, float]] = defaultdict(
                lambda: defaultdict(float)
            )
            for piece in quarter(part):
                for name, areas in self._reduce(
                    asset_id, expressions, piece, label, depth + 1
                ).items():
                    for value, area in areas.items():
                        merged[name][value] += area
            return {name: dict(merged[name]) for name in names}

    def _reduce_cached(
        self, asset_id: str, expressions: Mapping[str, Expression], part: Polygonal, label: str
    ) -> GroupedAreas:
        key = CacheKey(
            AREAS_NAMESPACE,
            {
                "asset": asset_id,
                "expressions": _expression_key(expressions),
                "region": region_digest(part),
            },
            suffix=".json",
        )
        bands = ", ".join(expressions)
        what = f"Earth Engine class areas of {label} ({bands})"

        def load() -> bytes:
            try:
                raw = self._backend.grouped_areas(asset_id, expressions, mapping(part))
            except GeoSuiteError:  # already explained (session, configuration)
                raise
            except Exception as exc:  # ee.EEException and HTTP errors
                raise translate(exc, f"class areas of {label}") from exc
            return json.dumps(_parse_groups(raw), sort_keys=True).encode("utf-8")

        payload = self._cache.fetch(key, load, policy=self._policy, label=what)
        stored = json.loads(payload.data)
        return {
            name: {int(value): float(area) for value, area in stored.get(name, {}).items()}
            for name in expressions
        }
