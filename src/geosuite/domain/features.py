"""Layers of web feature services and the features read from them.

Vector themes read two kinds of public services, both as pages of GeoJSON:

* **WFS 2.0** (the IBGE GeoServer): ``GetFeature`` filtered by a bounding box,
  paged with ``count`` and ``startIndex``;
* **ArcGIS REST** (the ANA servers): ``query`` filtered by an envelope, paged
  with ``resultOffset`` and ``resultRecordCount``.

A :class:`FeatureLayer` names the layer, the attributes kept and how it is
paged; the adapters (:mod:`geosuite.adapters.features`) turn it into requests.
Features come back as :class:`Feature`: a shapely geometry in SIRGAS 2000
longitude/latitude and the attributes kept.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from shapely.geometry.base import BaseGeometry

from geosuite.core.text import slugify

BOX_STEP_DEG: Final = 1e-4
"""Request boxes are rounded outwards to this step, so close boundaries share cache entries."""


class ServiceKind(StrEnum):
    """Protocol of a feature service."""

    WFS = "wfs"
    ARCGIS = "arcgis"


@dataclass(frozen=True, slots=True)
class FeatureLayer:
    """A layer of a feature service and how it is read.

    Attributes:
        service: WFS (GeoServer) or ArcGIS REST.
        url: WFS endpoint (``.../geoserver/CREN/ows``) or ArcGIS layer
            (``.../MapServer/0``).
        name: WFS type name (``CREN:PD_ORDEM``) or ArcGIS service name, used in
            requests, logs and cache folders.
        fields: Attributes kept on each feature.
        geometry_field: Geometry attribute of a WFS layer (requested beside ``fields``).
        page_size: Features per request.
        whole: Read the whole layer once instead of the box of each unit; for
            layers of a few large features (the biomes), whose every page is
            the same for any unit.
        order_by: Attribute that orders the pages (ArcGIS ``orderByFields``,
            WFS ``sortBy``); ``None`` keeps the server's natural order.
        max_offset_deg: ArcGIS ``maxAllowableOffset``: the server generalizes
            lines to this tolerance (degrees); ``None`` keeps every vertex.
    """

    service: ServiceKind
    url: str
    name: str
    fields: tuple[str, ...]
    geometry_field: str = "geom"
    page_size: int = 500
    whole: bool = False
    order_by: str | None = None
    max_offset_deg: float | None = None

    def __post_init__(self) -> None:
        """Validate the paging and the attribute list."""
        if self.page_size < 1:
            raise ValueError(f"{self.name}: page_size must be positive")
        if not self.fields:
            raise ValueError(f"{self.name}: at least one attribute is needed")
        if self.max_offset_deg is not None and self.max_offset_deg <= 0:
            raise ValueError(f"{self.name}: max_offset_deg must be positive")

    @property
    def slug(self) -> str:
        """Lowercase token of the name, for cache folders (``cren-pd-ordem``)."""
        return slugify(self.name)


@dataclass(frozen=True, slots=True)
class Feature:
    """One feature: its geometry (SIRGAS 2000 lon/lat) and the attributes kept.

    Attributes:
        geometry: Shapely geometry, never empty.
        properties: Attribute values by name, as the service sent them.
    """

    geometry: BaseGeometry
    properties: Mapping[str, object] = field(default_factory=dict)

    def text(self, name: str) -> str | None:
        """Attribute as stripped text, ``None`` when missing or blank.

        Example:
            >>> from shapely.geometry import Point
            >>> Feature(Point(0, 0), {"legenda": " Latossolo ", "n": None}).text("legenda")
            'Latossolo'
        """
        value = self.properties.get(name)
        if value is None:
            return None
        stripped = str(value).strip()
        return stripped or None

    def number(self, name: str) -> float | None:
        """Attribute as a finite number, ``None`` when missing or not numeric."""
        value = self.properties.get(name)
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            return None
        try:
            number = float(value)
        except ValueError:
            return None
        return number if math.isfinite(number) else None

    def integer(self, name: str) -> int | None:
        """Attribute as an integer code (``COTRECHO``), ``None`` when missing."""
        number = self.number(name)
        return None if number is None or not number.is_integer() else int(number)


def request_box(bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    """``(minx, miny, maxx, maxy)`` rounded outwards to :data:`BOX_STEP_DEG`.

    Example:
        >>> request_box((-43.68761, -21.94402, -43.15319, -21.55107))
        (-43.6877, -21.9441, -43.1531, -21.551)
    """
    steps = 1 / BOX_STEP_DEG
    minx, miny, maxx, maxy = bounds
    return (
        math.floor(round(minx * steps, 6)) / steps,
        math.floor(round(miny * steps, 6)) / steps,
        math.ceil(round(maxx * steps, 6)) / steps,
        math.ceil(round(maxy * steps, 6)) / steps,
    )
