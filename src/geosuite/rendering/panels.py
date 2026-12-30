"""Framed panels of the side column: title, situation insets, tables and legend.

Panels are laid out in points from their top-left corner, not in fractions of
the panel, so a row keeps its size whether the page is A4 or 24 x 17 inches.
Every panel can measure the height it needs before drawing;
:class:`~geosuite.rendering.layout.MapSheet` uses that to size the column and
to shrink the fonts of a column that would overflow instead of letting text
spill over the frames.

Text widths are estimated from average character advances, which is
deterministic and fast; the estimates err on the wide side so lines wrap early.
"""

from __future__ import annotations

import math
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, ClassVar, Final, Protocol

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
from pyproj import CRS

from geosuite.core.cartography import fit_extent
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal, to_polygonal, transform_geometry
from geosuite.rendering.cartography import draw_polygons
from geosuite.rendering.styles import SheetStyle

POINTS_PER_INCH: Final = 72.0
MONO_CHAR_WIDTH: Final = 0.602
"""Advance width of DejaVu Sans Mono, in ems."""
SANS_CHAR_WIDTH: Final = 0.56
"""Average advance width of sans-serif text, in ems (a little wide, so lines wrap early)."""
MIN_COLUMNS: Final = 8
INSET_MIN_HEIGHT_PT: Final = 54.0
"""Smallest situation map worth drawing."""
INSET_MAX_ASPECT: Final = 1.15
"""Tallest situation map, as height over width; beyond it the map only gains white space."""
TINY_FRACTION: Final = 0.02
"""Highlights narrower than this fraction of an inset also get a dot."""


@dataclass(frozen=True, slots=True)
class PanelBox:
    """Position of a panel on the page, in inches from the lower-left corner."""

    left: float
    bottom: float
    width: float
    height: float

    @property
    def top(self) -> float:
        """Upper edge, in inches."""
        return self.bottom + self.height

    @property
    def width_pt(self) -> float:
        """Width in points."""
        return self.width * POINTS_PER_INCH

    @property
    def height_pt(self) -> float:
        """Height in points."""
        return self.height * POINTS_PER_INCH


class Panel(Protocol):
    """Content drawn inside a framed box of the side column."""

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        """Height, in points, the content needs at ``width_in`` and a font scale."""
        ...

    def max_height(self, width_in: float, style: SheetStyle, scale: float) -> float | None:
        """Height, in points, beyond which the panel gains nothing; ``None`` for no limit."""
        ...

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        """Draw the frame and the content inside ``box``."""
        ...


def wrap(text: str, width_pt: float, size: float, char_width: float) -> list[str]:
    """Split ``text`` into lines that fit ``width_pt`` at font ``size`` (estimated).

    Explicit line breaks are kept; words longer than a line are cut.

    Example:
        >>> wrap("Malha municipal do IBGE", 100, 10, 0.6)
        ['Malha municipal', 'do IBGE']
    """
    columns = max(MIN_COLUMNS, math.floor(width_pt / (size * char_width)))
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        lines.extend(textwrap.wrap(paragraph, columns, break_long_words=True) or [""])
    return lines


def _on_page(figure: Figure) -> dict[str, Any]:
    """Keyword arguments that place an artist in page inches, unclipped."""
    return {"transform": figure.dpi_scale_trans, "clip_on": False}


