"""Pages of the vector theme reports: the map of the classes or of the network, and a summary.

Polygon themes (soils, geomorphology, vegetation, biomes) and the drainage
network reuse :class:`~geosuite.rendering.layout.MapSheet`; this module adds:

* map layers (:class:`~geosuite.rendering.layout.MapLayer`):
  :class:`PolygonLayer` (pieces filled with their class colors),
  :class:`LineLayer` (stretches, wider and darker with their Strahler order)
  and :class:`PointLayer` (springs). Geometries are simplified to a tenth of
  a printed millimetre before drawing, invisible at print size;
* the legend, statistics, areas and notes of each kind of report;
* the summary charts: the share of each class (and of the theme's second
  grouping), or the length by Strahler order and the longest rivers.

Up to :data:`~geosuite.domain.vector_themes.base.MAX_MAP_CLASSES` classes get
their own color; smaller ones share one, as other classes, so a state with
dozens of vegetation types keeps a legible legend. The tables and the CSV keep
every class.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import shapely
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection, PatchCollection
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from matplotlib.path import Path
from numpy.typing import NDArray
from pyproj import CRS
from shapely.geometry import LineString, MultiPolygon, Point
from shapely.geometry.base import BaseGeometry

from geosuite.core.geometry import Polygonal
from geosuite.core.overlay import Linear, linear_part, polygonal_part
from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.themes.base import text
from geosuite.domain.themes.results import MIN_MAPPED_SHARE
from geosuite.domain.vector_themes.base import MAX_MAP_CLASSES, OTHER_COLOR, VectorTheme
from geosuite.domain.vector_themes.drainage import (
    FINE_MAX_AREA_KM2,
    MAX_ORDER,
    DrainageNetwork,
    DrainageTheme,
)
from geosuite.domain.vector_themes.results import DrainageResult, VectorThemeResult
from geosuite.rendering.cartography import Extent
from geosuite.rendering.labels import Language, format_number, label
from geosuite.rendering.land_cover import (
    EDGE_COLOR,
    GRID_COLOR,
    LARGE_AREA_HA,
    PERCENT,
    TEXT_COLOR,
    THOUSAND,
    legend_language,
    style_axes,
)
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import LegendItem, LegendPanel, Symbol, TablePanel
from geosuite.rendering.styles import SheetStyle
from geosuite.rendering.themes import chart_boxes

POLYGON_ZORDER: Final = 1.5
LINE_ZORDER: Final = 1.7
POINT_ZORDER: Final = 1.9
SIMPLIFY_MM: Final = 0.1
MM_PER_INCH: Final = 25.4
MAX_TABLE_ROWS: Final = 18
"""Classes listed in the areas table; the rest are summed in one row."""
POLYGON_ALPHA: Final = 0.85
POLYGON_EDGE: Final = "#ffffff"
STRAHLER_COLORS: Final[tuple[str, ...]] = (
    "#9ecae1",
    "#6baed6",
    "#4292c6",
    "#2171b5",
    "#08519c",
    "#08458a",
    "#083a7a",
    "#08306b",
)
"""Blues from light (order 1) to dark (order 8 and above), as wide as they are dark."""
STRAHLER_WIDTHS_PT: Final[tuple[float, ...]] = (0.5, 0.65, 0.85, 1.1, 1.4, 1.75, 2.1, 2.5)
SPRING_FACE: Final = "#41b6c4"
SPRING_EDGE: Final = "#08306b"
SPRING_SIZE_PT: Final = 3.2
HALO_COLOR: Final = "#ffffff"
HALO_ALPHA: Final = 0.3
HALO_EXTRA_PT: Final = 0.7
"""A light line under every stretch, so blue reads over dark imagery too."""
MAX_KEY_CHARS: Final = 40
"""Class names in the areas table are cut here; the legend, charts and CSV keep them whole."""


# -- map layers -----------------------------------------------------------------


def simplify_tolerance(extent: Extent, size_in: tuple[float, float]) -> float:
    """Map units in :data:`SIMPLIFY_MM` printed millimetres, for a frame of ``size_in`` inches."""
    xmin, xmax, _, _ = extent
    return float((xmax - xmin) / size_in[0] / MM_PER_INCH * SIMPLIFY_MM)


def _ring_path(coords: NDArray[np.float64]) -> tuple[NDArray[np.float64], NDArray[np.uint8]]:
    codes = np.full(len(coords), Path.LINETO, dtype=np.uint8)
    codes[0], codes[-1] = Path.MOVETO, Path.CLOSEPOLY
    return coords, codes


def fast_polygon_path(geometry: Polygonal) -> Path:
    """A matplotlib path of every ring of a (Multi)Polygon, holes included, built with NumPy."""
    polygons = list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
    vertices, codes = [], []
    for polygon in polygons:
        for ring in (polygon.exterior, *polygon.interiors):
            ring_vertices, ring_codes = _ring_path(np.asarray(ring.coords, dtype=float)[:, :2])
            vertices.append(ring_vertices)
            codes.append(ring_codes)
    return Path(np.concatenate(vertices), np.concatenate(codes))


def _simplified(geometries: Sequence[BaseGeometry], tolerance: float) -> list[BaseGeometry]:
    array = np.empty(len(geometries), dtype=object)
    array[:] = list(geometries)
    return list(shapely.simplify(array, tolerance, preserve_topology=True))


@dataclass(frozen=True, slots=True)
class PolygonLayer:
    """Polygons filled with their class color, in the map CRS.

    Attributes:
        geometries: Pieces of the unit, in the CRS of the map.
        colors: Color of each piece.
    """

    geometries: tuple[Polygonal, ...]
    colors: tuple[str, ...]

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Fill every piece, simplified to the print resolution."""
        del crs
        if not self.geometries:
            return
        patches, colors = [], []
        tolerance = simplify_tolerance(extent, size_in)
        for geometry, color in zip(
            _simplified(self.geometries, tolerance), self.colors, strict=True
        ):
            polygonal = polygonal_part(geometry)
            if polygonal is None:
                continue
            patches.append(PathPatch(fast_polygon_path(polygonal)))
            colors.append(color)
        ax.add_collection(
            PatchCollection(
                patches,
                facecolors=colors,
                edgecolors=POLYGON_EDGE,
                linewidths=0.15,
                alpha=POLYGON_ALPHA,
                zorder=POLYGON_ZORDER,
            )
        )


