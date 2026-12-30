"""Pages of the CAR reports: the property characterization and the municipal dossier.

Both reuse :class:`~geosuite.rendering.layout.MapSheet`. This module adds:

* :class:`ThemeLayer`, the declared themes of a property drawn over the
  basemap: land cover filled and translucent, so the image shows through;
  APP filled; Legal Reserve, restricted use, easements and relief hatched
  over them, so overlapping themes stay visible (the colors of the QGIS
  plugin "Consulta SICAR" where it has them);
* :class:`StatusLayer`, the perimeters of a municipality filled by status,
  active properties drawn last;
* the legend, statistics, tables and notes of each report, and the summary
  charts: the general table of areas and the Legal Reserve balance of a
  property; properties by status, size and condition of a municipality.

Every text comes from :mod:`geosuite.rendering.labels` or from the names of
the domain (:attr:`~geosuite.domain.car.CarStatus.words`...), in Portuguese or
English; SICAR theme names stay as the SICAR writes them.
"""

from __future__ import annotations

import math
import textwrap
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import shapely
from matplotlib.axes import Axes
from matplotlib.collections import PatchCollection
from matplotlib.figure import Figure
from matplotlib.patches import PathPatch
from pyproj import CRS

from geosuite.core.geometry import Polygonal
from geosuite.core.overlay import polygonal_part
from geosuite.domain.car import (
    SMALL_MAX_MODULES,
    CarKind,
    CarSource,
    CarStatus,
    SizeClass,
    ThemeGroup,
    Words,
)
from geosuite.domain.car_municipal import CarMunicipalResult
from geosuite.domain.car_property import AreaKey, CarPropertyResult, ReserveZoneRow
from geosuite.rendering.cartography import Extent
from geosuite.rendering.labels import Language, format_date, format_number, label
from geosuite.rendering.land_cover import EDGE_COLOR, GRID_COLOR, PERCENT, TEXT_COLOR, style_axes
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import LegendItem, LegendPanel, Symbol, TablePanel
from geosuite.rendering.styles import SheetStyle
from geosuite.rendering.themes import chart_boxes
from geosuite.rendering.vectors import (
    POLYGON_ZORDER,
    fast_polygon_path,
    short_name,
    simplify_tolerance,
)

AREA_DECIMALS: Final = 4
MAX_THEME_ROWS: Final = 14
MAX_LARGEST: Final = 10
MAX_CONDITIONS: Final = 8
CONDITION_LINE_CHARS: Final = 30
MAX_LABEL_LINES: Final = 2
CODE_HEAD: Final = 15
"""Characters of a CAR code kept before the ellipsis in tables (``UF-GEOCODE-XXXX``)."""
CODE_TAIL: Final = 4
SAME_AREA_HA: Final = 0.001
"""Declared and measured areas this close (10 m², reprojection and rounding) are the same."""


@dataclass(frozen=True, slots=True)
class ThemeStyle:
    """How a group of themes is drawn on the map and in the legend.

    Attributes:
        facecolor: Fill (``"none"`` for hatched groups).
        edgecolor: Edge of the polygons (and of the hatch, unless ``hatch_color``).
        alpha: Opacity of the fill.
        hatch: Matplotlib hatch, drawn over the groups below.
        linewidth: Edge width, in points.
        zorder: Drawing order among the themes.
        hatch_color: A hatch color of its own (a light hatch inside a dark edge
            reads over vegetation and imagery alike).
        hatch_linewidth: Width of the hatch lines, in points.
        stroke: ``(color, width)`` of an outline drawn above the property boundary,
            so narrow themes (APP bands, streams) still show at the map scale.
        legend_face: Fill of the legend symbol when the map has none.
    """

    facecolor: str
    edgecolor: str
    alpha: float = 0.55
    hatch: str | None = None
    linewidth: float = 0.5
    zorder: float = POLYGON_ZORDER
    hatch_color: str | None = None
    hatch_linewidth: float = 1.0
    stroke: tuple[str, float] | None = None
    legend_face: str | None = None


GROUP_STYLES: Final[dict[ThemeGroup, ThemeStyle]] = {
    ThemeGroup.NATIVE_VEGETATION: ThemeStyle(ThemeGroup.NATIVE_VEGETATION.color, "#1b5e20"),
    ThemeGroup.CONSOLIDATED: ThemeStyle(ThemeGroup.CONSOLIDATED.color, "#8d8d8d"),
    ThemeGroup.FALLOW: ThemeStyle(ThemeGroup.FALLOW.color, "#a68a4a", alpha=0.6),
    ThemeGroup.WATER: ThemeStyle(
        ThemeGroup.WATER.color,
        "#08519c",
        alpha=0.85,
        zorder=POLYGON_ZORDER + 0.07,
        stroke=("#29b6f6", 0.9),
    ),
    ThemeGroup.APP: ThemeStyle(
        ThemeGroup.APP.color,
        "#a08600",
        alpha=0.6,
        zorder=POLYGON_ZORDER + 0.04,
        stroke=(ThemeGroup.APP.color, 2.4),
    ),
    ThemeGroup.APP_TO_RESTORE: ThemeStyle(
        ThemeGroup.APP_TO_RESTORE.color,
        "#a2482a",
        alpha=0.7,
        zorder=POLYGON_ZORDER + 0.06,
        stroke=(ThemeGroup.APP_TO_RESTORE.color, 2.4),
    ),
    ThemeGroup.RESTRICTED_USE: ThemeStyle(
        "none",
        ThemeGroup.RESTRICTED_USE.color,
        hatch="\\\\\\",
        linewidth=0.7,
        zorder=POLYGON_ZORDER + 0.08,
    ),
    ThemeGroup.LEGAL_RESERVE: ThemeStyle(
        "none",
        "#04200a",
        hatch="///",
        linewidth=1.4,
        zorder=POLYGON_ZORDER + 0.10,
        hatch_color="#f1f8e9",
        hatch_linewidth=1.4,
        legend_face=ThemeGroup.NATIVE_VEGETATION.color,
    ),
    ThemeGroup.EASEMENT: ThemeStyle(
        "none",
        ThemeGroup.EASEMENT.color,
        hatch="xx",
        linewidth=0.7,
        zorder=POLYGON_ZORDER + 0.12,
    ),
    ThemeGroup.RELIEF: ThemeStyle(
        "none",
        ThemeGroup.RELIEF.color,
        hatch="..",
        linewidth=0.6,
        zorder=POLYGON_ZORDER + 0.14,
    ),
}
STATUS_DRAW_ORDER: Final = (
    CarStatus.CANCELLED,
    CarStatus.SUSPENDED,
    CarStatus.RECTIFIED,
    CarStatus.PENDING,
    CarStatus.ACTIVE,
)
"""Active properties are drawn last, on top of the cancelled ones they replaced."""
STROKE_ZORDER: Final = 4.5
"""Above the white boundary of the property (zorder 4), below the map furniture.

Outlines keep the order of their groups: the thin line of a stream over the wider
band of its APP, like a river drawn with its buffer.
"""
UNKNOWN_STATUS_COLOR: Final = "#6a1b9a"
STATUS_ALPHA: Final = 0.5
ASSETS_COLOR: Final = "#00695c"
NO_COVER_COLOR: Final = "#bdbdbd"
REQUIRED_COLOR: Final = "#8d8d8d"
SHORT_AREA_WORDS: Final[dict[AreaKey, Words]] = {
    AreaKey.PROPERTY: ("Área do imóvel", "Property"),
    AreaKey.NATIVE_VEGETATION: ("Vegetação nativa", "Native vegetation"),
    AreaKey.CONSOLIDATED: ("Área consolidada", "Consolidated area"),
    AreaKey.FALLOW: ("Área de pousio", "Fallow land"),
    AreaKey.NO_COVER: ("Sem cobertura declarada", "No cover declared"),
    AreaKey.APP: ("APP", "APP"),
    AreaKey.APP_NATIVE: ("  APP com veg. nativa", "  APP, native veg."),
    AreaKey.APP_TO_RESTORE: ("  APP a recompor", "  APP to restore"),
    AreaKey.LEGAL_RESERVE: ("Reserva Legal (RL)", "Legal Reserve (RL)"),
    AreaKey.LEGAL_RESERVE_NATIVE: ("  RL com veg. nativa", "  RL, native veg."),
    AreaKey.ENVIRONMENTAL_ASSETS: ("APP + RL (ativos)", "APP + RL (assets)"),
    AreaKey.RESTRICTED_USE: ("Uso restrito", "Restricted use"),
    AreaKey.EASEMENT: ("Servidão administrativa", "Administrative easement"),
}
OPTIONAL_AREAS: Final = frozenset(
    {AreaKey.FALLOW, AreaKey.APP_TO_RESTORE, AreaKey.RESTRICTED_USE, AreaKey.EASEMENT}
)
"""Rows printed only when the property has them."""
CHART_AREAS: Final = (
    AreaKey.NATIVE_VEGETATION,
    AreaKey.CONSOLIDATED,
    AreaKey.FALLOW,
    AreaKey.NO_COVER,
    AreaKey.APP,
    AreaKey.APP_TO_RESTORE,
    AreaKey.LEGAL_RESERVE,
    AreaKey.ENVIRONMENTAL_ASSETS,
    AreaKey.RESTRICTED_USE,
    AreaKey.EASEMENT,
)


def words(value: Words, lang: Language) -> str:
    """The Portuguese or English side of ``value``."""
    return value[0] if lang is Language.PT_BR else value[1]


def hectares(value: float, lang: Language, decimals: int = AREA_DECIMALS) -> str:
    """``35.535,1827`` in Portuguese, ``35,535.1827`` in English."""
    return format_number(value, lang, decimals)


def percent(share: float, lang: Language, decimals: int = 1) -> str:
    """A fraction as ``20,7%``."""
    return f"{format_number(PERCENT * share, lang, decimals)}%"


def short_code(code: str) -> str:
    """A CAR code cut for tables: ``MG-3109402-0C5F...38E2``.

    Example:
        >>> short_code("MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2")
        'MG-3121605-0C5F...38E2'
    """
    return f"{code[:CODE_HEAD]}...{code[-CODE_TAIL:]}"


def two_lines(text: str, width: int = CONDITION_LINE_CHARS) -> str:
    """``text`` wrapped in at most two lines of ``width`` characters, cut with an ellipsis.

    Example:
        >>> print(two_lines("Analisado, em conformidade com a Lei nº 12.651/2012"))
        Analisado, em conformidade com
        a Lei nº 12.651/2012
    """
    lines = textwrap.wrap(text, width)
    if len(lines) > MAX_LABEL_LINES:
        rest = " ".join(lines[1:])
        lines = [lines[0], rest[: width - 1].rstrip() + "…"]
    return "\n".join(lines)


def status_text(status: CarStatus | None, lang: Language) -> str:
    """Name of a status, or "not stated"."""
    return words(status.words, lang) if status is not None else label("car_unknown", lang)


def kind_text(kind: CarKind | None, lang: Language) -> str:
    """Name of a type of registration, or "not stated"."""
    return words(kind.words, lang) if kind is not None else label("car_unknown", lang)


def size_text(size: SizeClass | None, lang: Language) -> str:
    """Name of a size class, or "not stated"."""
    return words(size.words, lang) if size is not None else label("car_unknown", lang)


# -- map layers -------------------------------------------------------------------------


def _patches(
    geometries: Sequence[Polygonal], extent: Extent, size_in: tuple[float, float]
) -> list[PathPatch]:
    if not geometries:
        return []
    array = np.empty(len(geometries), dtype=object)
    array[:] = list(geometries)
    simplified = shapely.simplify(
        array, simplify_tolerance(extent, size_in), preserve_topology=True
    )
    return [
        PathPatch(fast_polygon_path(polygonal))
        for geometry in simplified
        if (polygonal := polygonal_part(geometry)) is not None
    ]


@dataclass(frozen=True, slots=True)
class ThemeLayer:
    """The polygons of one group of themes, in the map CRS, drawn with the group's style.

    Attributes:
        geometries: Pieces in the CRS of the map.
        style: Fill, edge, hatch and drawing order.
    """

    geometries: tuple[Polygonal, ...]
    style: ThemeStyle

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Fill (or hatch) every polygon, simplified to the print resolution."""
        del crs
        patches = _patches(self.geometries, extent, size_in)
        if not patches:
            return
        style = self.style
        if style.hatch is not None and style.hatch_color is not None:
            hatched = PatchCollection(
                patches,
                facecolors="none",
                edgecolors=style.hatch_color,
                linewidths=0.0,
                zorder=style.zorder,
            )
            hatched.set_hatch(style.hatch)
            hatched.set_hatch_linewidth(style.hatch_linewidth)
            ax.add_collection(hatched)
        collection = PatchCollection(
            patches,
            facecolors=style.facecolor,
            edgecolors=style.edgecolor,
            linewidths=style.linewidth,
            alpha=style.alpha if style.hatch is None else 1.0,
            zorder=style.zorder,
        )
        if style.hatch is not None and style.hatch_color is None:
            collection.set_hatch(style.hatch)
            collection.set_hatch_linewidth(style.hatch_linewidth)
        ax.add_collection(collection)
        if style.stroke is not None:
            color, width = style.stroke
            ax.add_collection(
                PatchCollection(
                    patches,
                    facecolors="none",
                    edgecolors=color,
                    linewidths=width,
                    zorder=STROKE_ZORDER + (style.zorder - POLYGON_ZORDER),
                )
            )


def theme_layers(groups: Mapping[ThemeGroup, Polygonal]) -> tuple[ThemeLayer, ...]:
    """One layer per group present (in the CRS of the map), in drawing order."""
    present = [group for group in ThemeGroup if group in groups]
    present.sort(key=lambda group: GROUP_STYLES[group].zorder)
    return tuple(ThemeLayer((groups[group],), GROUP_STYLES[group]) for group in present)


@dataclass(frozen=True, slots=True)
class StatusLayer:
    """Perimeters of a municipality filled by status, active ones on top.

    Attributes:
        geometries: Perimeters in the CRS of the map.
        statuses: Status of each perimeter.
    """

    geometries: tuple[Polygonal, ...]
    statuses: tuple[CarStatus | None, ...]

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Fill the perimeters of each status in turn."""
        del crs
        order: list[CarStatus | None] = [None, *STATUS_DRAW_ORDER]
        for position, status in enumerate(order):
            chosen = [
                geometry
                for geometry, value in zip(self.geometries, self.statuses, strict=True)
                if value is status
            ]
            patches = _patches(chosen, extent, size_in)
            if not patches:
                continue
            ax.add_collection(
                PatchCollection(
                    patches,
                    facecolors=status.color if status is not None else UNKNOWN_STATUS_COLOR,
                    edgecolors="#ffffff",
                    linewidths=0.25,
                    alpha=STATUS_ALPHA,
                    zorder=POLYGON_ZORDER + 0.01 * position,
                )
            )


# -- property: panels ----------------------------------------------------------------------


def _legend_item(text: str, style: ThemeStyle) -> LegendItem:
    return LegendItem(
        text,
        Symbol.FILL,
        facecolor=style.legend_face or style.facecolor,
        edgecolor=style.hatch_color or style.edgecolor,
        hatch=style.hatch,
    )


def property_legend_panel(
    result: CarPropertyResult, groups: Sequence[ThemeGroup], lang: Language, note: str | None
) -> LegendPanel:
    """Legend of the property map: the boundary, then each group drawn with its area."""
    areas = {
        ThemeGroup.NATIVE_VEGETATION: AreaKey.NATIVE_VEGETATION,
        ThemeGroup.CONSOLIDATED: AreaKey.CONSOLIDATED,
        ThemeGroup.FALLOW: AreaKey.FALLOW,
        ThemeGroup.APP: AreaKey.APP,
        ThemeGroup.APP_TO_RESTORE: AreaKey.APP_TO_RESTORE,
        ThemeGroup.LEGAL_RESERVE: AreaKey.LEGAL_RESERVE,
        ThemeGroup.RESTRICTED_USE: AreaKey.RESTRICTED_USE,
        ThemeGroup.EASEMENT: AreaKey.EASEMENT,
    }
    items = [LegendItem(label("car_perimeter", lang), Symbol.OUTLINE)]
    for group in ThemeGroup:
        if group not in groups:
            continue
        name = words(group.words, lang)
        key = areas.get(group)
        if key is not None:
            area, share = result.area(key).area_ha, result.area(key).share
        else:
            area = math.fsum(theme.area_ha for theme in result.themes_of(group))
            share = area / result.area_ha
        name += f" - {hectares(area, lang, 1)} ha ({percent(share, lang)})"
        items.append(_legend_item(name, GROUP_STYLES[group]))
    if any(GROUP_STYLES[group].stroke is not None for group in groups):
        outlined = label("car_outlined_note", lang)
        note = f"{note}; {outlined}" if note else outlined
    return LegendPanel(heading=label("car_themes_heading", lang), items=tuple(items), note=note)


def property_statistics_panel(
    result: CarPropertyResult, lang: Language, map_crs: str | None = None
) -> TablePanel:
    """Registry attributes and areas of the property."""
    registry = result.registry
    unknown = label("car_unknown", lang)
    municipality = registry.municipality or unknown
    if registry.municipality_code:
        municipality += f" ({registry.municipality_code})"
    modules = (
        f"{format_number(registry.fiscal_modules, lang, 2)} - "
        f"{size_text(registry.size_class, lang)}"
        if registry.fiscal_modules is not None
        else unknown
    )
    rows: list[tuple[str, str]] = [
        (label("car_code", lang), result.unit.car_code),
        (label("car_status", lang), status_text(registry.status, lang)),
        (label("car_condition", lang), registry.condition or unknown),
        (label("car_kind", lang), kind_text(registry.kind, lang)),
        (label("car_municipality", lang), f"{municipality}/{result.unit.uf.value}"),
        (label("car_modules", lang), modules),
        (label("car_measured_area", lang), f"{hectares(result.area_ha, lang)} ha"),
        (
            label("car_declared_area", lang),
            f"{hectares(registry.declared_area_ha, lang)} ha"
            if registry.declared_area_ha is not None
            else unknown,
        ),
    ]
    for key, day in (("car_created", registry.created_on), ("car_updated", registry.updated_on)):
        if day is not None:
            rows.append((label(key, lang), format_date(day, lang)))
    rows.append((label("car_measured_in", lang), result.crs))
    if map_crs is not None and map_crs != result.crs:
        rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def property_areas_panel(result: CarPropertyResult, lang: Language) -> TablePanel:
    """The general table: area and share of the property of every row it has."""
    rows = tuple(
        (
            words(SHORT_AREA_WORDS[row.key], lang),
            f"{hectares(row.area_ha, lang)} ({percent(row.share, lang)})",
        )
        for row in result.areas
        if row.key not in OPTIONAL_AREAS or row.area_ha > 0
    )
    return TablePanel(heading=label("car_areas_heading", lang), rows=rows)


def property_themes_panel(result: CarPropertyResult, lang: Language) -> TablePanel:
    """Every declared theme with its measured area (and the declared one when it differs)."""
    themes = list(result.themes)
    shown = themes if len(themes) <= MAX_THEME_ROWS else themes[: MAX_THEME_ROWS - 1]
    rows: list[tuple[str, str]] = []
    for theme in shown:
        value = hectares(theme.area_ha, lang)
        if theme.declared_ha is not None and abs(theme.declared_ha - theme.area_ha) >= SAME_AREA_HA:
            value += f" ({label('car_declared_short', lang)} {hectares(theme.declared_ha, lang)})"
        rows.append((short_name(theme.name), value))
    if len(shown) < len(themes):
        rest = themes[len(shown) :]
        area = math.fsum(theme.area_ha for theme in rest)
        rows.append((f"{label('car_other_themes', lang)} ({len(rest)})", hectares(area, lang)))
    if not rows:
        rows.append((label("car_no_themes", lang), "-"))
    return TablePanel(heading=label("car_themes_detail", lang), rows=tuple(rows))


def zone_text(zone: ReserveZoneRow, lang: Language) -> str:
    """``Cerrado, fora da Amazônia Legal`` or ``Amazônia, Amazônia Legal (floresta)``."""
    biome = zone.biome or label("biome_unknown", lang)
    where = label("legal_amazon_in" if zone.in_legal_amazon else "legal_amazon_out", lang)
    typology = f" ({label(f'typology_{zone.typology.value}', lang)})" if zone.typology else ""
    return f"{biome}, {where}{typology}"


def reserve_panel(result: CarPropertyResult, lang: Language) -> TablePanel:
    """Each zone with its share, then required, declared, with native vegetation and the balance."""
    reserve = result.legal_reserve
    rows: list[tuple[str, str]] = [
        (
            zone_text(zone, lang),
            f"{hectares(zone.area_ha, lang, 1)} x {percent(zone.fraction, lang, 0)} = "
            f"{hectares(zone.required_ha, lang, 1)}",
        )
        for zone in reserve.zones
    ]
    status = label(f"reserve_{reserve.status.value}", lang)
    sign = "+" if reserve.balance_ha > 0 else ""
    rows += [
        (label("car_reserve_required", lang), hectares(reserve.required_ha, lang)),
        (label("car_reserve_effective", lang), percent(reserve.effective_fraction, lang, 2)),
        (label("car_reserve_declared", lang), hectares(reserve.existing_ha, lang)),
        (label("car_reserve_native", lang), hectares(reserve.existing_native_ha, lang)),
        (
            label("car_reserve_balance", lang),
            f"{sign}{hectares(reserve.balance_ha, lang)} ({status})",
        ),
    ]
    return TablePanel(heading=label("car_reserve_heading", lang), rows=tuple(rows))


def property_notes_panel(result: CarPropertyResult, lang: Language) -> TablePanel:
    """Method, legal scope and the caveats of this property."""
    notes = [
        label("note_car_utm", lang).format(crs=result.crs),
        label("note_car_reserve", lang),
    ]
    if any(zone.in_legal_amazon for zone in result.legal_reserve.zones):
        notes.append(label("note_car_typology", lang))
    notes.append(label("note_car_scope", lang))
    modules = result.registry.fiscal_modules
    if modules is not None and modules <= SMALL_MAX_MODULES:
        notes.append(label("note_car_small", lang))
    if result.registry.source is CarSource.PARQUET:
        notes.append(label("note_car_copy", lang))
    if result.themes_source is CarSource.ARCHIVE:
        notes.append(label("note_car_archive", lang))
    if any(
        theme.declared_ha is not None and abs(theme.declared_ha - theme.area_ha) >= SAME_AREA_HA
        for theme in result.themes
    ):
        notes.append(label("note_car_declared", lang))
    notes += list(result.warnings)
    rows = tuple((str(number), note) for number, note in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


# -- charts --------------------------------------------------------------------------------


def _bars(  # noqa: PLR0913, PLR0917 - the bars, their colors and the page look
    ax: Axes,
    names: Sequence[str],
    values: Sequence[float],
    colors: Sequence[str],
    style: SheetStyle,
    lang: Language,
    *,
    texts: Sequence[str],
) -> None:
    """Horizontal bars, the first on top, each with its value written after it."""
    positions = list(range(len(names)))[::-1]
    ax.barh(
        positions, values, 0.62, color=list(colors), edgecolor=EDGE_COLOR, linewidth=0.4, zorder=3
    )
    ax.set_yticks(positions, list(names))
    for tick in ax.get_yticklabels():
        tick.set_fontfamily(style.family)
    top = max([*values, 0.0])
    ax.set_xlim(0, top * 1.25 if top > 0 else 1.0)
    ax.xaxis.set_major_formatter(lambda value, _position: format_number(value, lang, 0))
    ax.grid(axis="x", color=GRID_COLOR, linewidth=0.5, zorder=0)
    for y, value, text in zip(positions, values, texts, strict=True):
        ax.text(
            value + 0.01 * (top if top > 0 else 1.0),
            y,
            text,
            ha="left",
            va="center",
            fontsize=style.small_size,
            fontfamily=style.family,
            color=TEXT_COLOR,
            zorder=5,
        )


def _area_color(key: AreaKey) -> str:
    group = key.group
    if group is not None:
        style = GROUP_STYLES[group]
        return style.facecolor if style.facecolor != "none" else style.edgecolor
    return ASSETS_COLOR if key is AreaKey.ENVIRONMENTAL_ASSETS else NO_COVER_COLOR


def draw_property_areas(
    ax: Axes, result: CarPropertyResult, style: SheetStyle, lang: Language
) -> None:
    """Share of the property of every row of the general table it has."""
    style_axes(ax, style, label("car_chart_areas", lang))
    rows = [
        result.area(key)
        for key in CHART_AREAS
        if key not in OPTIONAL_AREAS or result.area(key).area_ha > 0
    ]
    _bars(
        ax,
        [words(SHORT_AREA_WORDS[row.key], lang) for row in rows],
        [PERCENT * row.share for row in rows],
        [_area_color(row.key) for row in rows],
        style,
        lang,
        texts=[percent(row.share, lang) for row in rows],
    )


def draw_reserve(ax: Axes, result: CarPropertyResult, style: SheetStyle, lang: Language) -> None:
    """Required Legal Reserve against the declared one and its part with native vegetation."""
    reserve = result.legal_reserve
    style_axes(ax, style, label("car_chart_reserve", lang))
    values = [reserve.required_ha, reserve.existing_ha, reserve.existing_native_ha]
    _bars(
        ax,
        [
            label("car_reserve_required", lang),
            label("car_reserve_declared", lang),
            label("car_reserve_native", lang),
        ],
        values,
        [REQUIRED_COLOR, ThemeGroup.LEGAL_RESERVE.color, ThemeGroup.NATIVE_VEGETATION.color],
        style,
        lang,
        texts=[f"{hectares(value, lang, 1)} ha" for value in values],
    )
    ax.axvline(reserve.required_ha, color=REQUIRED_COLOR, linewidth=0.9, linestyle="--", zorder=4)


def render_property_summary(
    result: CarPropertyResult, sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, float]:
    """Draw the summary page of a property: the two charts and the column of tables."""
    figure, page, boxes = sheet.new_page()
    areas_box, reserve_box = chart_boxes(
        boxes.map_panel, ["classes", "classes"], sheet.style, sheet.paper.type_scale
    )
    draw_property_areas(sheet.add_axes(figure, areas_box), result, sheet.style, sheet.lang)
    draw_reserve(sheet.add_axes(figure, reserve_box), result, sheet.style, sheet.lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale


# -- municipal dossier ---------------------------------------------------------------------


def dossier_legend_panel(
    result: CarMunicipalResult, lang: Language, note: str | None
) -> LegendPanel:
    """Legend of the dossier map: the municipal boundary and each status with its properties."""
    items = [LegendItem(label("aoi_boundary", lang), Symbol.OUTLINE)]
    for row in result.by_status:
        status = CarStatus(row.key) if row.key is not None else None
        text = label("car_count_area", lang).format(
            count=format_number(row.count, lang, 0), area=hectares(row.area_ha, lang, 0)
        )
        items.append(
            LegendItem(
                f"{status_text(status, lang)} - {text}",
                Symbol.FILL,
                facecolor=status.color if status is not None else UNKNOWN_STATUS_COLOR,
                edgecolor="#ffffff",
            )
        )
    return LegendPanel(heading=label("car_status_heading", lang), items=tuple(items), note=note)


def dossier_statistics_panel(
    result: CarMunicipalResult, lang: Language, map_crs: str | None = None
) -> TablePanel:
    """Municipality, registrations, declared areas, active cover and overlap."""
    active = result.status_row(CarStatus.ACTIVE)
    rows: list[tuple[str, str]] = [
        (label("unit", lang), result.unit.label),
        (label("code", lang), result.unit.geocode),
        (label("car_municipal_area", lang), f"{hectares(result.region_area_ha, lang, 1)} ha"),
        (label("car_registrations", lang), format_number(result.count, lang, 0)),
        (label("car_declared_total", lang), f"{hectares(result.declared_area_ha, lang, 1)} ha"),
        (
            label("car_active_area", lang),
            f"{hectares(active.area_ha, lang, 1)} ha ({format_number(active.count, lang, 0)})",
        ),
        (
            label("car_active_cover", lang),
            f"{hectares(result.active_covered_ha, lang, 1)} ha "
            f"({percent(result.active_covered_share, lang)})",
        ),
        (label("car_active_overlap", lang), f"{hectares(result.active_overlap_ha, lang, 1)} ha"),
        (label("car_measured_in", lang), result.crs),
    ]
    if map_crs is not None and map_crs != result.crs:
        rows.append((label("map_crs", lang), map_crs))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def _count_area(count: int, area_ha: float, lang: Language) -> str:
    return f"{format_number(count, lang, 0)} | {hectares(area_ha, lang, 1)} ha"


def dossier_status_panel(result: CarMunicipalResult, lang: Language) -> TablePanel:
    """Count and declared area of each status."""
    rows = tuple(
        (
            status_text(CarStatus(row.key) if row.key is not None else None, lang),
            _count_area(row.count, row.area_ha, lang),
        )
        for row in result.by_status
    )
    return TablePanel(
        heading=label("car_status_heading", lang), rows=rows or ((label("no_data", lang), "-"),)
    )


def dossier_kind_panel(result: CarMunicipalResult, lang: Language) -> TablePanel:
    """Count and declared area of each type of registration."""
    rows = tuple(
        (
            kind_text(CarKind(row.key) if row.key is not None else None, lang),
            _count_area(row.count, row.area_ha, lang),
        )
        for row in result.by_kind
    )
    return TablePanel(
        heading=label("car_kind_heading", lang), rows=rows or ((label("no_data", lang), "-"),)
    )


def dossier_size_panel(result: CarMunicipalResult, lang: Language) -> TablePanel:
    """Count and declared area of each size class."""
    rows = tuple(
        (
            size_text(SizeClass(row.key) if row.key is not None else None, lang),
            _count_area(row.count, row.area_ha, lang),
        )
        for row in result.by_size
    )
    return TablePanel(
        heading=label("car_size_heading", lang), rows=rows or ((label("no_data", lang), "-"),)
    )


def dossier_largest_panel(result: CarMunicipalResult, lang: Language) -> TablePanel:
    """The largest properties: code, declared area and status."""
    rows = tuple(
        (
            short_code(row.code),
            f"{hectares(row.area_ha, lang, 1)} ({status_text(row.status, lang)})",
        )
        for row in result.properties[:MAX_LARGEST]
    )
    return TablePanel(
        heading=label("car_largest_heading", lang), rows=rows or ((label("no_data", lang), "-"),)
    )


def dossier_notes_panel(result: CarMunicipalResult, lang: Language) -> TablePanel:
    """Which properties belong to the municipality, how areas were measured, the caveats."""
    membership = (
        "note_car_membership_prefix"
        if result.source is CarSource.PARQUET
        else "note_car_membership_wfs"
    )
    notes = [
        label(membership, lang),
        label("note_car_dossier_areas", lang).format(crs=result.crs),
        label("note_car_size", lang),
        label("note_car_tables", lang),
    ]
    if result.source is CarSource.PARQUET:
        notes.append(label("note_car_copy", lang))
    notes += list(result.warnings)
    rows = tuple((str(number), note) for number, note in enumerate(notes, start=1))
    return TablePanel(heading=label("notes", lang), rows=rows)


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


def draw_status_counts(
    ax: Axes, result: CarMunicipalResult, style: SheetStyle, lang: Language
) -> None:
    """Number of properties of each status."""
    style_axes(ax, style, label("car_chart_status", lang))
    if not result.by_status:
        _empty(ax, style, lang)
        return
    statuses = [CarStatus(row.key) if row.key is not None else None for row in result.by_status]
    counts = [float(row.count) for row in result.by_status]
    _bars(
        ax,
        [status_text(status, lang) for status in statuses],
        counts,
        [status.color if status is not None else UNKNOWN_STATUS_COLOR for status in statuses],
        style,
        lang,
        texts=[format_number(count, lang, 0) for count in counts],
    )


def draw_size_areas(
    ax: Axes, result: CarMunicipalResult, style: SheetStyle, lang: Language
) -> None:
    """Declared area of each size class."""
    style_axes(ax, style, label("car_chart_size", lang))
    if not result.by_size:
        _empty(ax, style, lang)
        return
    areas = [row.area_ha for row in result.by_size]
    _bars(
        ax,
        [size_text(SizeClass(row.key) if row.key else None, lang) for row in result.by_size],
        areas,
        [ASSETS_COLOR] * len(areas),
        style,
        lang,
        texts=[
            f"{hectares(row.area_ha, lang, 0)} ha ({format_number(row.count, lang, 0)})"
            for row in result.by_size
        ],
    )


def draw_conditions(
    ax: Axes, result: CarMunicipalResult, style: SheetStyle, lang: Language
) -> None:
    """Number of properties in each condition, the most frequent first."""
    style_axes(ax, style, label("car_chart_condition", lang))
    rows = list(result.by_condition[:MAX_CONDITIONS])
    if not rows:
        _empty(ax, style, lang)
        return
    counts = [float(row.count) for row in rows]
    _bars(
        ax,
        [two_lines(row.key or label("car_unknown", lang)) for row in rows],
        counts,
        [REQUIRED_COLOR] * len(rows),
        style,
        lang,
        texts=[format_number(count, lang, 0) for count in counts],
    )


def render_dossier_summary(
    result: CarMunicipalResult, sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, float]:
    """Draw the summary page of a dossier: three charts and the column of tables."""
    figure, page, boxes = sheet.new_page()
    status_box, size_box, condition_box = chart_boxes(
        boxes.map_panel, ["classes", "classes", "classes"], sheet.style, sheet.paper.type_scale
    )
    draw_status_counts(sheet.add_axes(figure, status_box), result, sheet.style, sheet.lang)
    draw_size_areas(sheet.add_axes(figure, size_box), result, sheet.style, sheet.lang)
    draw_conditions(sheet.add_axes(figure, condition_box), result, sheet.style, sheet.lang)
    scale, _ = sheet.draw_column(figure, page, panels)
    return figure, scale
