"""Pages of the raster theme reports: a map of the classes, then a summary with charts.

Every theme of :mod:`geosuite.domain.themes` is drawn with the same pieces:

* the **map page** reuses :class:`~geosuite.rendering.layout.MapSheet` with a
  :class:`~geosuite.rendering.raster.ClassRasterLayer`; this module adds its
  legend (each class with its area and share) and its statistics (the
  distribution of the variable, the other variables, totals, the dominant
  class);
* the **summary page** holds one or two charts in the map panel, chosen by
  the theme (:attr:`~geosuite.domain.themes.base.Theme.summary_charts`):

  ============== ======================================================
  ``classes``    share of each class, as horizontal bars
  ``distribution`` area histogram of the variable, colored by class
  ``series:<k>`` a series of the plan (rain per month, carbon per year)
  ``scenes``     Sentinel-2 scenes per month, all and clear
  ``totals``     totals of the plan (people within 1 km, 500 m...)
  ============== ======================================================

  and, in the column, the area of each class, the statistics and the notes.

Colors are the legend colors of the theme, so a class looks the same on the
map, in the legend and in the charts.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Final

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.patches import Patch
from matplotlib.ticker import MaxNLocator

from geosuite.domain.layers import class_of
from geosuite.domain.statistics import AreaHistogram, SceneCount, VariableSummary
from geosuite.domain.themes.base import MONTH_NAMES, Text, Theme, ThemePlan, Variable, text
from geosuite.domain.themes.results import (
    MIN_MAPPED_SHARE,
    ThemeResult,
    ThemeSeries,
    ThemeTotal,
)
from geosuite.rendering.labels import Language, format_number, label
from geosuite.rendering.land_cover import (
    EDGE_COLOR,
    GRID_COLOR,
    LARGE_AREA_HA,
    OTHER_COLOR,
    PERCENT,
    TEXT_COLOR,
    THOUSAND,
    legend_language,
    style_axes,
)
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

DISTRIBUTION_BARS: Final = 48
"""Bars of the distribution chart, between the 0.5th and the 99.5th percentile."""
LOW_QUANTILE: Final = 0.005
HIGH_QUANTILE: Final = 0.995
MAX_VALUE_LABELS: Final = 16
"""Bar charts with more bars than this carry no value over each bar."""
MAX_TICK_LABELS: Final = 16
MEGATONNE: Final = 1_000_000.0
SERIES_COLOR: Final = "#4c72b0"
CLEAR_COLOR: Final = "#1a9850"
ALL_SCENES_COLOR: Final = "#d9d9d9"
TOTALS_COLOR: Final = "#de2d26"
CHART_PAD_IN: Final = 0.35
TITLE_LINES: Final = 1.6
TICK_LINES: Final = 2.6
LEGEND_LINES: Final = 2.4
NAME_ROOM_IN: Final = 2.4
"""Room on the left of horizontal bar charts for class names (A3, scaled with the paper)."""
NUMBER_ROOM_IN: Final = 0.7
"""Room on the left of vertical bar charts for the numbers of the axis."""
HORIZONTAL: Final = frozenset({"classes", "totals"})
type ColorOf = Callable[[float], str]
"""Color of a value of a series."""
WITH_LEGEND: Final = frozenset({"scenes"})


def unit_suffix(unit: str) -> str:
    """How a unit follows a number: ``12%``, ``21 °C``, ``850 m``, ``0.45`` (no unit)."""
    if not unit:
        return ""
    return unit if unit == "%" else f" {unit}"


def value_text(value: float, decimals: int, unit: str, lang: Language) -> str:
    """A value with its unit: ``18,4%``, ``1.450 mm``."""
    return f"{format_number(value, lang, decimals)}{unit_suffix(unit)}"


def total_text(value: float, unit: Text, lang: Language) -> str:
    """A total: tonnes as megatonnes from 1 Mt on, anything else as a whole number.

    Example:
        >>> from geosuite.rendering.labels import Language
        >>> total_text(2_637_000_000.0, ("t", "t"), Language.PT_BR)
        '2.637,00 Mt'
        >>> total_text(12_345.4, ("pessoas", "people"), Language.EN)
        '12,345 people'
    """
    name = text(unit, legend_language(lang))
    if name == "t" and value >= MEGATONNE:
        return f"{format_number(value / MEGATONNE, lang, 2)} Mt"
    return f"{format_number(value, lang, 0)} {name}"


def _share(part: float, whole: float, lang: Language) -> str:
    return f"{format_number(PERCENT * part / whole if whole > 0 else 0.0, lang, 1)}%"


def share_base(result: ThemeResult, theme: Theme) -> float:
    """Area the class shares refer to: the mapped area, or the unit for partial themes."""
    return result.mapped_area_ha if theme.covers_unit else result.region_area_ha


def variables_of(plan: ThemePlan) -> dict[str, Variable]:
    """Every variable of a plan, by key (main first)."""
    plans = ([plan.main] if plan.main is not None else []) + list(plan.extras)
    return {item.variable.key: item.variable for item in plans}


def theme_legend_panel(
    result: ThemeResult, theme: Theme, lang: Language, note: str | None
) -> LegendPanel:
    """Legend of the map page: every class of the legend, with its area and share.

    Classes found in the data but not in the legend are summed in one line.
    """
    names = legend_language(lang)
    whole = share_base(result, theme)
    items: list[LegendItem] = []
    for item in theme.legend.classes:
        area = result.area_ha(item.id)
        entry = (
            f"{item.name(names)} - {_share(area, whole, lang)} ({format_number(area, lang, 0)} ha)"
        )
        items.append(LegendItem(entry, Symbol.FILL, facecolor=item.color, edgecolor=EDGE_COLOR))
    unknown = [row for row in result.classes.rows if row.class_id not in theme.legend]
    if unknown:
        area = math.fsum(row.area_ha for row in unknown)
        entry = (
            f"{label('other_classes', lang)} ({len(unknown)}) - {_share(area, whole, lang)} "
            f"({format_number(area, lang, 0)} ha)"
        )
        items.append(LegendItem(entry, Symbol.FILL, facecolor=OTHER_COLOR, edgecolor=EDGE_COLOR))
    return LegendPanel(heading=text(theme.classes_heading, names), items=tuple(items), note=note)


def _variable_rows(
    summary: VariableSummary,
    variable: Variable,
    lang: Language,
    *,
    main: bool,
    with_total: bool = True,
) -> list[tuple[str, str]]:
    names = legend_language(lang)
    unit, decimals = variable.unit_in(names), variable.decimals

    def show(value: float) -> str:
        return value_text(value, decimals, unit, lang)

    top = f"{show(summary.maximum)}{'+' if summary.open_top else ''}"
    to = label("to", lang)
    if not main:
        return [
            (
                text(variable.name, names),
                f"{show(summary.mean)} ({label('mean_word', lang)}); {show(summary.minimum)} "
                f"{to} {top}",
            )
        ]
    rows = [
        (text(variable.name, names), f"{show(summary.mean)} ({label('mean_word', lang)})"),
        (
            label("median_range", lang),
            f"{show(summary.median)} ({show(summary.p10)} {to} {show(summary.p90)})",
        ),
        (label("min_max", lang), f"{show(summary.minimum)} {to} {top}"),
    ]
    if summary.total is not None and variable.total_unit is not None and with_total:
        rows.append((label("total", lang), total_text(summary.total, variable.total_unit, lang)))
    return rows


def theme_statistics_panel(
    result: ThemeResult, theme: Theme, lang: Language, map_crs: str | None = None
) -> TablePanel:
    """Statistics: unit, period, coverage, the variables, totals, dominant class, scale, CRS."""
    names = legend_language(lang)
    rows: list[tuple[str, str]] = [(label("unit", lang), result.unit.label)]
    period = theme.describe_period(result.period)
    if period is not None:
        rows.append((label("period", lang), period))
    rows += [
        (label("unit_area", lang), f"{format_number(result.region_area_ha, lang, 1)} ha"),
        (
            text(theme.coverage_label, names),
            f"{format_number(result.mapped_area_ha, lang, 1)} ha "
            f"({_share(result.mapped_area_ha, result.region_area_ha, lang)})",
        ),
    ]
    variables = variables_of(theme.plan(result.period))
    for position, summary in enumerate(result.statistics):
        variable = variables.get(summary.variable)
        if variable is not None:
            rows += _variable_rows(
                summary, variable, lang, main=position == 0, with_total=not result.totals
            )
    rows += [
        (
            text((total.name_pt, total.name_en), names),
            total_text(total.value, (total.unit_pt, total.unit_en), lang),
        )
        for total in result.totals
    ]
    dominant = result.dominant()
    if dominant is not None:
        rows.append(
            (
                label("dominant_class", lang),
                f"{theme.legend.name(dominant.class_id, names)} "
                f"({_share(dominant.area_ha, share_base(result, theme), lang)})",
            )
        )
    rows.append(
        (label("analysis_scale", lang), f"{format_number(result.analysis_scale_m, lang, 0)} m")
    )
    if map_crs is not None:
        rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def theme_areas_panel(result: ThemeResult, theme: Theme, lang: Language) -> TablePanel:
    """Area and share of each class present, in legend order (thousand ha for large units)."""
    names = legend_language(lang)
    largest = max((row.area_ha for row in result.classes.rows), default=0.0)
    divisor, unit = (THOUSAND, "unit_thousand_ha") if largest >= LARGE_AREA_HA else (1.0, "unit_ha")
    whole = share_base(result, theme)
    present = {row.class_id for row in result.classes.rows}
    order = [item.id for item in theme.legend.classes if item.id in present]
    order += sorted(present - set(order))
    rows = tuple(
        (
            theme.legend.name(class_id, names),
            f"{format_number(result.area_ha(class_id) / divisor, lang, 0)} "
            f"({_share(result.area_ha(class_id), whole, lang)})",
        )
        for class_id in order
    )
    heading = label("areas_by_class", lang).format(unit=label(unit, lang))
    return TablePanel(heading=heading, rows=rows or ((label("no_data", lang), "-"),))


def theme_notes_panel(result: ThemeResult, theme: Theme, lang: Language) -> TablePanel:
    """Notes: the theme's method, how areas were measured, and the caveats of this unit."""
    names = legend_language(lang)
    notes = [text(note, names) for note in theme.notes]
    width = result.histogram.binning.width if result.histogram is not None else None
    variables = variables_of(theme.plan(result.period))
    main = next(iter(variables.values()), None)
    step = "-" if width is None or main is None else value_text(width, 2, main.unit_in(names), lang)
    notes.append(
        label("note_theme_method", lang).format(
            scale=format_number(result.analysis_scale_m, lang, 0), width=step
        )
    )
    if theme.covers_unit and result.classes.rows and result.mapped_share < MIN_MAPPED_SHARE:
        notes.append(
            label("note_gap", lang).format(
                share=f"{format_number(PERCENT * result.mapped_share, lang, 1)}%"
            )
        )
    for summary in result.statistics:
        variable = variables.get(summary.variable)
        if summary.open_top and variable is not None:
            notes.append(
                label("note_open_top", lang).format(
                    value=value_text(
                        summary.maximum, variable.decimals, variable.unit_in(names), lang
                    )
                )
            )
    unknown = sorted(
        row.class_id for row in result.classes.rows if row.class_id not in theme.legend
    )
    if unknown:
        notes.append(
            label("note_unknown_classes", lang).format(
                edition=theme.source.edition, classes=", ".join(map(str, unknown))
            )
        )
    rows = tuple((str(number), note) for number, note in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


# -- charts -----------------------------------------------------------------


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


def _bar_value(  # noqa: PLR0913 - position, text and look of one label
    ax: Axes, x: float, y: float, value: str, style: SheetStyle, *, horizontal: bool
) -> None:
    ax.text(
        x,
        y,
        value,
        ha="left" if horizontal else "center",
        va="center" if horizontal else "bottom",
        fontsize=style.small_size,
        fontfamily=style.family,
        color=TEXT_COLOR,
        zorder=5,
    )


def draw_class_shares(
    ax: Axes, result: ThemeResult, theme: Theme, style: SheetStyle, lang: Language
) -> None:
    """Horizontal bars: share of each legend class, first class on top."""
    names = legend_language(lang)
    title = label("share_of_mapped" if theme.covers_unit else "share_of_unit", lang)
    style_axes(ax, style, title)
    whole = share_base(result, theme)
    if whole <= 0 or not result.classes.rows:
        _empty(ax, style, lang)
        return
    classes = list(theme.legend.classes)
    shares = [PERCENT * result.area_ha(item.id) / whole for item in classes]
    positions = list(range(len(classes)))[::-1]
    ax.barh(
        positions,
        shares,
        0.62,
        color=[item.color for item in classes],
        edgecolor=EDGE_COLOR,
        linewidth=0.4,
        zorder=3,
    )
    ax.set_yticks(positions, [item.name(names) for item in classes])
    for tick in ax.get_yticklabels():
        tick.set_fontfamily(style.family)
    top = max(shares)
    ax.set_xlim(0, max(top * 1.22, 1.0))
    ax.xaxis.set_major_formatter(lambda value, _position: f"{format_number(value, lang, 0)}%")
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.5, zorder=0)
    for y, share in zip(positions, shares, strict=True):
        _bar_value(
            ax,
            share + 0.01 * max(top, 1.0),
            y,
            f"{format_number(share, lang, 1)}%",
            style,
            horizontal=True,
        )


def distribution_bars(histogram: AreaHistogram) -> list[tuple[float, float, float]]:
    """``(lower, upper, share %)`` of up to :data:`DISTRIBUTION_BARS` bars of a histogram.

    The bars cover the 0.5th to 99.5th percentile, so a few extreme pixels do
    not squeeze the rest of the chart; bins outside go to the first and last bar.
    """
    binning = histogram.binning
    low = binning.bin_of(histogram.quantile(LOW_QUANTILE))
    high = binning.bin_of(histogram.quantile(HIGH_QUANTILE))
    span = high - low + 1
    per_bar = max(1, math.ceil(span / DISTRIBUTION_BARS))
    total = histogram.total_m2
    bars: dict[int, float] = {}
    for index, area in histogram.areas_m2.items():
        position = (min(max(index, low), high) - low) // per_bar
        bars[position] = bars.get(position, 0.0) + area
    count = math.ceil(span / per_bar)
    return [
        (
            binning.lower(low + position * per_bar),
            binning.upper(min(low + (position + 1) * per_bar - 1, high)),
            PERCENT * bars.get(position, 0.0) / total,
        )
        for position in range(count)
    ]


def draw_distribution(
    ax: Axes, result: ThemeResult, theme: Theme, style: SheetStyle, lang: Language
) -> None:
    """Bars of the area histogram of the main variable, colored by class, with the median."""
    names = legend_language(lang)
    plan = theme.plan(result.period)
    variable = plan.main.variable if plan.main is not None else None
    histogram = result.histogram
    name = text(variable.name, names) if variable is not None else theme.key
    style_axes(ax, style, label("distribution", lang).format(name=name))
    if variable is None or histogram is None or histogram.is_empty:
        _empty(ax, style, lang)
        return
    bars = distribution_bars(histogram)
    breaks = plan.breaks or ()
    colors = [theme.legend.color(class_of((low + high) / 2, breaks)) for low, high, _ in bars]
    ax.bar(
        [low for low, _, _ in bars],
        [share for _, _, share in bars],
        [high - low for low, high, _ in bars],
        align="edge",
        color=colors,
        edgecolor=EDGE_COLOR,
        linewidth=0.3,
        zorder=3,
    )
    median = histogram.quantile(0.5)
    median_text = value_text(median, variable.decimals, variable.unit_in(names), lang)
    ax.axvline(median, color=TEXT_COLOR, linewidth=0.9, linestyle="--", zorder=4)
    ax.text(
        median,
        ax.get_ylim()[1] * 0.97,
        f" {label('median_line', lang)} {median_text}",
        ha="left",
        va="top",
        fontsize=style.small_size,
        fontfamily=style.family,
        color=TEXT_COLOR,
        zorder=5,
    )
    ax.xaxis.set_major_formatter(
        lambda value, _position: value_text(
            value, max(0, variable.decimals - 1), variable.unit_in(names), lang
        )
    )
    ax.yaxis.set_major_formatter(lambda value, _position: f"{format_number(value, lang, 0)}%")
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.5, zorder=0)


def series_colors(theme: Theme, plan: ThemePlan, key: str) -> ColorOf | None:
    """Class colors for a series of the main variable (yearly rain, carbon), else ``None``."""
    chosen = next((item for item in plan.series if item.key == key), None)
    if chosen is None or plan.main is None or plan.breaks is None:
        return None
    if chosen.variable != plan.main.variable:
        return None
    breaks = plan.breaks
    return lambda value: theme.legend.color(class_of(value, breaks))


def draw_series(
    ax: Axes,
    series: ThemeSeries,
    style: SheetStyle,
    lang: Language,
    *,
    color_of: ColorOf | None = None,
) -> None:
    """Bars of a series (one per year or month), with its mean as a dashed line.

    Args:
        ax: Chart axes.
        series: The series.
        style: Sheet style.
        lang: Language.
        color_of: Color of a value (the class colors of the map); one color when ``None``.
    """
    names = legend_language(lang)
    style_axes(ax, style, series.title_pt if names == "pt" else series.title_en)
    points = [(point, point.mean) for point in series.points if point.mean is not None]
    if not points:
        _empty(ax, style, lang)
        return
    values = [value for _, value in points]
    colors = [color_of(value) if color_of is not None else SERIES_COLOR for value in values]
    positions = list(range(len(points)))
    ax.bar(positions, values, 0.68, color=colors, edgecolor=EDGE_COLOR, linewidth=0.4, zorder=3)
    mean = math.fsum(values) / len(values)
    ax.axhline(mean, color=TEXT_COLOR, linewidth=0.9, linestyle="--", zorder=4)
    labels = [point.label_pt if names == "pt" else point.label_en for point, _ in points]
    step = max(1, math.ceil(len(labels) / MAX_TICK_LABELS))
    ax.set_xticks(positions[::step], labels[::step])
    ax.set_xlim(-0.6, len(points) - 0.4)
    low, high = min(0.0, *values), max(0.0, *values)
    span = (high - low) or 1.0
    ax.set_ylim(low - 0.08 * span if low < 0 else 0.0, high + 0.18 * span)
    if len(points) <= MAX_VALUE_LABELS:
        for x, value in zip(positions, values, strict=True):
            text_value = format_number(value, lang, series.decimals)
            _bar_value(ax, x, max(value, 0.0), text_value, style, horizontal=False)
    ax.text(
        0.995,
        mean,
        f"{label('period_mean', lang)} {value_text(mean, series.decimals, series.unit, lang)} ",
        transform=ax.get_yaxis_transform(),
        ha="right",
        va="bottom",
        fontsize=style.small_size,
        fontfamily=style.family,
        color=TEXT_COLOR,
        zorder=5,
    )
    ax.yaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.5, zorder=0)


def draw_scenes(  # noqa: PLR0913 - the chosen month and threshold are part of the picture
    ax: Axes,
    scenes: Sequence[SceneCount],
    style: SheetStyle,
    lang: Language,
    *,
    year: int,
    month: int | None,
    max_cloud: float,
) -> None:
    """Grouped bars: scenes of each month over the unit, and those under the cloud threshold."""
    names = legend_language(lang)
    style_axes(ax, style, label("scene_availability", lang).format(year=year))
    if not scenes:
        _empty(ax, style, lang)
        return
    positions = [count.month for count in scenes]
    width = 0.38
    ax.bar(
        [x - width / 2 for x in positions],
        [count.scenes for count in scenes],
        width,
        color=ALL_SCENES_COLOR,
        edgecolor=EDGE_COLOR,
        linewidth=0.3,
        zorder=3,
    )
    ax.bar(
        [x + width / 2 for x in positions],
        [count.clear for count in scenes],
        width,
        color=CLEAR_COLOR,
        edgecolor=EDGE_COLOR,
        linewidth=0.3,
        zorder=3,
    )
    ax.set_xticks(positions, [text(MONTH_NAMES[x - 1], names) for x in positions])
    ax.set_xlim(0.4, len(MONTH_NAMES) + 0.6)
    top = max((count.scenes for count in scenes), default=0)
    ax.set_ylim(0, max(top, 1) * 1.2)
    if month is not None:
        ax.axvspan(month - 0.5, month + 0.5, color=CLEAR_COLOR, alpha=0.12, zorder=1)
        ax.text(
            month,
            max(top, 1) * 1.17,
            label("chosen_month", lang),
            ha="center",
            va="top",
            fontsize=style.small_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
            zorder=5,
        )
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.yaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    ax.grid(axis="y", color=GRID_COLOR, linewidth=0.5, zorder=0)
    handles = [
        Patch(facecolor=ALL_SCENES_COLOR, edgecolor=EDGE_COLOR, label=label("scenes_all", lang)),
        Patch(
            facecolor=CLEAR_COLOR,
            edgecolor=EDGE_COLOR,
            label=label("scenes_clear", lang).format(cloud=format_number(max_cloud, lang, 0)),
        ),
    ]
    figure = ax.get_figure(root=True)
    figure_height = figure.get_size_inches()[1] if figure is not None else 1.0
    axes_height = max(ax.get_position().height * figure_height, 1e-6)
    offset = TICK_LINES * style.tick_size / POINTS_PER_INCH / axes_height
    ax.legend(
        handles=handles,
        loc="upper center",
        bbox_to_anchor=(0.5, -offset),
        ncol=2,
        frameon=False,
        prop={"family": style.family, "size": style.small_size},
    )


def draw_totals(ax: Axes, totals: Sequence[ThemeTotal], style: SheetStyle, lang: Language) -> None:
    """Horizontal bars of the totals, first total on top."""
    names = legend_language(lang)
    unit = text((totals[0].unit_pt, totals[0].unit_en), names) if totals else ""
    style_axes(ax, style, label("totals_chart", lang).format(unit=unit))
    if not totals:
        _empty(ax, style, lang)
        return
    values = [total.value for total in totals]
    positions = list(range(len(totals)))[::-1]
    ax.barh(
        positions, values, 0.6, color=TOTALS_COLOR, edgecolor=EDGE_COLOR, linewidth=0.4, zorder=3
    )
    ax.set_yticks(positions, [text((total.name_pt, total.name_en), names) for total in totals])
    for tick in ax.get_yticklabels():
        tick.set_fontfamily(style.family)
    top = max(*values, 1.0)
    ax.set_xlim(0, top * 1.25)
    ax.xaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.5, zorder=0)
    for y, value in zip(positions, values, strict=True):
        _bar_value(ax, value + 0.01 * top, y, format_number(value, lang, 0), style, horizontal=True)


def draw_chart(  # noqa: PLR0913, PLR0917 - the chart name picks what is drawn
    name: str,
    ax: Axes,
    result: ThemeResult,
    theme: Theme,
    style: SheetStyle,
    lang: Language,
) -> None:
    """Draw the summary chart ``name`` (see the module docstring).

    Raises:
        ValueError: If the chart name is unknown.
    """
    if name == "classes":
        draw_class_shares(ax, result, theme, style, lang)
    elif name == "distribution":
        draw_distribution(ax, result, theme, style, lang)
    elif name == "scenes":
        period = result.period
        year = period.last if period is not None else 0
        month = period.month if period is not None else None
        threshold = scene_threshold(theme)
        draw_scenes(ax, result.scenes, style, lang, year=year, month=month, max_cloud=threshold)
    elif name == "totals":
        draw_totals(ax, result.totals, style, lang)
    elif name.startswith("series:"):
        key = name.removeprefix("series:")
        series = result.series_of(key)
        if series is None:
            style_axes(ax, style, key)
            _empty(ax, style, lang)
            return
        colors = series_colors(theme, theme.plan(result.period), key)
        draw_series(ax, series, style, lang, color_of=colors)
    else:
        raise ValueError(f"Unknown summary chart {name!r}")


def scene_threshold(theme: Theme) -> float:
    """Cloud threshold of a theme that counts scenes (0 for the others)."""
    plan = theme.scene_plan(None)
    return 0.0 if plan is None else plan.max_cloud


def chart_boxes(
    panel: PanelBox, charts: Sequence[str], style: SheetStyle, type_scale: float
) -> list[PanelBox]:
    """Split the map panel into one axes box per chart, stacked, with room for their texts.

    Each chart gets its title above, tick labels below (and a legend for the
    scenes chart), and room on the left for class names (horizontal bars) or
    numbers (vertical bars).
    """
    pad = CHART_PAD_IN * type_scale
    title = (TITLE_LINES * style.heading_size + style.padding_pt) / POINTS_PER_INCH
    ticks = TICK_LINES * style.tick_size / POINTS_PER_INCH
    legend = LEGEND_LINES * style.small_size / POINTS_PER_INCH
    count = max(1, len(charts))
    texts = [title + ticks + (legend if name in WITH_LEGEND else 0.0) for name in charts]
    usable = panel.height - (count + 1) * pad - math.fsum(texts)
    height = usable / count
    boxes: list[PanelBox] = []
    top = panel.top - pad
    for name, room in zip(charts, texts, strict=True):
        left = (NAME_ROOM_IN if name in HORIZONTAL else NUMBER_ROOM_IN) * type_scale
        bottom = top - title - height
        boxes.append(
            PanelBox(panel.left + pad + left, bottom, panel.width - 2 * pad - left, height)
        )
        top -= height + room + pad
    return boxes


def render_theme_summary(
    result: ThemeResult, theme: Theme, sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, float]:
    """Draw the summary page: the theme's charts in the map panel, ``panels`` in the column.

    Returns:
        The figure and the font scale used in the column.
    """
    figure, page, boxes = sheet.new_page()
    charts = list(theme.summary_charts) or ["classes"]
    for name, box in zip(
        charts,
        chart_boxes(boxes.map_panel, charts, sheet.style, sheet.paper.type_scale),
        strict=True,
    ):
        draw_chart(name, sheet.add_axes(figure, box), result, theme, sheet.style, sheet.lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale
