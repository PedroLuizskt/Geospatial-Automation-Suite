"""Cutting many features by one area, and measuring the pieces.

Vector themes read thousands of polygons or lines around a unit and keep the
part inside it. :func:`clip_to` does it with the vectorized GEOS operations of
shapely 2: the region is prepared once, features that miss it are dropped,
features strictly inside it are kept whole (no intersection is computed for
them, which is most of the work saved), and only those that cross its
boundary are cut. Invalid inputs, common in large published polygons, are
repaired first.

What is prepared is a private copy of the region, never the caller's
geometry: GEOS builds the indexes of a prepared geometry lazily, on the
first predicates, and that is not thread-safe. The dossier clips several
themes against the same boundary at the same time, and one shared prepared
boundary crashes the process.

Pieces are measured with the methods of :mod:`geosuite.core.geometry`: areas
in SIRGAS 2000 / Brazil Albers (EPSG:10857, the projection of the IBGE
official areas) and lengths on the ellipsoid.

Example:
    >>> from shapely.geometry import LineString, box
    >>> pieces = clip_to([box(0, 0, 2, 1), box(5, 5, 6, 6)], box(1, 0, 3, 1))
    >>> pieces[0].bounds, pieces[1]
    ((1.0, 0.0, 2.0, 1.0), None)
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import Geod
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Polygon,
)
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import BRAZIL_ALBERS, SIRGAS2000_GEOGRAPHIC, CRSLike, normalize_crs
from geosuite.core.geometry import Polygonal, transform_geometry

type Linear = LineString | MultiLineString
"""A linear geometry: a drainage stretch, whole or cut."""


def _array(geometries: Sequence[BaseGeometry]) -> NDArray[np.object_]:
    array = np.empty(len(geometries), dtype=object)
    array[:] = list(geometries)
    return array


def clip_to(geometries: Sequence[BaseGeometry], region: BaseGeometry) -> list[BaseGeometry | None]:
    """The part of each geometry inside ``region``, ``None`` where nothing is left.

    Args:
        geometries: Features in the CRS of ``region``.
        region: The area of interest (polygonal).

    Returns:
        One entry per input, in order: the geometry itself when it lies
        strictly inside ``region``, its intersection when it crosses the
        boundary, ``None`` when it misses ``region`` or only touches it.
        ``region`` itself is left as it was (not prepared), so threads can
        share it.
    """
    if not geometries:
        return []
    array = _array(geometries)
    invalid = ~shapely.is_valid(array)
    if invalid.any():
        array[invalid] = shapely.make_valid(array[invalid])
    mask = shapely.from_wkb(shapely.to_wkb(region))  # exact copy, owned by this call
    shapely.prepare(mask)
    hits = np.asarray(shapely.intersects(mask, array), dtype=bool)
    inside = np.zeros(len(array), dtype=bool)
    if hits.any():
        inside[hits] = shapely.contains_properly(mask, array[hits])
    result = np.full(len(array), None, dtype=object)
    result[inside] = array[inside]
    crossing = hits & ~inside
    if crossing.any():
        result[crossing] = shapely.intersection(array[crossing], mask)
    return [None if piece is None or piece.is_empty else piece for piece in result]


def _parts(geometry: BaseGeometry) -> Iterator[BaseGeometry]:
    if isinstance(geometry, GeometryCollection | MultiPolygon | MultiLineString):
        for part in geometry.geoms:
            yield from _parts(part)
    else:
        yield geometry


def polygonal_part(geometry: BaseGeometry | None) -> Polygonal | None:
    """The polygons of a cut (dropping the lines and points of its boundary), or ``None``.

    Example:
        >>> from shapely.geometry import LineString, box
        >>> polygonal_part(GeometryCollection([box(0, 0, 1, 1), LineString([(1, 0), (2, 0)])]))
        <POLYGON ((1 0, 1 1, 0 1, 0 0, 1 0))>
    """
    if geometry is None:
        return None
    polygons = [part for part in _parts(geometry) if isinstance(part, Polygon) and part.area > 0]
    if not polygons:
        return None
    return polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)


def linear_part(geometry: BaseGeometry | None) -> Linear | None:
    """The lines of a cut (dropping the points where a line touches the boundary), or ``None``."""
    if geometry is None:
        return None
    lines = [part for part in _parts(geometry) if isinstance(part, LineString) and part.length > 0]
    if not lines:
        return None
    return lines[0] if len(lines) == 1 else MultiLineString(lines)


def project_all(
    geometries: Sequence[BaseGeometry], target: CRSLike, crs: CRSLike = SIRGAS2000_GEOGRAPHIC
) -> list[BaseGeometry]:
    """Reproject every geometry from ``crs`` to ``target`` in one call.

    Example:
        >>> from shapely.geometry import Point
        >>> [round(c) for c in project_all([Point(-45, 0)], "EPSG:31983")[0].coords[0]]
        [500000, 10000000]
    """
    if not geometries:
        return []
    projected: NDArray[np.object_] = transform_geometry(  # type: ignore[assignment]
        _array(geometries),  # type: ignore[arg-type]
        crs,
        target,
    )
    return list(projected)


def equal_area_m2(
    geometries: Sequence[BaseGeometry], crs: CRSLike = SIRGAS2000_GEOGRAPHIC
) -> NDArray[np.float64]:
    """Area of each geometry in square meters, planar in Brazil Albers (EPSG:10857)."""
    if not geometries:
        return np.zeros(0)
    projected = transform_geometry(_array(geometries), crs, BRAZIL_ALBERS)  # type: ignore[arg-type]
    return np.asarray(shapely.area(projected), dtype=float)


def geodesic_length_m(
    geometries: Sequence[BaseGeometry], crs: CRSLike = SIRGAS2000_GEOGRAPHIC
) -> NDArray[np.float64]:
    """Length of each line on the ellipsoid of ``crs``, in meters.

    Example:
        >>> from shapely.geometry import LineString
        >>> round(float(geodesic_length_m([LineString([(-43, -21), (-43, -22)])])[0]))
        110724
    """
    geod = normalize_crs(crs).get_geod() or Geod(ellps="GRS80")
    return np.array([geod.geometry_length(geometry) for geometry in geometries], dtype=float)