def strahler_style(order: int) -> tuple[str, float]:
    """Color and width (points) of a stretch of Strahler ``order`` (0 draws like 1)."""
    index = min(max(order, 1), MAX_ORDER) - 1
    return STRAHLER_COLORS[index], STRAHLER_WIDTHS_PT[index]


@dataclass(frozen=True, slots=True)
class LineLayer:
    """Drainage stretches in the map CRS, styled by Strahler order.

    Attributes:
        lines: Stretches, in the CRS of the map.
        orders: Strahler order of each stretch.
    """

    lines: tuple[Linear, ...]
    orders: tuple[int, ...]

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Draw the stretches, lowest orders first so rivers run on top of their tributaries."""
        del crs
        segments, colors, widths, ranks = [], [], [], []
        tolerance = simplify_tolerance(extent, size_in)
        for geometry, order in zip(_simplified(self.lines, tolerance), self.orders, strict=True):
            line = linear_part(geometry)
            if line is None:
                continue
            color, width = strahler_style(order)
            parts = [line] if isinstance(line, LineString) else list(line.geoms)
            for part in parts:
                segments.append(np.asarray(part.coords, dtype=float)[:, :2])
                colors.append(color)
                widths.append(width)
                ranks.append(order)
        if not segments:
            return
        order_of = np.argsort(np.asarray(ranks), kind="stable")
        ordered = [segments[i] for i in order_of]
        ax.add_collection(
            LineCollection(
                ordered,
                colors=HALO_COLOR,
                alpha=HALO_ALPHA,
                linewidths=[widths[i] + HALO_EXTRA_PT for i in order_of],
                capstyle="round",
                joinstyle="round",
                zorder=LINE_ZORDER - 0.01,
            )
        )
        ax.add_collection(
            LineCollection(
                ordered,
                colors=[colors[i] for i in order_of],
                linewidths=[widths[i] for i in order_of],
                capstyle="round",
                joinstyle="round",
                zorder=LINE_ZORDER,
            )
        )


@dataclass(frozen=True, slots=True)
class PointLayer:
    """Points (springs) in the map CRS."""

    points: tuple[Point, ...]
    facecolor: str = SPRING_FACE
    edgecolor: str = SPRING_EDGE
    size_pt: float = SPRING_SIZE_PT

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Mark every point."""
        del crs, extent, size_in
        if not self.points:
            return
        ax.scatter(
            [point.x for point in self.points],
            [point.y for point in self.points],
            s=self.size_pt**2,
            marker="o",
            facecolors=self.facecolor,
            edgecolors=self.edgecolor,
            linewidths=0.5,
            zorder=POINT_ZORDER,
        )


# -- polygon themes: panels -------------------------------------------------------


def _share(part: float, whole: float, lang: Language) -> str:
    return f"{format_number(PERCENT * part / whole if whole > 0 else 0.0, lang, 1)}%"


def map_classes(result: VectorThemeResult) -> tuple[list[ClassArea], list[ClassArea]]:
    """Classes drawn with their own color and the smaller ones grouped as other classes."""
    rows = list(result.classes.sorted_by_area().rows)
    if len(rows) <= MAX_MAP_CLASSES:
        return rows, []
    return rows[: MAX_MAP_CLASSES - 1], rows[MAX_MAP_CLASSES - 1 :]


def class_colors(result: VectorThemeResult) -> dict[int, str]:
    """Map color of every class id (other classes share :data:`OTHER_COLOR`)."""
    shown, others = map_classes(result)
    colors = {row.class_id: row.color or OTHER_COLOR for row in shown}
    colors.update({row.class_id: OTHER_COLOR for row in others})
    return colors


def vector_legend_panel(
    result: VectorThemeResult, theme: VectorTheme, lang: Language, note: str | None
) -> LegendPanel:
    """Legend of the map page: each class drawn, with its share and area; then other classes."""
    names = legend_language(lang)
    whole = result.mapped_area_ha
    shown, others = map_classes(result)
    items = [
        LegendItem(
            f"{row.label} - {_share(row.area_ha, whole, lang)} "
            f"({format_number(row.area_ha, lang, 0)} ha)",
            Symbol.FILL,
            facecolor=row.color or OTHER_COLOR,
            edgecolor=EDGE_COLOR,
        )
        for row in shown
    ]
    if others:
        area = math.fsum(row.area_ha for row in others)
        items.append(
            LegendItem(
                f"{label('other_classes', lang)} ({len(others)}) - {_share(area, whole, lang)} "
                f"({format_number(area, lang, 0)} ha)",
                Symbol.FILL,
                facecolor=OTHER_COLOR,
                edgecolor=EDGE_COLOR,
            )
        )
    return LegendPanel(heading=text(theme.classes_heading, names), items=tuple(items), note=note)


def scale_text(scale: int, lang: Language) -> str:
    """``1:250.000`` in Portuguese, ``1:250,000`` in English."""
    return f"1:{format_number(scale, lang, 0)}"


def vector_statistics_panel(
    result: VectorThemeResult, theme: VectorTheme, lang: Language, map_crs: str | None = None
) -> TablePanel:
    """Statistics: unit, areas, number of classes, dominant class, scale, features read, CRS."""
    del theme
    rows: list[tuple[str, str]] = [
        (label("unit", lang), result.unit.label),
        (label("unit_area", lang), f"{format_number(result.region_area_ha, lang, 1)} ha"),
        (
            label("mapped_area", lang),
            f"{format_number(result.mapped_area_ha, lang, 1)} ha "
            f"({_share(result.mapped_area_ha, result.region_area_ha, lang)})",
        ),
        (label("classes_found", lang), str(len(result.classes.rows))),
    ]
    dominant = result.dominant()
    if dominant is not None:
        rows.append(
            (
                label("dominant_class", lang),
                f"{dominant.label} ({_share(dominant.area_ha, result.mapped_area_ha, lang)})",
            )
        )
    rows += [
        (label("mapping_scale", lang), scale_text(result.scale, lang)),
        (label("features_read", lang), format_number(result.features_read, lang, 0)),
    ]
    if map_crs is not None:
        rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def short_name(name: str, limit: int = MAX_KEY_CHARS) -> str:
    """``name`` cut to ``limit`` characters, the last one an ellipsis.

    Example:
        >>> short_name("Floresta Estacional Semidecidual Montana", 20)
        'Floresta Estacional…'
    """
    return name if len(name) <= limit else name[: limit - 1].rstrip() + "…"


