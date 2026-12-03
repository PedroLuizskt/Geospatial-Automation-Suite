"""Cartographic arithmetic: ground scale, true north, scale bars, nominal scale, graticules.

Everything here is measured, not assumed. v1 printed the scale as
``map width / 0.20 m``, as if every map were 20 cm wide, and drew scale bars in
Web Mercator meters, which are 1/cos(latitude) times too long. Here:

* :func:`ground_meters_per_unit` measures, with geodesics on the ellipsoid, how
  many ground meters one map unit represents at a point, in any CRS;
* :func:`true_north_angle_deg` gives the direction of true north on the map,
  which differs from "up" by the meridian convergence (up to a few degrees in
  UTM, tens of degrees in a continental Albers map);
* :func:`nominal_scale` divides the ground width by the printed width of the map frame;
* :func:`tile_zoom` picks the web-tile zoom level whose pixels match the print
  resolution, where contextily's default would choose from the extent alone and
  print a municipality at about 40 dpi.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Final, Literal

from pyproj import CRS, Geod, Transformer

from geosuite.core.crs import CRSLike, normalize_crs
from geosuite.exceptions import CRSError

METERS_PER_INCH: Final = 0.0254
NORTH_PROBE_DEG: Final = 1e-4
"""Half-length of the meridian segment that gives the direction of north (about 11 m)."""
WEB_MERCATOR_EQUATOR_M: Final = 40_075_016.686
"""Length of the equator in Web Mercator (EPSG:3857), the span of zoom level 0."""
TILE_PIXELS: Final = 256
MAX_TILE_ZOOM: Final = 18
SECONDS_PER_DEGREE: Final = 3600
MINUTES_PER_DEGREE: Final = 60
_SECONDS_PER_MINUTE: Final = 60

_SCALE_BAR_STEPS: Final = ((1.0, 4), (2.0, 4), (2.5, 5), (5.0, 5))
"""Leading digits of a scale bar length and how many segments each one splits into."""

GRATICULE_STEPS_DEG: Final[tuple[float, ...]] = (
    *(seconds / SECONDS_PER_DEGREE for seconds in (1, 2, 5, 10, 15, 30)),
    *(minutes / MINUTES_PER_DEGREE for minutes in (1, 2, 5, 10, 15, 30)),
    1.0,
    2.0,
    5.0,
    10.0,
    15.0,
    30.0,
)
"""Graticule intervals that fall on whole seconds, minutes or degrees."""


@lru_cache(maxsize=64)
def _to_geodetic(crs: CRS) -> tuple[Transformer, Transformer, Geod]:
    geodetic = crs.geodetic_crs
    if geodetic is None:
        raise CRSError(f"CRS {crs.name!r} has no geodetic datum")
    geod = geodetic.get_geod()
    if geod is None:  # pragma: no cover - every EPSG geodetic CRS defines an ellipsoid
        raise CRSError(f"CRS {geodetic.name!r} has no ellipsoid")
    inverse = Transformer.from_crs(crs, geodetic, always_xy=True)
    forward = Transformer.from_crs(geodetic, crs, always_xy=True)
    return inverse, forward, geod


def ground_meters_per_unit(crs: CRSLike, x: float, y: float, *, step: float = 100.0) -> float:
    """Return the ground distance, in meters, of one map unit along x at ``(x, y)``.

    It is ``1 / k`` for a projection with scale factor ``k`` (about 1.0004 at the
    edge of a UTM zone, ``1 / cos(lat)`` in Web Mercator), measured with a short
    geodesic centered on the point.

    Args:
        crs: CRS of the map.
        x: Easting (or longitude) of the point, in map units.
        y: Northing (or latitude) of the point, in map units.
        step: Length of the probe segment, in map units.

    Raises:
        CRSError: If the CRS has no ellipsoid or the point is outside its domain.
    """
    inverse, _, geod = _to_geodetic(normalize_crs(crs))
    lons, lats = inverse.transform([x - step / 2, x + step / 2], [y, y])
    if not all(math.isfinite(value) for value in (*lons, *lats)):
        raise CRSError(f"Point ({x}, {y}) is outside the domain of the map CRS")
    _, _, distance = geod.inv(lons[0], lats[0], lons[1], lats[1])
    return float(distance) / step


def true_north_angle_deg(crs: CRSLike, x: float, y: float) -> float:
    """Return the direction of true north at ``(x, y)``, in degrees clockwise from map up.

    Zero on the central meridian of a Transverse Mercator zone; positive where
    the meridians lean right of the map's vertical.

    Raises:
        CRSError: If the CRS has no ellipsoid or the point is outside its domain.
    """
    inverse, forward, _ = _to_geodetic(normalize_crs(crs))
    lon, lat = inverse.transform(x, y)
    north_x, north_y = forward.transform(lon, lat + NORTH_PROBE_DEG)
    south_x, south_y = forward.transform(lon, lat - NORTH_PROBE_DEG)
    if not all(math.isfinite(value) for value in (north_x, north_y, south_x, south_y)):
        raise CRSError(f"Point ({x}, {y}) is outside the domain of the map CRS")
    return math.degrees(math.atan2(north_x - south_x, north_y - south_y))


@dataclass(frozen=True, slots=True)
class ScaleBarSpec:
    """A scale bar with a round length.

    Attributes:
        length_m: Total ground length represented, in meters.
        segments: Number of alternating segments.
    """

    length_m: float
    segments: int

    @property
    def ticks_m(self) -> tuple[float, ...]:
        """Ground distance at each segment boundary, from 0 to the total length."""
        step = self.length_m / self.segments
        return tuple(step * index for index in range(self.segments + 1))


def nice_scale_bar(ground_width_m: float, fraction: float = 0.25) -> ScaleBarSpec:
    """Choose a round scale bar length no longer than ``fraction`` of the map width.

    Lengths are 1, 2, 2.5 or 5 times a power of ten (2.5 km, 50 m, 200 km...).

    Args:
        ground_width_m: Ground width of the map frame, in meters.
        fraction: Largest share of the frame width the bar may take.

    Raises:
        ValueError: If the width or the fraction is not positive.

    Examples:
        >>> nice_scale_bar(48_000)
        ScaleBarSpec(length_m=10000.0, segments=4)
    """
    if ground_width_m <= 0 or not 0 < fraction <= 1:
        raise ValueError("The map width and the bar fraction must be positive")
    target = ground_width_m * fraction
    exponent = math.floor(math.log10(target))
    best = ScaleBarSpec(length_m=10.0**exponent, segments=4)
    for magnitude in (exponent - 1, exponent):
        for digit, segments in _SCALE_BAR_STEPS:
            length = digit * 10.0**magnitude
            if best.length_m < length <= target * (1 + 1e-9):
                best = ScaleBarSpec(length_m=length, segments=segments)
    return best


def nominal_scale(ground_width_m: float, printed_width_m: float) -> int:
    """Return the scale denominator N of ``1:N``, rounded to three significant digits.

    Args:
        ground_width_m: Ground distance across the map frame, in meters.
        printed_width_m: Width of the map frame on paper, in meters.

    Raises:
        ValueError: If either width is not positive.

    Examples:
        >>> nominal_scale(48_000, 0.29)
        166000
    """
    if ground_width_m <= 0 or printed_width_m <= 0:
        raise ValueError("Both widths must be positive")
    denominator = ground_width_m / printed_width_m
    digits = 3 - 1 - math.floor(math.log10(denominator))
    return round(round(denominator, digits))


def fit_extent(
    bounds: tuple[float, float, float, float],
    aspect: float,
    pad_fraction: float = 0.08,
) -> tuple[float, float, float, float]:
    """Pad ``bounds`` and widen one side so the extent has the frame's aspect ratio.

    Args:
        bounds: ``(minx, miny, maxx, maxy)`` of the content, in map units.
        aspect: Frame width divided by frame height.
        pad_fraction: Margin added on each side, as a share of the larger dimension.

    Returns:
        ``(xmin, xmax, ymin, ymax)``, centered on the content, with
        ``(xmax - xmin) / (ymax - ymin) == aspect``.

    Raises:
        ValueError: If the aspect is not positive or the bounds are empty.
    """
    minx, miny, maxx, maxy = bounds
    width, height = maxx - minx, maxy - miny
    if aspect <= 0 or width < 0 or height < 0 or (width == 0 and height == 0):
        raise ValueError("Need a positive aspect ratio and non-empty bounds")
    pad = pad_fraction * max(width, height)
    width, height = width + 2 * pad, height + 2 * pad
    if width / height < aspect:
        width = height * aspect
    else:
        height = width / aspect
    center_x, center_y = (minx + maxx) / 2, (miny + maxy) / 2
    return (
        center_x - width / 2,
        center_x + width / 2,
        center_y - height / 2,
        center_y + height / 2,
    )


def graticule_step(span_deg: float, max_lines: int = 5) -> float:
    """Return the smallest round interval giving at most ``max_lines`` lines over ``span_deg``.

    Raises:
        ValueError: If the span is not positive or ``max_lines`` is below 1.
    """
    if span_deg <= 0 or max_lines < 1:
        raise ValueError("The span must be positive and at least one line allowed")
    for step in GRATICULE_STEPS_DEG:
        if span_deg / step <= max_lines:
            return step
    return GRATICULE_STEPS_DEG[-1]


def graticule_values(minimum: float, maximum: float, step: float) -> list[float]:
    """Return the multiples of ``step`` within ``[minimum, maximum]``, free of float noise."""
    first = math.ceil(minimum / step - 1e-9)
    last = math.floor(maximum / step + 1e-9)
    return [
        round(index * step * SECONDS_PER_DEGREE, 6) / SECONDS_PER_DEGREE
        for index in range(first, last + 1)
    ]


def format_angle(
    value: float,
    axis: Literal["lon", "lat"],
    hemispheres: Sequence[str] = ("E", "W", "N", "S"),
) -> str:
    """Format a longitude or latitude as degrees, minutes and seconds with a hemisphere.

    Zero minutes and seconds are omitted: ``43°W``, ``21°45'S``, ``43°24'30"W``.

    Args:
        value: Angle in decimal degrees (negative west and south).
        axis: ``"lon"`` or ``"lat"``.
        hemispheres: Letters for east, west, north and south (``("L", "O", "N", "S")``
            in Portuguese).

    Examples:
        >>> print(format_angle(-43.4083333, "lon"))
        43°24'30"W
    """
    east, west, north, south = hemispheres
    if axis == "lon":
        letter = east if value > 0 else west if value < 0 else ""
    else:
        letter = north if value > 0 else south if value < 0 else ""
    total_seconds = round(abs(value) * SECONDS_PER_DEGREE)
    degrees, remainder = divmod(total_seconds, SECONDS_PER_DEGREE)
    minutes, seconds = divmod(remainder, _SECONDS_PER_MINUTE)
    text = f"{degrees}°"
    if minutes or seconds:
        text += f"{minutes:02d}'"
    if seconds:
        text += f'{seconds:02d}"'
    return f"{text}{letter}"


def tile_zoom(
    ground_size_m: tuple[float, float],
    printed_width_in: float,
    latitude: float,
    *,
    dpi: float = 150.0,
    max_tiles: int = 300,
) -> int:
    """Choose the web-tile zoom whose pixels print at about ``dpi`` across the frame.

    A Web Mercator tile pixel covers ``equator * cos(lat) / (256 * 2**zoom)``
    ground meters. The zoom is lowered while the frame would need more than
    ``max_tiles`` tiles, to keep downloads polite.

    Args:
        ground_size_m: Ground width and height of the map frame, in meters.
        printed_width_in: Width of the map frame on paper, in inches.
        latitude: Latitude of the map center, in degrees.
        dpi: Image resolution wanted on paper.
        max_tiles: Largest number of tiles allowed.

    Returns:
        A zoom level between 0 and :data:`MAX_TILE_ZOOM`.

    Raises:
        ValueError: If a size or the resolution is not positive.

    Examples:
        >>> tile_zoom((70_000, 50_000), 11.0, -21.8)
        12
    """
    width_m, height_m = ground_size_m
    if width_m <= 0 or height_m <= 0 or printed_width_in <= 0 or dpi <= 0:
        raise ValueError("Sizes and resolution must be positive")
    meters_per_pixel = width_m / (printed_width_in * dpi)
    equator_at_lat = WEB_MERCATOR_EQUATOR_M * max(math.cos(math.radians(latitude)), 1e-6)
    ideal = math.ceil(math.log2(equator_at_lat / TILE_PIXELS / meters_per_pixel))
    zoom = min(MAX_TILE_ZOOM, max(0, ideal))
    while zoom > 0:
        tile_m = equator_at_lat / 2**zoom
        tiles = (math.ceil(width_m / tile_m) + 1) * (math.ceil(height_m / tile_m) + 1)
        if tiles <= max_tiles:
            break
        zoom -= 1
    return zoom


def geodesic_extent_m(bounds: tuple[float, float, float, float]) -> tuple[float, float]:
    """Ground width (east-west) and height (north-south) of a longitude/latitude box.

    Both are geodesics on GRS80 (the SIRGAS 2000 ellipsoid) through the middle
    of the box, so a box of one degree is wider at the equator than at 30°S.

    Args:
        bounds: ``(min_lon, min_lat, max_lon, max_lat)`` in degrees.

    Returns:
        ``(width_m, height_m)``.

    Examples:
        >>> [round(v) for v in geodesic_extent_m((-44.0, -1.0, -43.0, 0.0))]
        [111315, 110574]
    """
    min_lon, min_lat, max_lon, max_lat = bounds
    middle_lon, middle_lat = (min_lon + max_lon) / 2, (min_lat + max_lat) / 2
    geod = Geod(ellps="GRS80")
    _, _, width = geod.inv(min_lon, middle_lat, max_lon, middle_lat)
    _, _, height = geod.inv(middle_lon, min_lat, middle_lon, max_lat)
    return (float(width), float(height))
