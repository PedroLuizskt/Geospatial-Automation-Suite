"""Area of interest: a territorial unit together with its boundary and CRS.

An :class:`AOI` is the input of every analysis. Its geometry is always a valid
Polygon or MultiPolygon (invalid inputs are repaired on construction) and its
area is always measured on the ellipsoid, whatever CRS the boundary uses.
"""

from __future__ import annotations

from typing import Annotated, Any

import shapely
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    PlainSerializer,
    WithJsonSchema,
    field_validator,
)
from pyproj import CRS
from shapely.geometry import mapping, shape
from shapely.geometry.base import BaseGeometry

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, CRSLike, crs_label, select_metric_crs
from geosuite.core.geometry import (
    AreaMethod,
    Polygonal,
    area_ha,
    bounds_in,
    to_polygonal,
    transform_geometry,
)
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import TerritorialUnit


def _coerce_geometry(value: Any) -> Polygonal:
    """Accept a shapely geometry, a GeoJSON mapping or a WKT string; return it repaired."""
    if isinstance(value, BaseGeometry):
        geometry = value
    elif isinstance(value, dict):
        geometry = shape(value)
    elif isinstance(value, str):
        geometry = shapely.from_wkt(value)
    else:
        raise ValueError(f"Unsupported geometry input of type {type(value).__name__}")
    return to_polygonal(geometry)


def _dump_geometry(geometry: Polygonal) -> dict[str, Any]:
    return dict(mapping(geometry))


PolygonalGeometry = Annotated[
    Polygonal,
    BeforeValidator(_coerce_geometry),
    PlainSerializer(_dump_geometry, return_type=dict),
    WithJsonSchema({"type": "object", "description": "GeoJSON Polygon or MultiPolygon"}),
]
"""A valid Polygon or MultiPolygon, serialized as GeoJSON."""


class AOI(BaseModel):
    """A territorial unit with its boundary.

    Attributes:
        unit: Which place this is (region, state, municipality, property, custom).
        geometry: Boundary as a valid Polygon or MultiPolygon.
        crs: CRS of ``geometry`` as ``AUTHORITY:CODE`` (SIRGAS 2000 by default).
        provenance: Where the boundary came from, when it came from a dataset.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    unit: TerritorialUnit
    geometry: PolygonalGeometry
    crs: str = SIRGAS2000_GEOGRAPHIC
    provenance: Provenance | None = None

    @field_validator("crs", mode="before")
    @classmethod
    def _normalize_crs(cls, value: Any) -> str:
        if isinstance(value, CRS | str | int):
            return crs_label(value)
        raise ValueError(f"Unsupported CRS input of type {type(value).__name__}")

    @property
    def label(self) -> str:
        """Display label of the unit."""
        return self.unit.label

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """``(minx, miny, maxx, maxy)`` in the AOI's own CRS."""
        minx, miny, maxx, maxy = self.geometry.bounds
        return (float(minx), float(miny), float(maxx), float(maxy))

    @property
    def geographic_bounds(self) -> tuple[float, float, float, float]:
        """``(min_lon, min_lat, max_lon, max_lat)`` in SIRGAS 2000 degrees."""
        return bounds_in(self.geometry, self.crs, SIRGAS2000_GEOGRAPHIC)

    def area_ha(self, method: AreaMethod = AreaMethod.GEODESIC) -> float:
        """Area in hectares, measured on the ellipsoid (see ``core.geometry.area_m2``)."""
        return area_ha(self.geometry, self.crs, method)

    def metric_crs(self) -> CRS:
        """Projected CRS for distances and buffers: UTM of the zone, or Albers if too wide."""
        return select_metric_crs(self.geographic_bounds)

    def to_crs(self, target: CRSLike) -> AOI:
        """Return a copy of this AOI reprojected to ``target``.

        Args:
            target: Any CRS accepted by :func:`geosuite.core.crs.normalize_crs`.

        Returns:
            A new, validated AOI (the same object when the CRS already matches).
        """
        target_label = crs_label(target)
        if target_label == self.crs:
            return self
        projected = to_polygonal(transform_geometry(self.geometry, self.crs, target))
        return AOI(unit=self.unit, geometry=projected, crs=target_label, provenance=self.provenance)

    @property
    def __geo_interface__(self) -> dict[str, Any]:
        """GeoJSON Feature with the unit identity as properties."""
        return {
            "type": "Feature",
            "geometry": _dump_geometry(self.geometry),
            "properties": {
                "kind": self.unit.kind,
                "code": self.unit.code,
                "label": self.unit.label,
                "crs": self.crs,
            },
        }