def areas_rows(
    table: ClassAreaTable, lang: Language, limit: int = MAX_TABLE_ROWS
) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Heading unit and rows of an areas table: the ``limit`` largest, then the rest summed."""
    rows = list(table.sorted_by_area().rows)
    largest = max((row.area_ha for row in rows), default=0.0)
    divisor, unit = (THOUSAND, "unit_thousand_ha") if largest >= LARGE_AREA_HA else (1.0, "unit_ha")
    whole = table.total_area_ha
    shown, rest = (rows, []) if len(rows) <= limit else (rows[: limit - 1], rows[limit - 1 :])
    lines = [
        (
            short_name(row.label),
            f"{format_number(row.area_ha / divisor, lang, 0)} ({_share(row.area_ha, whole, lang)})",
        )
        for row in shown
    ]
    if rest:
        area = math.fsum(row.area_ha for row in rest)
        lines.append(
            (
                f"{label('other_classes', lang)} ({len(rest)})",
                f"{format_number(area / divisor, lang, 0)} ({_share(area, whole, lang)})",
            )
        )
    return label(unit, lang), tuple(lines)


def vector_areas_panel(result: VectorThemeResult, lang: Language) -> TablePanel:
    """Area and share of each class, largest first (thousand ha for large units)."""
    unit, rows = areas_rows(result.classes, lang)
    heading = label("areas_by_class", lang).format(unit=unit)
    return TablePanel(heading=heading, rows=rows or ((label("no_data", lang), "-"),))


def vector_notes_panel(result: VectorThemeResult, theme: VectorTheme, lang: Language) -> TablePanel:
    """Notes: the theme's sources and method, the gap of this unit, grouped classes, names."""
    names = legend_language(lang)
    notes = [text(note, names) for note in theme.notes]
    notes.append(label("note_vector_method", lang))
    if theme.covers_unit and result.classes.rows and result.mapped_share < MIN_MAPPED_SHARE:
        notes.append(
            label("note_vector_gap", lang).format(
                share=_share(result.mapped_area_ha, result.region_area_ha, lang)
            )
        )
    _, others = map_classes(result)
    if others:
        area = math.fsum(row.area_ha for row in others)
        notes.append(
            label("note_other_classes", lang).format(
                count=len(others), share=_share(area, result.mapped_area_ha, lang)
            )
        )
    if lang is Language.EN:
        notes.append(label("note_class_names", lang))
    rows = tuple((str(number), note) for number, note in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


# -- polygon themes: charts --------------------------------------------------------


def _empty(ax: Axes, style: SheetStyle, lang: Language) -> None:
    ax.set_xticks([])
    ax.set_yticks([])
    ax.text(
        0.5,
        0.5,
        label("no_data", lang),
        transform=ax.transAxes,
        ha="center",
        va="center",
        fontsize=style.body_size,
        fontfamily=style.family,
        color=TEXT_COLOR,
    )


def _horizontal_bars(  # noqa: PLR0913, PLR0917 - the bars, their colors and the page look
    ax: Axes,
    names: Sequence[str],
    values: Sequence[float],
    colors: Sequence[str],
    style: SheetStyle,
    lang: Language,
    *,
    suffix: str,
    decimals: int,
) -> None:
    positions = list(range(len(names)))[::-1]
    ax.barh(
        positions, values, 0.62, color=list(colors), edgecolor=EDGE_COLOR, linewidth=0.4, zorder=3
    )
    ax.set_yticks(positions, list(names))
    for tick in ax.get_yticklabels():
        tick.set_fontfamily(style.family)
    top = max(values)
    ax.set_xlim(0, max(top * 1.22, 1.0))
    ax.xaxis.set_major_formatter(
        lambda value, _position: f"{format_number(value, lang, 0)}{suffix}"
    )
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.5, zorder=0)
    for y, value in zip(positions, values, strict=True):
        ax.text(
            value + 0.01 * max(top, 1.0),
            y,
            f"{format_number(value, lang, decimals)}{suffix}",
            ha="left",
            va="center",
            fontsize=style.small_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
            zorder=5,
        )


def draw_table_shares(  # noqa: PLR0913 - the table, its title and the page look
    ax: Axes,
    table: ClassAreaTable | None,
    title: str,
    style: SheetStyle,
    lang: Language,
    *,
    max_bars: int = MAX_MAP_CLASSES,
) -> None:
    """Horizontal bars: share of each class of ``table``, largest on top, the rest summed."""
    style_axes(ax, style, title)
    rows = list(table.sorted_by_area().rows) if table is not None else []
    whole = table.total_area_ha if table is not None else 0.0
    if not rows or whole <= 0:
        _empty(ax, style, lang)
        return
    shown, rest = (
        (rows, []) if len(rows) <= max_bars else (rows[: max_bars - 1], rows[max_bars - 1 :])
    )
    names = [row.label for row in shown]
    values = [PERCENT * row.area_ha / whole for row in shown]
    colors = [row.color or OTHER_COLOR for row in shown]
    if rest:
        names.append(f"{label('other_classes', lang)} ({len(rest)})")
        values.append(PERCENT * math.fsum(row.area_ha for row in rest) / whole)
        colors.append(OTHER_COLOR)
    _horizontal_bars(ax, names, values, colors, style, lang, suffix="%", decimals=1)


def render_vector_summary(
    result: VectorThemeResult, theme: VectorTheme, sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, float]:
    """Draw the summary page: the class shares (and the second grouping), panels in the column.

    Returns:
        The figure and the font scale used in the column.
    """
    figure, page, boxes = sheet.new_page()
    names = legend_language(sheet.lang)
    charts: list[tuple[ClassAreaTable | None, str]] = [
        (result.classes, label("share_of_mapped", sheet.lang))
    ]
    if theme.secondary_title is not None:
        title = (
            f"{text(theme.secondary_title, names)} ({label('share_of_mapped_short', sheet.lang)})"
        )
        charts.append((result.secondary, title))
    layout = chart_boxes(
        boxes.map_panel, ["classes"] * len(charts), sheet.style, sheet.paper.type_scale
    )
    for (table, title), box in zip(charts, layout, strict=True):
        draw_table_shares(sheet.add_axes(figure, box), table, title, sheet.style, sheet.lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale


# -- drainage network ----------------------------------------------------------------


def drainage_legend_panel(result: DrainageResult, lang: Language, note: str | None) -> LegendPanel:
    """Legend: one line per Strahler order present, with its length and share; the springs."""
    items: list[LegendItem] = []
    for item in result.orders:
        if item.length_km <= 0:
            continue
        color, width = strahler_style(item.order)
        if item.order == 0:
            name = label("strahler_unknown", lang)
        elif item.order >= MAX_ORDER:
            name = label("strahler_order_up", lang).format(order=MAX_ORDER)
        else:
            name = label("strahler_order", lang).format(order=item.order)
        items.append(
            LegendItem(
                f"{name} - {format_number(item.length_km, lang, 1)} km "
                f"({_share(item.length_km, result.length_km, lang)})",
                Symbol.LINE,
                edgecolor=color,
                linewidth=width,
            )
        )
    items.append(
        LegendItem(
            f"{label('spring', lang)} ({format_number(result.springs, lang, 0)})",
            Symbol.POINT,
            facecolor=SPRING_FACE,
            edgecolor=SPRING_EDGE,
        )
    )
    return LegendPanel(heading=label("drainage_heading", lang), items=tuple(items), note=note)


def drainage_statistics_panel(
    result: DrainageResult, lang: Language, map_crs: str | None = None
) -> TablePanel:
    """Statistics: area, network, length and density, springs, stretches, orders, domains."""
    rows: list[tuple[str, str]] = [
        (label("unit", lang), result.unit.label),
        (label("unit_area", lang), f"{format_number(result.area_km2, lang, 1)} km²"),
        (label("network", lang), result.edition),
        (label("network_length", lang), f"{format_number(result.length_km, lang, 1)} km"),
        (
            label("drainage_density", lang),
            f"{format_number(result.density_km_per_km2, lang, 2)} km/km²",
        ),
        (label("springs", lang), format_number(result.springs, lang, 0)),
        (
            label("spring_density", lang),
            f"{format_number(result.springs_per_km2, lang, 3)} /km²",
        ),
        (label("stretches", lang), format_number(result.stretches, lang, 0)),
        (label("max_order", lang), str(result.max_order)),
    ]
    rows += [
        (
            label("domain_length", lang).format(domain=item.domain),
            f"{format_number(item.length_km, lang, 1)} km "
            f"({_share(item.length_km, result.length_km, lang)})",
        )
        for item in result.domains
    ]
    if map_crs is not None:
        rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def drainage_rivers_panel(result: DrainageResult, lang: Language) -> TablePanel:
    """The longest named rivers inside the unit, with their highest order."""
    rows = tuple(
        (
            river.name,
            f"{format_number(river.length_km, lang, 1)} "
            f"({label('strahler_order', lang).format(order=river.order)})",
        )
        for river in result.rivers
    )
    return TablePanel(
        heading=label("rivers_heading", lang), rows=rows or ((label("no_data", lang), "-"),)
    )


def drainage_notes_panel(
    result: DrainageResult, theme: DrainageTheme, lang: Language, *, chosen: bool
) -> TablePanel:
    """Notes: the theme's method, the network and why it was read."""
    names = legend_language(lang)
    network = DrainageNetwork(result.network)
    notes = [text(note, names) for note in theme.notes_for(network)]
    if chosen:
        notes.append(
            label("note_drainage_unit", lang).format(
                network=network.value, limit=format_number(FINE_MAX_AREA_KM2, lang, 0)
            )
        )
    else:
        notes.append(label("note_drainage_forced", lang).format(network=network.value))
    rows = tuple((str(number), note) for number, note in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


def draw_order_lengths(ax: Axes, result: DrainageResult, style: SheetStyle, lang: Language) -> None:
    """Vertical bars: length of each Strahler order, in the colors of the map."""
    style_axes(ax, style, label("length_by_order", lang))
    orders = [item for item in result.orders if item.length_km > 0]
    if not orders:
        _empty(ax, style, lang)
        return
    positions = list(range(len(orders)))
    lengths = [item.length_km for item in orders]
    ax.bar(
        positions,
        lengths,
        0.62,
        color=[strahler_style(item.order)[0] for item in orders],
        edgecolor=EDGE_COLOR,
        linewidth=0.4,
        zorder=3,
    )
    ax.set_xticks(positions, [str(item.order) for item in orders])
    ax.yaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.5, zorder=0)
    ax.set_ylim(0, max(lengths) * 1.18)
    for x, length in zip(positions, lengths, strict=True):
        ax.text(
            x,
            length,
            format_number(length, lang, 1),
            ha="center",
            va="bottom",
            fontsize=style.small_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
            zorder=5,
        )


def draw_rivers(ax: Axes, result: DrainageResult, style: SheetStyle, lang: Language) -> None:
    """Horizontal bars: the longest named rivers inside the unit."""
    style_axes(ax, style, label("longest_rivers", lang))
    if not result.rivers:
        _empty(ax, style, lang)
        return
    _horizontal_bars(
        ax,
        [river.name for river in result.rivers],
        [river.length_km for river in result.rivers],
        [strahler_style(river.order)[0] for river in result.rivers],
        style,
        lang,
        suffix="",
        decimals=1,
    )


def render_drainage_summary(
    result: DrainageResult, sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, float]:
    """Draw the summary page: length by order and the longest rivers; panels in the column."""
    figure, page, boxes = sheet.new_page()
    order_box, river_box = chart_boxes(
        boxes.map_panel, ["orders", "classes"], sheet.style, sheet.paper.type_scale
    )
    draw_order_lengths(sheet.add_axes(figure, order_box), result, sheet.style, sheet.lang)
    draw_rivers(sheet.add_axes(figure, river_box), result, sheet.style, sheet.lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale
