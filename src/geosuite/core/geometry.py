"""Geometry validation, reprojection and area measured on the ellipsoid.

Areas are never computed in the CRS a geometry happens to be in. Web Mercator
inflates them by about 1/cos^2(latitude) and UTM by up to 0.2% at the zone
edges; even an equal-area projection needs the right parameters. This module
offers two exact methods:

* :attr:`AreaMethod.GEODESIC` (default): the ellipsoidal area of each ring with
  :class:`pyproj.Geod`, valid for any extent and any input CRS.
* :attr:`AreaMethod.EQUAL_AREA`: planar area in SIRGAS 2000 / Brazil Albers
  (EPSG:10857), the method IBGE uses for official areas.

For geometries with dense vertices, as in real boundaries, both agree to
better than one part in a million. Perimeters (:func:`perimeter_m`) are geodesic
too, and centroids (:func:`centroid_lonlat`) are area-weighted in Brazil Albers.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum
from functools import lru_cache

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import CRS, Geod, Transformer
from shapely.geometry import GeometryCollection, LinearRing, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import BRAZIL_ALBERS, SIRGAS2000_GEOGRAPHIC, CRSLike, normalize_crs
from geosuite.exceptions import CRSError, GeometryError

type Polygonal = Polygon | MultiPolygon
"""A polygonal geometry: the only kind an area of interest can be."""

SQUARE_METERS_PER_HECTARE = 10_000.0


class AreaMethod(StrEnum):
    """How :func:`area_m2` measures an area."""

    GEODESIC = "geodesic"
    EQUAL_AREA = "equal_area"


def _iter_polygons(geometry: BaseGeometry) -> Iterator[Polygon]:
    """Yield every polygon inside a geometry, descending into collections."""
    if isinstance(geometry, Polygon):
        yield geometry
    elif isinstance(geometry, MultiPolygon | GeometryCollection):
        for part in geometry.geoms:
            yield from _iter_polygons(part)


def to_polygonal(geometry: BaseGeometry | None) -> Polygonal:
    """Return a valid Polygon or MultiPolygon, repairing the input if needed.

    Invalid rings (self-intersections, bow-ties) are fixed with
    :func:`shapely.make_valid`; points and lines produced by the repair are
    dropped, and overlapping parts of a collection are merged.

    Args:
        geometry: Any shapely geometry.

    Returns:
        A valid, non-empty polygonal geometry.

    Raises:
        GeometryError: If the input is missing, empty, or has no area.
    """
    if geometry is None or geometry.is_empty:
        raise GeometryError("Geometry is empty")
    repaired = geometry if geometry.is_valid else shapely.make_valid(geometry)
    polygons = [part for part in _iter_polygons(repaired) if not part.is_empty and part.area > 0]
    if not polygons:
        raise GeometryError(f"Geometry has no polygonal part (got {geometry.geom_type})")
    if len(polygons) == 1:
        return polygons[0]
    merged = shapely.union_all(polygons)
    if isinstance(merged, Polygon | MultiPolygon):
        return merged
    return MultiPolygon(list(_iter_polygons(merged)))  # pragma: no cover - defensive


@lru_cache(maxsize=64)
def _transformer(source: CRS, target: CRS) -> Transformer:
    """Return a cached transformer that always takes and returns (x, y) = (lon, lat)."""
    return Transformer.from_crs(source, target, always_xy=True)


def transform_geometry(geometry: BaseGeometry, source: CRSLike, target: CRSLike) -> BaseGeometry:
    """Reproject a geometry between two CRSs.

    Args:
        geometry: Any shapely geometry.
        source: CRS of ``geometry``.
        target: CRS to project into.

    Returns:
        A new geometry in ``target`` (the same object when both CRSs are equal).

    Raises:
        CRSError: If a coordinate cannot be represented in ``target``.
    """
    source_crs, target_crs = normalize_crs(source), normalize_crs(target)
    if source_crs == target_crs:
        return geometry
    transformer = _transformer(source_crs, target_crs)

    def project(coords: NDArray[np.float64]) -> NDArray[np.float64]:
        x, y = transformer.transform(coords[:, 0], coords[:, 1])
        projected = np.column_stack([x, y])
        if not np.all(np.isfinite(projected)):
            raise CRSError(f"Coordinates fall outside the domain of {target_crs.name}")
        return projected

    return shapely.transform(geometry, project)


def bounds_in(
    geometry: BaseGeometry, source: CRSLike, target: CRSLike = SIRGAS2000_GEOGRAPHIC
) -> tuple[float, float, float, float]:
    """Return ``(minx, miny, maxx, maxy)`` of a geometry after reprojection."""
    minx, miny, maxx, maxy = transform_geometry(geometry, source, target).bounds
    return (float(minx), float(miny), float(maxx), float(maxy))


def _ring_area(ring: LinearRing, geod: Geod) -> float:
    lons, lats = ring.xy
    area, _ = geod.polygon_area_perimeter(lons, lats)
    return abs(float(area))


def _geodesic_area(polygons: Polygonal, geod: Geod) -> float:
    total = 0.0
    for polygon in _iter_polygons(polygons):
        holes = sum(_ring_area(interior, geod) for interior in polygon.interiors)
        total += _ring_area(polygon.exterior, geod) - holes
    return total


def _on_ellipsoid(polygonal: Polygonal, crs: CRSLike) -> tuple[Geod, Polygonal]:
    """Return the ellipsoid of ``crs`` and the geometry in its geodetic lon/lat."""
    source = normalize_crs(crs)
    geographic = source.geodetic_crs
    if geographic is None:
        raise CRSError(f"CRS {source.name!r} has no geodetic datum to measure on")
    geod = geographic.get_geod()
    if geod is None:  # pragma: no cover - every EPSG geodetic CRS defines an ellipsoid
        raise CRSError(f"CRS {geographic.name!r} has no ellipsoid")
    return geod, to_polygonal(transform_geometry(polygonal, source, geographic))


def area_m2(
    geometry: BaseGeometry,
    crs: CRSLike,
    method: AreaMethod = AreaMethod.GEODESIC,
) -> float:
    """Measure the area of a polygonal geometry in square meters.

    Args:
        geometry: A Polygon or MultiPolygon (other inputs are repaired first).
        crs: CRS of ``geometry``; any geographic or projected CRS.
        method: :attr:`AreaMethod.GEODESIC` or :attr:`AreaMethod.EQUAL_AREA`.

    Returns:
        The area in square meters, holes excluded.

    Raises:
        GeometryError: If the geometry has no area.
        CRSError: If the CRS is invalid or has no ellipsoid.
    """
    polygonal = to_polygonal(geometry)
    if method is AreaMethod.EQUAL_AREA:
        return float(transform_geometry(polygonal, crs, BRAZIL_ALBERS).area)
    geod, lonlat = _on_ellipsoid(polygonal, crs)
    return _geodesic_area(lonlat, geod)


def area_ha(
    geometry: BaseGeometry,
    crs: CRSLike,
    method: AreaMethod = AreaMethod.GEODESIC,
) -> float:
    """Measure the area of a polygonal geometry in hectares (see :func:`area_m2`)."""
    return area_m2(geometry, crs, method) / SQUARE_METERS_PER_HECTARE


def perimeter_m(geometry: BaseGeometry, crs: CRSLike) -> float:
    """Measure the geodesic length of every ring (outer boundaries and holes), in meters.

    Args:
        geometry: A Polygon or MultiPolygon (other inputs are repaired first).
        crs: CRS of ``geometry``.

    Returns:
        The sum of the ring lengths on the ellipsoid of ``crs``.

    Raises:
        GeometryError: If the geometry has no area.
        CRSError: If the CRS is invalid or has no ellipsoid.
    """
    geod, lonlat = _on_ellipsoid(to_polygonal(geometry), crs)
    total = 0.0
    for polygon in _iter_polygons(lonlat):
        for ring in (polygon.exterior, *polygon.interiors):
            lons, lats = ring.xy
            total += float(geod.line_length(lons, lats))
    return total


def centroid_lonlat(geometry: BaseGeometry, crs: CRSLike) -> tuple[float, float]:
    """Return the area-weighted centroid as ``(lon, lat)`` in SIRGAS 2000 degrees.

    The centroid is computed in Brazil Albers (equal-area), so each part of a
    MultiPolygon weighs by its true area, then converted to longitude/latitude.
    It may fall outside a concave or multi-part geometry.

    Raises:
        GeometryError: If the geometry has no area.
    """
    projected = transform_geometry(to_polygonal(geometry), crs, BRAZIL_ALBERS)
    center = transform_geometry(projected.centroid, BRAZIL_ALBERS, SIRGAS2000_GEOGRAPHIC)
    return (float(shapely.get_x(center)), float(shapely.get_y(center)))