class _Writer:
    """Places text and shapes top-down inside a panel, in points.

    Without a figure it only advances the cursor, which is how panels measure
    themselves with exactly the code that draws them.
    """

    def __init__(
        self,
        box: PanelBox,
        style: SheetStyle,
        scale: float,
        target: tuple[Figure, Axes] | None = None,
    ) -> None:
        self.box = box
        self.style = style
        self.scale = scale
        self.target = target
        self.y = style.padding_pt

    @property
    def usable_pt(self) -> float:
        return self.box.width_pt - 2 * self.style.padding_pt

    def size(self, base: float) -> float:
        return base * self.scale

    def point(self, x_pt: float, y_pt: float) -> tuple[float, float]:
        """Page inches of a point given from the panel's top-left corner."""
        return (self.box.left + x_pt / POINTS_PER_INCH, self.box.top - y_pt / POINTS_PER_INCH)

    def text(  # noqa: PLR0913 - mirrors matplotlib's text keywords
        self,
        x_pt: float,
        lines: Sequence[str],
        size: float,
        *,
        family: str | None = None,
        weight: str = "normal",
        color: str | None = None,
        ha: str = "left",
        italic: bool = False,
    ) -> None:
        font_size = self.size(size)
        for line in lines:
            if self.target is not None:
                figure, ax = self.target
                x_in, y_in = self.point(x_pt, self.y)
                ax.text(
                    x_in,
                    y_in,
                    line,
                    fontsize=font_size,
                    fontfamily=family or self.style.family,
                    fontweight=weight,
                    fontstyle="italic" if italic else "normal",
                    color=color or self.style.text_color,
                    ha=ha,
                    va="top",
                    **_on_page(figure),
                )
            self.y += font_size * self.style.line_spacing

    def heading(self, text: str) -> None:
        size = self.style.heading_size
        lines = wrap(text, self.usable_pt, self.size(size), SANS_CHAR_WIDTH)
        self.text(self.box.width_pt / 2, lines, size, weight="bold", ha="center")
        self.rule()
        self.y += self.size(5)

    def rule(self) -> None:
        end = self.box.width_pt - self.style.padding_pt
        self.line((self.style.padding_pt, self.y), (end, self.y), color=self.style.rule_color)

    def rectangle(
        self, x_pt: float, y_pt: float, size_pt: tuple[float, float], **style: Any
    ) -> None:
        if self.target is not None:
            figure, ax = self.target
            width_pt, height_pt = size_pt
            x_in, top_in = self.point(x_pt, y_pt)
            ax.add_patch(
                Rectangle(
                    (x_in, top_in - height_pt / POINTS_PER_INCH),
                    width_pt / POINTS_PER_INCH,
                    height_pt / POINTS_PER_INCH,
                    **_on_page(figure),
                    **style,
                )
            )

    def line(self, start: tuple[float, float], end: tuple[float, float], **style: Any) -> None:
        if self.target is not None:
            figure, ax = self.target
            (x0, y0), (x1, y1) = self.point(*start), self.point(*end)
            style.setdefault("linewidth", 0.9)
            ax.add_line(Line2D([x0, x1], [y0, y1], **_on_page(figure), **style))


def draw_frame(figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle) -> None:
    """Draw the light, black-edged rectangle every panel sits on."""
    ax.add_patch(
        Rectangle(
            (box.left, box.bottom),
            box.width,
            box.height,
            transform=figure.dpi_scale_trans,
            facecolor=style.panel_color,
            edgecolor=style.panel_edge_color,
            linewidth=style.panel_edge_width,
            clip_on=False,
            zorder=0,
        )
    )


class _TextPanel:
    """Base of the text panels: spare height only adds room under the text."""

    __slots__ = ()

    def max_height(self, width_in: float, style: SheetStyle, scale: float) -> float | None:
        """No limit: text panels take any spare height."""
        del width_in, style, scale  # same signature as the protocol, nothing to measure
        return None


def _measure_box(width_in: float) -> PanelBox:
    return PanelBox(0.0, 0.0, width_in, 1.0)


@dataclass(frozen=True, slots=True)
class TitlePanel(_TextPanel):
    """Bold title over centered subtitle lines."""

    title: str
    subtitles: tuple[str, ...] = ()

    def _write(self, writer: _Writer) -> None:
        style = writer.style
        center = writer.box.width_pt / 2
        title_lines = wrap(self.title, writer.usable_pt, writer.size(style.title_size), 0.62)
        writer.text(center, title_lines, style.title_size, weight="bold", ha="center")
        writer.y += writer.size(2)
        for subtitle in self.subtitles:
            lines = wrap(subtitle, writer.usable_pt, writer.size(style.subtitle_size), 0.58)
            writer.text(center, lines, style.subtitle_size, color=style.muted_text, ha="center")

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        """Height of the text block plus padding, in points."""
        writer = _Writer(_measure_box(width_in), style, scale)
        self._write(writer)
        return writer.y + style.padding_pt

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        """Draw the frame and the text, centered vertically."""
        draw_frame(figure, ax, box, style)
        needed = self.required_height(box.width, style, scale)
        writer = _Writer(box, style, scale, (figure, ax))
        writer.y = max(style.padding_pt, style.padding_pt + (box.height_pt - needed) / 2)
        self._write(writer)


@dataclass(frozen=True, slots=True)
class TablePanel(_TextPanel):
    """Heading over aligned ``key : value`` rows in a monospaced font.

    Long values wrap under themselves, past the key column.
    """

    heading: str
    rows: tuple[tuple[str, str], ...]

    def _write(self, writer: _Writer) -> None:
        writer.heading(self.heading)
        if not self.rows:
            return
        style = writer.style
        size = style.body_size
        char_pt = writer.size(size) * MONO_CHAR_WIDTH
        key_width = max(len(key) for key, _ in self.rows)
        indent = " " * (key_width + 3)
        value_pt = writer.usable_pt - len(indent) * char_pt
        for key, value in self.rows:
            parts = wrap(value, value_pt, writer.size(size), MONO_CHAR_WIDTH)
            lines = [f"{key.ljust(key_width)} : {parts[0]}", *(indent + part for part in parts[1:])]
            writer.text(style.padding_pt, lines, size, family=style.mono_family)

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        """Height of the heading and of every wrapped row, in points."""
        writer = _Writer(_measure_box(width_in), style, scale)
        self._write(writer)
        return writer.y + style.padding_pt

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        """Draw the frame, the heading and the rows."""
        draw_frame(figure, ax, box, style)
        self._write(_Writer(box, style, scale, (figure, ax)))


class Symbol(StrEnum):
    """How a legend entry is drawn."""

    OUTLINE = "outline"
    """The area-of-interest outline: white line over a black halo."""
    FILL = "fill"
    """A filled rectangle (insets)."""
    LINE = "line"
    """A thin solid line (context boundaries)."""
    DOTTED = "dotted"
    """The dotted graticule line."""
    POINT = "point"
    """A filled circle (springs and other point features)."""


@dataclass(frozen=True, slots=True)
class LegendItem:
    """One legend entry: a symbol and its label.

    ``linewidth`` is the width of a :attr:`Symbol.LINE` (rivers by order), in points;
    ``hatch`` the matplotlib hatch of a :attr:`Symbol.FILL` (Legal Reserve, easements).
    """

    label: str
    symbol: Symbol
    facecolor: str = "none"
    edgecolor: str = "#000000"
    linewidth: float = 1.0
    hatch: str | None = None


@dataclass(frozen=True, slots=True)
class LegendPanel(_TextPanel):
    """Heading over one symbol and label per entry, with an optional note in italics."""

    heading: str
    items: tuple[LegendItem, ...]
    note: str | None = None

    SYMBOL_PT: ClassVar[tuple[float, float]] = (20.0, 10.0)
    GAP_PT: ClassVar[float] = 7.0

    def _write(self, writer: _Writer) -> None:
        style = writer.style
        writer.heading(self.heading)
        symbol_width, symbol_height = self.SYMBOL_PT
        x_label = style.padding_pt + symbol_width + self.GAP_PT
        label_pt = writer.box.width_pt - x_label - style.padding_pt
        size = style.body_size
        for item in self.items:
            lines = wrap(item.label, label_pt, writer.size(size), SANS_CHAR_WIDTH)
            top = writer.y
            text_height = len(lines) * writer.size(size) * style.line_spacing
            row_height = max(text_height, symbol_height)
            first_line_middle = top + writer.size(size) * 0.55
            self._symbol(writer, item, style.padding_pt, first_line_middle - symbol_height / 2)
            writer.text(x_label, lines, size)
            writer.y = top + row_height + writer.size(3)
        if self.note:
            writer.y += writer.size(2)
            small = style.small_size
            lines = wrap(self.note, writer.usable_pt, writer.size(small), SANS_CHAR_WIDTH)
            writer.text(style.padding_pt, lines, small, color=style.muted_text, italic=True)

    def _symbol(self, writer: _Writer, item: LegendItem, x: float, y: float) -> None:
        style = writer.style
        width, height = self.SYMBOL_PT
        middle = y + height / 2
        match item.symbol:
            case Symbol.OUTLINE:
                writer.rectangle(x, y, (width, height), facecolor=style.map_background)
                writer.rectangle(
                    x + 2.5,
                    y + 2.5,
                    (width - 5, height - 5),
                    facecolor="none",
                    edgecolor=style.aoi_halo_color,
                    linewidth=style.aoi_halo_width * 0.55,
                )
                writer.rectangle(
                    x + 2.5,
                    y + 2.5,
                    (width - 5, height - 5),
                    facecolor="none",
                    edgecolor=style.aoi_color,
                    linewidth=style.aoi_width * 0.55,
                )
            case Symbol.FILL:
                writer.rectangle(
                    x,
                    y,
                    (width, height),
                    facecolor=item.facecolor,
                    edgecolor=item.edgecolor,
                    linewidth=0.6,
                    hatch=item.hatch,
                )
            case Symbol.LINE:
                writer.rectangle(x, y, (width, height), facecolor=style.map_background)
                writer.line(
                    (x + 2, middle),
                    (x + width - 2, middle),
                    color=item.edgecolor,
                    linewidth=item.linewidth,
                )
            case Symbol.POINT:
                writer.rectangle(x, y, (width, height), facecolor=style.map_background)
                center = (x + width / 2, middle)
                writer.line(
                    center,
                    center,
                    linewidth=0,
                    marker="o",
                    markersize=4.5,
                    markerfacecolor=item.facecolor,
                    markeredgecolor=item.edgecolor,
                    markeredgewidth=0.6,
                )
            case _:  # Symbol.DOTTED
                writer.rectangle(x, y, (width, height), facecolor=style.map_background)
                writer.line(
                    (x + 2, middle),
                    (x + width - 2, middle),
                    color=style.graticule_color,
                    linewidth=0.8,
                    linestyle=(0, (1.5, 2.0)),
                )

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        """Height of the heading, the entries and the note, in points."""
        writer = _Writer(_measure_box(width_in), style, scale)
        self._write(writer)
        return writer.y + style.padding_pt

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        """Draw the frame, the heading, the entries and the note."""
        draw_frame(figure, ax, box, style)
        self._write(_Writer(box, style, scale, (figure, ax)))


@dataclass(frozen=True, slots=True)
class InsetMap:
    """A small situation map: context polygons in grey, highlighted ones in red.

    Geometries are in SIRGAS 2000 longitude/latitude and are drawn in ``crs``.
    """

    caption: str
    crs: CRS
    context: tuple[Polygonal, ...] = ()
    highlight: tuple[Polygonal, ...] = ()
    frame: tuple[Polygonal, ...] = ()
    """Geometries whose bounds set the view; the context (else the highlight) when empty."""


@dataclass(frozen=True, slots=True)
class LocatorPanel:
    """Heading over situation maps side by side, each with a caption below."""

    heading: str
    maps: tuple[InsetMap, ...]

    def _caption_pt(self, style: SheetStyle, scale: float) -> float:
        return 2 * style.small_size * scale * style.line_spacing + 3

    def _fixed_pt(self, width_in: float, style: SheetStyle, scale: float) -> float:
        writer = _Writer(_measure_box(width_in), style, scale)
        writer.heading(self.heading)
        return writer.y + self._caption_pt(style, scale) + style.padding_pt

    def _inset_width_pt(self, width_in: float, style: SheetStyle) -> float:
        count = max(1, len(self.maps))
        return (width_in * POINTS_PER_INCH - style.padding_pt * (count + 1)) / count

    def required_height(self, width_in: float, style: SheetStyle, scale: float) -> float:
        """Heading, captions and the smallest map height worth drawing, in points."""
        return self._fixed_pt(width_in, style, scale) + INSET_MIN_HEIGHT_PT

    def max_height(self, width_in: float, style: SheetStyle, scale: float) -> float | None:
        """Height at which the maps reach :data:`INSET_MAX_ASPECT`, in points."""
        tallest = INSET_MAX_ASPECT * self._inset_width_pt(width_in, style)
        return self._fixed_pt(width_in, style, scale) + max(INSET_MIN_HEIGHT_PT, tallest)

    def draw(
        self, figure: Figure, ax: Axes, box: PanelBox, style: SheetStyle, scale: float
    ) -> None:
        """Draw the frame and heading, then each map in its own small axes."""
        draw_frame(figure, ax, box, style)
        writer = _Writer(box, style, scale, (figure, ax))
        writer.heading(self.heading)
        if not self.maps:
            return
        gap = style.padding_pt
        top = writer.y
        height = box.height_pt - top - self._caption_pt(style, scale) - style.padding_pt
        width = self._inset_width_pt(box.width, style)
        page_width, page_height = (float(v) for v in figure.get_size_inches())
        for index, inset in enumerate(self.maps):
            left = gap + index * (width + gap)
            left_in, top_in = writer.point(left, top)
            inset_ax = figure.add_axes(
                (
                    left_in / page_width,
                    (top_in - height / POINTS_PER_INCH) / page_height,
                    width / POINTS_PER_INCH / page_width,
                    height / POINTS_PER_INCH / page_height,
                )
            )
            draw_inset(inset_ax, inset, style, width / height)
            caption = _Writer(box, style, scale, (figure, ax))
            caption.y = top + height + 3
            lines = wrap(inset.caption, width, caption.size(style.small_size), SANS_CHAR_WIDTH)
            caption.text(left + width / 2, lines[:2], style.small_size, ha="center", weight="bold")


def _project(geometries: Sequence[Polygonal], crs: CRS) -> list[Polygonal]:
    return [to_polygonal(transform_geometry(g, SIRGAS2000_GEOGRAPHIC, crs)) for g in geometries]


def draw_inset(ax: Axes, inset: InsetMap, style: SheetStyle, aspect: float) -> None:
    """Draw one situation map in ``ax``, framed to ``aspect`` (width / height).

    A highlighted area too small to see at the inset scale also gets a dot.
    """
    context = _project(inset.context, inset.crs)
    highlight = _project(inset.highlight, inset.crs)
    framing = _project(inset.frame, inset.crs) or context or highlight
    ax.set_facecolor("#ffffff")
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_linewidth(0.8)
    if not framing:
        return
    bounds = (
        min(g.bounds[0] for g in framing),
        min(g.bounds[1] for g in framing),
        max(g.bounds[2] for g in framing),
        max(g.bounds[3] for g in framing),
    )
    xmin, xmax, ymin, ymax = fit_extent(bounds, aspect, pad_fraction=0.05)
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("equal", adjustable="box")
    draw_polygons(ax, context, style.context_fill, style.context_edge)
    draw_polygons(ax, highlight, style.highlight_fill, style.highlight_edge, linewidth=0.6)
    for geometry in highlight:
        minx, miny, maxx, maxy = geometry.bounds
        if min(maxx - minx, maxy - miny) < TINY_FRACTION * (xmax - xmin):
            point = geometry.representative_point()
            ax.plot(
                [point.x],
                [point.y],
                marker="o",
                markersize=4.5,
                color=style.highlight_fill,
                markeredgecolor="#000000",
                markeredgewidth=0.7,
                zorder=3,
            )
