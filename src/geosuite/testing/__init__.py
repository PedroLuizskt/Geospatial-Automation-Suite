"""Test doubles for the ports, shipped with the package so downstream code can use them too.

:class:`FakeEarthEngineGateway` answers like Earth Engine from tables given in
advance, records every call and draws plausible map pixels, so analyses,
reports and the CLI run end to end without credentials or network.

Example:
    >>> from shapely.geometry import box
    >>> fake = FakeEarthEngineGateway({"classification_2025": {3: 2.0e6, 15: 1.0e6}})
    >>> fake.class_areas("asset", ["classification_2025"], box(-44, -21, -43, -20))
    {'classification_2025': {3: 2000000.0, 15: 1000000.0}}
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import shapely
from numpy.typing import NDArray
from pyproj import Transformer

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.core.raster import PixelGrid

__all__ = ["FakeEarthEngineGateway", "GatewayCall"]


@dataclass(frozen=True, slots=True)
class GatewayCall:
    """One call received by the fake: the method, the bands and the region's bounds."""

    method: str
    bands: tuple[str, ...]
    bounds: tuple[float, float, float, float]
    label: str = ""


@dataclass
class FakeEarthEngineGateway:
    """In-memory :class:`geosuite.ports.EarthEngineGateway`.

    Attributes:
        areas: ``band -> class -> m²`` returned by :meth:`class_areas`
            (bands not listed have no classes).
        transitions: ``(band_from, band_to) -> (from, to) -> m²``.
        error: Raised by every method when set (to test failure paths).
        calls: Every call received, in order.
    """

    areas: Mapping[str, Mapping[int, float]] = field(default_factory=dict)
    transitions: Mapping[tuple[str, str], Mapping[tuple[int, int], float]] = field(
        default_factory=dict
    )
    error: Exception | None = None
    calls: list[GatewayCall] = field(default_factory=list)

    def _record(self, method: str, bands: Sequence[str], region: Polygonal, label: str) -> None:
        bounds = tuple(float(value) for value in region.bounds)
        self.calls.append(GatewayCall(method, tuple(bands), bounds, label))  # type: ignore[arg-type]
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
        self._record("class_pixels", [band], region, label)
        areas = self.areas.get(band, {})
        values = np.zeros((grid.height, grid.width), dtype=np.uint8)
        total = sum(areas.values())
        if total <= 0:
            return values
        start = 0
        ordered = sorted(areas.items(), key=lambda item: (-item[1], item[0]))
        for position, (class_id, area) in enumerate(ordered):
            end = (
                grid.width
                if position == len(ordered) - 1
                else start + round(grid.width * area / total)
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
