"""Pages of the land use and land cover report: one map per year, then a summary.

Map pages reuse :class:`~geosuite.rendering.layout.MapSheet` with a
:class:`~geosuite.rendering.raster.ClassRasterLayer`; this module adds the
panels that describe one year (classes with their area and share, level-1
statistics) and the summary page, which has two charts in the map panel:

* the share of each level-1 class (Forest, Herbaceous or Shrubby Vegetation,
  Farming, Non Vegetated Area, Water) in every year, as stacked bars;
* the net change of each class between the first and the last year, as
  horizontal bars (or, with a single year, the area of each class).

Colors are the publisher's legend colors, the same as on the maps, so a class
looks the same everywhere in the report. Light colors (Farming is a pale
yellow) get a thin grey edge and every segment worth reading carries its value.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from geosuite.domain.datasets import ClassificationDataset, ClassLegend, LegendLanguage
from geosuite.domain.land_cover import LandCoverResult
from geosuite.domain.mapbiomas import NATIVE_VEGETATION_GROUPS
from geosuite.rendering.labels import Language, format_number, label
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import (
    POINTS_PER_INCH,
    LegendItem,
    LegendPanel,
    PanelBox,
    Symbol,
    TablePanel,
)
from geosuite.rendering.styles import SheetStyle

MAX_LEGEND_ITEMS: Final = 16
"""Classes listed one by one on a map page; the rest are summed in one line."""
MIN_LISTED_SHARE: Final = 0.0005
"""Classes under 0.05% of the mapped area go to the "other classes" line."""
MAX_TABLE_CLASSES: Final = 14
MAX_TRANSITIONS: Final = 8
MAX_CHANGE_BARS: Final = 12
MIN_SEGMENT_LABEL: Final = 6.0
"""Stacked segments smaller than this (in %) carry no number."""
MAX_LABELED_YEARS: Final = 12
EDGE_COLOR: Final = "#5f5f5f"
OTHER_COLOR: Final = "#bdbdbd"
TEXT_COLOR: Final = "#212529"
GRID_COLOR: Final = "#ced4da"
PERCENT: Final = 100.0
THOUSAND: Final = 1_000.0
LARGE_AREA_HA: Final = 1_000_000.0
"""From this class area on, the summary tables count thousands of hectares."""
MAX_SHOWN_CHANGE: Final = 999.0
CHART_PAD_IN: Final = 0.35
TITLE_LINES: Final = 1.6
TICK_LINES: Final = 2.4
LEGEND_LINES: Final = 2.8
CLASS_NAME_ROOM_IN: Final = 2.2
SHARES_FRACTION: Final = 0.5


def legend_language(lang: Language) -> LegendLanguage:
    """Legend names in the language of the report."""
    return "pt" if lang is Language.PT_BR else "en"


def area_unit(result: LandCoverResult) -> tuple[float, str]:
    """Divisor and label key of the area tables: thousands of hectares for large units.

    State-sized numbers (``23.299.632 > 22.379.476``) do not fit the column of
    an A3 sheet; ``23.300 > 22.379`` in thousand hectares does.
    """
    largest = max(
        (row.area_ha for table in result.tables.values() for row in table.rows), default=0.0
    )
    return (THOUSAND, "unit_thousand_ha") if largest >= LARGE_AREA_HA else (1.0, "unit_ha")


def _share(part: float, whole: float, lang: Language) -> str:
    return f"{format_number(PERCENT * part / whole if whole > 0 else 0.0, lang, 1)}%"


def _hectares(value: float, lang: Language, decimals: int = 1) -> str:
    return f"{format_number(value, lang, decimals)} ha"


def class_legend_panel(
    result: LandCoverResult, year: int, legend: ClassLegend, lang: Language, note: str | None
) -> LegendPanel:
    """Legend of a map page: each class with its area and share, largest first.

    Classes beyond :data:`MAX_LEGEND_ITEMS`, or under :data:`MIN_LISTED_SHARE`
    of the mapped area, are summed in one "other classes" line.
    """
    names = legend_language(lang)
    table = result.table(year).sorted_by_area()
    mapped = table.total_area_ha
    items: list[LegendItem] = []
    others: list[float] = []
    for row in table.rows:
        listed = len(items) < MAX_LEGEND_ITEMS and (
            mapped <= 0 or row.area_ha / mapped >= MIN_LISTED_SHARE
        )
        if not listed:
            others.append(row.area_ha)
            continue
        text = (
            f"{legend.name(row.class_id, names)} - {_share(row.area_ha, mapped, lang)} "
            f"({_hectares(row.area_ha, lang, 0)})"
        )
        items.append(
            LegendItem(
                text, Symbol.FILL, facecolor=legend.color(row.class_id), edgecolor=EDGE_COLOR
            )
        )
    if others:
        total = math.fsum(others)
        text = (
            f"{label('other_classes', lang)} ({len(others)}) - {_share(total, mapped, lang)} "
            f"({_hectares(total, lang, 0)})"
        )
        items.append(LegendItem(text, Symbol.FILL, facecolor=OTHER_COLOR, edgecolor=EDGE_COLOR))
    return LegendPanel(heading=label("land_cover_classes", lang), items=tuple(items), note=note)


def statistics_panel(
    result: LandCoverResult, year: int, legend: ClassLegend, lang: Language, map_crs: str
) -> TablePanel:
    """Statistics of a map page: unit, year, mapped area, level-1 shares, change since the start."""
    names = legend_language(lang)
    mapped = result.mapped_area_ha(year)
    groups = result.group_areas(year, legend)
    rows: list[tuple[str, str]] = [
        (label("unit", lang), result.unit.label),
        (label("year", lang), f"{year} ({result.edition})"),
        (label("unit_area", lang), _hectares(result.region_area_ha, lang)),
        (
            label("mapped_area", lang),
            f"{_hectares(mapped, lang)} ({_share(mapped, result.region_area_ha, lang)})",
        ),
    ]
    for group in legend.groups:
        rows.append((group.name(names), _share(groups.get(group.id, 0.0), mapped, lang)))
    native = result.group_share(year, legend, NATIVE_VEGETATION_GROUPS)
    rows.append((label("native_vegetation", lang), f"{format_number(PERCENT * native, lang, 1)}%"))
    if result.transition_years is not None and year == result.transition_years[1]:
        first = result.transition_years[0]
        changed = result.changed_area_ha()
        rows.append(
            (
                label("changed_area", lang),
                f"{_hectares(changed, lang)} {label('since', lang)} {first} "
                f"({_share(changed, mapped, lang)})",
            )
        )
    rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def areas_panel(result: LandCoverResult, legend: ClassLegend, lang: Language) -> TablePanel:
    """Area of the largest classes in the first and last year, with the relative change."""
    names = legend_language(lang)
    divisor, unit = area_unit(result)
    first, last = result.years[0], result.years[-1]

    def area(value: float) -> str:
        return format_number(value / divisor, lang, 0)

    rows: list[tuple[str, str]] = []
    class_ids = result.class_ids()
    for class_id in class_ids[:MAX_TABLE_CLASSES]:
        start, end = result.area_ha(first, class_id), result.area_ha(last, class_id)
        if first == last:
            value = area(end)
        else:
            change = f" ({_signed_percent(start, end, lang)})" if start > 0 else ""
            value = f"{area(start)} > {area(end)}{change}"
        rows.append((legend.name(class_id, names), value))
    rest = class_ids[MAX_TABLE_CLASSES:]
    if rest:
        start = math.fsum(result.area_ha(first, class_id) for class_id in rest)
        end = math.fsum(result.area_ha(last, class_id) for class_id in rest)
        value = area(end) if first == last else f"{area(start)} > {area(end)}"
        rows.append((f"{label('other_classes', lang)} ({len(rest)})", value))
    heading = label("areas_by_class", lang).format(unit=label(unit, lang))
    if first != last:
        heading = f"{heading} {first} > {last}"
    return TablePanel(heading=heading, rows=tuple(rows))


def _signed_percent(start: float, end: float, lang: Language) -> str:
    """Relative change, capped at ``>+999%`` (a class that appears from almost nothing)."""
    change = PERCENT * (end - start) / start
    if change > MAX_SHOWN_CHANGE:
        return f">+{format_number(MAX_SHOWN_CHANGE, lang, 0)}%"
    sign = "+" if change > 0 else ""
    return f"{sign}{format_number(change, lang, 1)}%"


def transitions_panel(
    result: LandCoverResult, legend: ClassLegend, lang: Language
) -> TablePanel | None:
    """The largest class changes between the transition years, ``None`` without transitions."""
    if result.transition_years is None:
        return None
    names = legend_language(lang)
    first, last = result.transition_years
    divisor, unit = area_unit(result)
    changes = result.changes(MAX_TRANSITIONS)
    rows = tuple(
        (
            f"{legend.name(item.from_id, names)} > {legend.name(item.to_id, names)}",
            format_number(item.area_ha / divisor, lang, 0),
        )
        for item in changes
    )
    heading = label("main_transitions", lang).format(unit=label(unit, lang))
    heading = f"{heading} {first} > {last}"
    if not rows:
        rows = ((label("no_change", lang), "-"),)
    return TablePanel(heading=heading, rows=rows)


def notes_panel(
    result: LandCoverResult, dataset: ClassificationDataset, lang: Language
) -> TablePanel:
    """Notes of the summary: how areas were measured, then any caveat of the analysis.

    Caveats are rebuilt from the result in the report language (years with a
    poorly mapped share of the unit, classes outside the legend).
    """
    notes = [label("note_method", lang).format(scale=format_number(dataset.scale_m, lang, 0))]
    notes += [
        label("note_poorly_mapped", lang).format(
            year=year, share=f"{format_number(PERCENT * result.mapped_share(year), lang, 1)}%"
        )
        for year in result.poorly_mapped_years()
    ]
    unknown = result.unknown_classes(dataset.legend)
    if unknown:
        notes.append(
            label("note_unknown_classes", lang).format(
                edition=dataset.edition, classes=", ".join(map(str, unknown))
            )
        )
    rows = tuple((str(number), text) for number, text in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


def style_axes(ax: Axes, style: SheetStyle, title: str) -> None:
    """Chart look of the reports: bold title on the left, light grid, no top or right spine."""
    ax.set_title(
        title,
        loc="left",
        fontsize=style.heading_size,
        fontfamily=style.family,
        fontweight="bold",
        color=TEXT_COLOR,
        pad=style.padding_pt,
    )
    ax.set_facecolor(style.panel_color)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID_COLOR)
    ax.tick_params(labelsize=style.tick_size, colors=TEXT_COLOR, length=3)
    for text in (*ax.get_xticklabels(), *ax.get_yticklabels()):
        text.set_fontfamily(style.family)


def draw_group_shares(  # noqa: PLR0913 - the legend offset comes from the page layout
    ax: Axes,
    result: LandCoverResult,
    legend: ClassLegend,
    style: SheetStyle,
    lang: Language,
    *,
    legend_offset: float = 0.08,
) -> None:
    """Stacked bars: share of each level-1 class of the mapped area, one bar per year.

    The legend sits under the year labels, ``legend_offset`` axes heights below the axes.
    """
    names = legend_language(lang)
    years = list(result.years)
    positions = list(range(len(years)))
    bottoms = [0.0] * len(years)
    shares_by_year = []
    for year in years:
        mapped = result.mapped_area_ha(year)
        areas = result.group_areas(year, legend)
        shares_by_year.append(
            {key: PERCENT * value / mapped if mapped > 0 else 0.0 for key, value in areas.items()}
        )
    width = 0.62
    for group in legend.groups:
        values = [shares[group.id] for shares in shares_by_year]
        ax.bar(
            positions,
            values,
            width,
            bottom=bottoms,
            color=group.color,
            edgecolor=EDGE_COLOR,
            linewidth=0.4,
            label=group.name(names),
            zorder=3,
        )
        if len(years) <= MAX_LABELED_YEARS:
            for x, value, bottom in zip(positions, values, bottoms, strict=True):
                if value >= MIN_SEGMENT_LABEL:
                    ax.text(
                        x,
                        bottom + value / 2,
                        f"{format_number(value, lang, 0)}%",
                        ha="center",
                        va="center",
                        fontsize=style.small_size,
                        fontfamily=style.family,
                        color=TEXT_COLOR,
                        zorder=4,
                    )
        bottoms = [bottom + value for bottom, value in zip(bottoms, values, strict=True)]
    step = max(1, math.ceil(len(years) / MAX_LABELED_YEARS))
    ax.set_xticks(positions[::step], [str(year) for year in years[::step]])
    ax.set_xlim(-0.6, len(years) - 0.4)
    ax.set_ylim(0, PERCENT)
    ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.5, zorder=0)
    style_axes(ax, style, label("share_by_group", lang))
    handles = [
        Patch(facecolor=group.color, edgecolor=EDGE_COLOR, linewidth=0.4, label=group.name(names))
        for group in legend.groups
    ]
    ax.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -legend_offset),
        ncol=len(handles),
        frameon=False,
        fontsize=style.small_size,
        prop={"family": style.family, "size": style.small_size},
    )


def draw_net_change(
    ax: Axes, result: LandCoverResult, legend: ClassLegend, style: SheetStyle, lang: Language
) -> None:
    """Horizontal bars: net change per class between the first and last year.

    With a single year, the bars show the area of each class instead.
    """
    names = legend_language(lang)
    first, last = result.years[0], result.years[-1]
    if first == last:
        values = {class_id: result.area_ha(last, class_id) for class_id in result.class_ids()}
        title = f"{label('area_by_class_chart', lang)}, {last}"
    else:
        values = {
            class_id: result.area_ha(last, class_id) - result.area_ha(first, class_id)
            for class_id in result.class_ids()
        }
        title = f"{label('net_change', lang)}, {first} > {last}"
    ranked = sorted(
        ((class_id, value) for class_id, value in values.items() if value != 0),
        key=lambda item: (-abs(item[1]), item[0]),
    )[:MAX_CHANGE_BARS]
    ranked.sort(key=lambda item: item[1])
    style_axes(ax, style, title)
    if not ranked:
        ax.set_xticks([])
        ax.set_yticks([])
        ax.text(
            0.5,
            0.5,
            label("no_change", lang),
            transform=ax.transAxes,
            ha="center",
            va="center",
            fontsize=style.body_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
        )
        return
    positions = list(range(len(ranked)))
    amounts = [value for _, value in ranked]
    ax.barh(
        positions,
        amounts,
        0.6,
        color=[legend.color(class_id) for class_id, _ in ranked],
        edgecolor=EDGE_COLOR,
        linewidth=0.4,
        zorder=3,
    )
    ax.set_yticks(positions, [legend.name(class_id, names) for class_id, _ in ranked])
    for text in ax.get_yticklabels():
        text.set_fontfamily(style.family)
    ax.axvline(0, color=TEXT_COLOR, linewidth=0.8, zorder=4)
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.5, zorder=0)
    span = max(abs(value) for value in amounts)
    left = min(0.0, *amounts)
    right = max(0.0, *amounts)
    margin = 0.28 * span
    ax.set_xlim(
        left - (margin if left < 0 else 0.02 * span), right + (margin if right > 0 else 0.02 * span)
    )
    ax.xaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    for y, value in zip(positions, amounts, strict=True):
        sign = "+" if value > 0 and first != last else ""
        ax.text(
            value + (0.015 * span if value >= 0 else -0.015 * span),
            y,
            f"{sign}{format_number(value, lang, 0)}",
            ha="left" if value >= 0 else "right",
            va="center",
            fontsize=style.small_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
            zorder=5,
        )


@dataclass(frozen=True, slots=True)
class SummaryBoxes:
    """Where the two charts of the summary page go, and where the shares legend sits.

    Attributes:
        shares: Axes of the level-1 shares (stacked bars).
        changes: Axes of the net change per class (horizontal bars).
        legend_offset: Top of the shares legend below its axes, in axes heights.
    """

    shares: PanelBox
    changes: PanelBox
    legend_offset: float


def summary_boxes(panel: PanelBox, style: SheetStyle, type_scale: float) -> SummaryBoxes:
    """Split the map panel between the two charts, leaving room for every text around them.

    Each chart has its title above it and tick labels below; the shares chart
    also has its legend under the tick labels, and the change chart needs room
    on the left for class names.
    """
    pad = CHART_PAD_IN * type_scale
    title = (TITLE_LINES * style.heading_size + style.padding_pt) / POINTS_PER_INCH
    ticks = TICK_LINES * style.tick_size / POINTS_PER_INCH
    legend = LEGEND_LINES * style.small_size / POINTS_PER_INCH
    names = CLASS_NAME_ROOM_IN * type_scale
    width = panel.width - 2 * pad
    usable = panel.height - 3 * pad - 2 * title - 2 * ticks - legend
    shares_height = SHARES_FRACTION * usable
    changes_height = usable - shares_height
    shares_bottom = panel.top - pad - title - shares_height
    changes_bottom = panel.bottom + pad + ticks
    return SummaryBoxes(
        shares=PanelBox(panel.left + pad, shares_bottom, width, shares_height),
        changes=PanelBox(panel.left + pad + names, changes_bottom, width - names, changes_height),
        legend_offset=ticks / shares_height,
    )


def render_summary(
    result: LandCoverResult,
    legend: ClassLegend,
    sheet: MapSheet,
    panels: Sequence[SidePanel],
) -> tuple[Figure, float]:
    """Draw the summary page: the two charts in the map panel, ``panels`` in the column.

    Returns:
        The figure and the font scale used in the column.
    """
    figure, page, boxes = sheet.new_page()
    style, lang = sheet.style, sheet.lang
    layout = summary_boxes(boxes.map_panel, style, sheet.paper.type_scale)
    shares = sheet.add_axes(figure, layout.shares)
    changes = sheet.add_axes(figure, layout.changes)
    draw_group_shares(shares, result, legend, style, lang, legend_offset=layout.legend_offset)
    draw_net_change(changes, result, legend, style, lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale
