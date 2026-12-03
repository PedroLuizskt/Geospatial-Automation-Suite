"""Map furniture drawn on a projected map: graticule, scale bar, north arrow, outlines.

The graticule follows real meridians and parallels (curved lines in Albers),
labels them where they cross the frame, and uses round degree, minute or second
intervals. The scale bar and the north arrow use the scale factor and the
meridian convergence measured at the center of the map
(:mod:`geosuite.core.cartography`).
"""

from __future__ import annotations

import math
from typing import Any

import matplotlib.patheffects as path_effects
import numpy as np
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch, PathPatch, Polygon, Rectangle
from matplotlib.path import Path
from numpy.typing import NDArray
from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon
from shapely.geometry import Polygon as ShapelyPolygon

from geosuite.core.cartography import (
    ScaleBarSpec,
    format_angle,
    graticule_step,
    graticule_values,
    ground_meters_per_unit,
    nice_scale_bar,
    true_north_angle_deg,
)
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.rendering.labels import Language, format_number, hemispheres
from geosuite.rendering.styles import SheetStyle

type Extent = tuple[float, float, float, float]
"""``(xmin, xmax, ymin, ymax)`` in map units, the order matplotlib uses."""

GRATICULE_SAMPLES = 64
METERS_PER_KM = 1000.0
SCALE_BAR_FRACTION = 0.22
POINTS_PER_INCH = 72.0


def polygon_path(geometry: Polygonal) -> Path:
    """Build a matplotlib path with every ring of a (Multi)Polygon, holes included."""
    vertices: list[tuple[float, float]] = []
    codes: list[np.uint8] = []
    polygons: list[ShapelyPolygon] = (
        list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
    )
    for polygon in polygons:
        for ring in (polygon.exterior, *polygon.interiors):
            points = [(float(x), float(y)) for x, y in ring.coords]
            vertices.extend(points)
            codes.extend([Path.MOVETO, *([Path.LINETO] * (len(points) - 2)), Path.CLOSEPOLY])
    return Path(vertices, codes)


def draw_outline(ax: Axes, geometry: Polygonal, style: SheetStyle, *, zorder: float = 4) -> None:
    """Draw an area-of-interest outline: white line over a black halo, no fill."""
    patch = PathPatch(
        polygon_path(geometry),
        facecolor="none",
        edgecolor=style.aoi_color,
        linewidth=style.aoi_width,
        joinstyle="round",
        capstyle="round",
        zorder=zorder,
        path_effects=[
            # Round joins: mitered halos spike on dense coastlines (Marajó, Amapá).
            path_effects.Stroke(
                linewidth=style.aoi_halo_width,
                foreground=style.aoi_halo_color,
                joinstyle="round",
                capstyle="round",
            ),
            path_effects.Normal(),
        ],
    )
    ax.add_patch(patch)


def draw_polygons(
    ax: Axes,
    geometries: list[Polygonal],
    facecolor: str,
    edgecolor: str,
    *,
    linewidth: float = 0.4,
) -> None:
    """Fill polygons (context layers of the location insets)."""
    for geometry in geometries:
        ax.add_patch(
            PathPatch(
                polygon_path(geometry),
                facecolor=facecolor,
                edgecolor=edgecolor,
                linewidth=linewidth,
                zorder=2,
            )
        )


def _crossing(
    xs: NDArray[np.float64], ys: NDArray[np.float64], level: float, along: str
) -> float | None:
    """Where a sampled line crosses ``x = level`` (``along="x"``) or ``y = level``."""
    first, second = (ys, xs) if along == "y" else (xs, ys)
    for index in range(len(first) - 1):
        a, b = first[index], first[index + 1]
        if (a - level) * (b - level) <= 0 and a != b:
            t = (level - a) / (b - a)
            return float(second[index] + t * (second[index + 1] - second[index]))
    return None


def draw_graticule(
    ax: Axes, crs: CRS, extent: Extent, style: SheetStyle, lang: Language
) -> tuple[list[float], list[float]]:
    """Draw meridians and parallels and label them on the bottom and left edges.

    Returns:
        The longitudes and latitudes that were labeled.
    """
    xmin, xmax, ymin, ymax = extent
    to_geo = Transformer.from_crs(crs, SIRGAS2000_GEOGRAPHIC, always_xy=True)
    to_map = Transformer.from_crs(SIRGAS2000_GEOGRAPHIC, crs, always_xy=True)
    lon_min, lat_min, lon_max, lat_max = to_geo.transform_bounds(
        xmin, ymin, xmax, ymax, densify_pts=21
    )
    lon_step = graticule_step(lon_max - lon_min)
    lat_step = graticule_step(lat_max - lat_min)
    letters = hemispheres(lang)
    line_style: dict[str, Any] = {
        "color": style.graticule_color,
        "alpha": style.graticule_alpha,
        "linewidth": 0.6,
        "linestyle": (0, (1.5, 2.5)),
        "zorder": 6,
    }
    xticks: list[tuple[float, str]] = []
    yticks: list[tuple[float, str]] = []
    lons = graticule_values(lon_min, lon_max, lon_step)
    lats = graticule_values(lat_min, lat_max, lat_step)
    sample_lats = np.linspace(lat_min, lat_max, GRATICULE_SAMPLES)
    sample_lons = np.linspace(lon_min, lon_max, GRATICULE_SAMPLES)
    for lon in lons:
        xs, ys = to_map.transform(np.full(GRATICULE_SAMPLES, lon), sample_lats)
        ax.plot(xs, ys, **line_style)
        position = _crossing(np.asarray(xs), np.asarray(ys), ymin, "y")
        if position is not None and xmin <= position <= xmax:
            xticks.append((position, format_angle(lon, "lon", letters)))
    for lat in lats:
        xs, ys = to_map.transform(sample_lons, np.full(GRATICULE_SAMPLES, lat))
        ax.plot(xs, ys, **line_style)
        position = _crossing(np.asarray(xs), np.asarray(ys), xmin, "x")
        if position is not None and ymin <= position <= ymax:
            yticks.append((position, format_angle(lat, "lat", letters)))
    ax.set_xticks([x for x, _ in xticks], [text for _, text in xticks])
    ax.set_yticks([y for y, _ in yticks], [text for _, text in yticks], rotation=90, va="center")
    ax.tick_params(
        axis="both",
        labelsize=style.tick_size,
        length=5,
        width=1.0,
        direction="out",
        pad=3,
        labelfontfamily=style.family,
    )
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    return lons, lats


def scale_bar_labels(spec: ScaleBarSpec, lang: Language) -> dict[int, str]:
    """Labels for the scale bar ticks: the start, the middle (even splits) and the end.

    Distances of a kilometer or more are written in km; the unit appears once,
    after the last number (``0``, ``5``, ``10 km``).
    """
    in_km = spec.length_m >= METERS_PER_KM
    divisor = METERS_PER_KM if in_km else 1.0
    shown = {0, spec.segments}
    if spec.segments % 2 == 0:
        shown.add(spec.segments // 2)
    labels: dict[int, str] = {}
    for index in sorted(shown):
        value = spec.ticks_m[index] / divisor
        decimals = 0 if math.isclose(value, round(value)) else 1
        labels[index] = format_number(value, lang, decimals)
    labels[spec.segments] += " km" if in_km else " m"
    return labels


def draw_scale_bar(  # noqa: PLR0913 - map, CRS, extent, style, language and caption
    ax: Axes,
    crs: CRS,
    extent: Extent,
    style: SheetStyle,
    lang: Language,
    *,
    caption: str | None = None,
) -> tuple[ScaleBarSpec, float]:
    """Draw an alternating black and white scale bar in a white box, lower right.

    The box is laid out in points, so it keeps its proportions on any paper.

    Args:
        ax: Map axes, with ``extent`` already set.
        crs: Projected CRS of the axes.
        extent: ``(xmin, xmax, ymin, ymax)`` of the map.
        style: Sheet style (font sizes).
        lang: Language of the numbers.
        caption: Optional line under the bar, such as the nominal scale.

    Returns:
        The bar and the ground meters per map unit measured at the map center.
    """
    xmin, xmax, ymin, ymax = extent
    center_x, center_y = (xmin + xmax) / 2, (ymin + ymax) / 2
    meters_per_unit = ground_meters_per_unit(crs, center_x, center_y)
    spec = nice_scale_bar((xmax - xmin) * meters_per_unit, SCALE_BAR_FRACTION)
    width_in, height_in = _axes_size_in(ax)

    def fx(points: float) -> float:
        return points / POINTS_PER_INCH / width_in

    def fy(points: float) -> float:
        return points / POINTS_PER_INCH / height_in

    labels = scale_bar_labels(spec, lang)
    size = style.small_size
    bar_width = spec.length_m / meters_per_unit / (xmax - xmin)
    side_pad = fx(max(8.0, len(labels[spec.segments]) * size * 0.3 + 5.0))
    caption_height = size * 1.3 + 3.0 if caption else 0.0
    bar_bottom = fy(6.0 + caption_height)
    bar_height = fy(max(3.5, size * 0.6))
    label_bottom = bar_bottom + bar_height + fy(2.0)
    box_top = label_bottom + fy(size * 1.25 + 5.0)
    right = 1 - fx(10.0)
    bottom = fy(10.0)
    left = right - 2 * side_pad - bar_width
    ax.add_patch(
        FancyBboxPatch(
            (left, bottom),
            right - left,
            box_top,
            boxstyle="round,pad=0,rounding_size=0.004",
            transform=ax.transAxes,
            facecolor="#ffffff",
            edgecolor="#000000",
            linewidth=0.8,
            alpha=0.92,
            zorder=20,
        )
    )
    bar_left = left + side_pad
    segment = bar_width / spec.segments
    for index in range(spec.segments):
        ax.add_patch(
            Rectangle(
                (bar_left + index * segment, bottom + bar_bottom),
                segment,
                bar_height,
                transform=ax.transAxes,
                facecolor="#000000" if index % 2 == 0 else "#ffffff",
                edgecolor="#000000",
                linewidth=0.6,
                zorder=21,
            )
        )
    text_style: dict[str, Any] = {
        "transform": ax.transAxes,
        "fontsize": size,
        "fontfamily": style.family,
        "ha": "center",
        "zorder": 22,
    }
    for index, text in labels.items():
        ax.text(bar_left + index * segment, bottom + label_bottom, text, va="bottom", **text_style)
    if caption:
        ax.text((left + right) / 2, bottom + fy(5.0), caption, va="bottom", **text_style)
    return spec, meters_per_unit


def draw_north_arrow(ax: Axes, crs: CRS, extent: Extent, style: SheetStyle) -> float:
    """Draw a north arrow pointing to true north at the map center.

    Returns:
        The rotation used, in degrees clockwise from the map's vertical.
    """
    xmin, xmax, ymin, ymax = extent
    angle = true_north_angle_deg(crs, (xmin + xmax) / 2, (ymin + ymax) / 2)
    width_in, height_in = _axes_size_in(ax)
    cx, cy, half_length = 0.05, 0.89, 0.045
    radians = math.radians(angle)
    # Work in inches so the arrow keeps its shape whatever the frame aspect.
    length_in = half_length * height_in
    dx, dy = math.sin(radians), math.cos(radians)
    px, py = -dy, dx
    tip = (dx * length_in, dy * length_in)
    tail = (-dx * length_in * 0.6, -dy * length_in * 0.6)
    side = 0.38 * length_in
    left = (tail[0] + px * side, tail[1] + py * side)
    right = (tail[0] - px * side, tail[1] - py * side)
    notch = (-dx * length_in * 0.25, -dy * length_in * 0.25)

    def to_axes(point: tuple[float, float]) -> tuple[float, float]:
        return (cx + point[0] / width_in, cy + point[1] / height_in)

    halves = (([tip, left, notch], "#ffffff"), ([tip, notch, right], "#000000"))
    for points, color in halves:
        ax.add_patch(
            Polygon(
                [to_axes(point) for point in points],
                closed=True,
                transform=ax.transAxes,
                facecolor=color,
                edgecolor="#000000",
                linewidth=0.8,
                zorder=22,
            )
        )
    label_x, label_y = to_axes((dx * length_in * 1.45, dy * length_in * 1.45))
    ax.text(
        label_x,
        label_y,
        "N",
        transform=ax.transAxes,
        ha="center",
        va="center",
        fontsize=style.heading_size + 3,
        fontweight="bold",
        fontfamily=style.family,
        color="#ffffff",
        zorder=22,
        path_effects=[path_effects.withStroke(linewidth=2.2, foreground="#000000")],
    )
    return angle


def _axes_size_in(ax: Axes) -> tuple[float, float]:
    figure = ax.get_figure(root=True)
    if not isinstance(figure, Figure):  # pragma: no cover - axes always belong to a figure
        raise TypeError("The axes are not attached to a figure")
    width_in, height_in = figure.get_size_inches()
    position = ax.get_position()
    return (float(position.width * width_in), float(position.height * height_in))
