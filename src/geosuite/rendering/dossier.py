"""The contents page of the integrated dossier: each section, its pages, its source and one fact.

The page follows the summary pages of the themes: a table takes the place of
the map, and the side column holds the title, the situation maps, the summary
of the dossier and the stamp. Themes that were asked for but left out (they do
not suit the unit, or their source failed) keep their row, in grey italics,
with the reason in place of the fact, so the reader sees what is missing.

The table measures itself before it is drawn: its text is set as large as the
rows allow (up to 150 % of the normal size, so a short table fills the page),
down to 60 %; rows that still do not fit are left out with a note (the JSON
manifest of the dossier lists every section).

Example:
    >>> rows = [ContentsRow("Declividade", "3-4", "NASA NASADEM", "predomina Ondulado (33,0%)")]
    >>> figure, scale = render_contents(rows, MapSheet(), [])  # doctest: +SKIP
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle

from geosuite.log import get_logger
from geosuite.rendering.labels import Language, label
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import POINTS_PER_INCH, SANS_CHAR_WIDTH, PanelBox, wrap
from geosuite.rendering.styles import SheetStyle

log = get_logger(__name__)

COLUMN_SHARES: Final = (0.08, 0.24, 0.29, 0.39)
"""Width of the pages, theme, source and fact columns, as shares of the table."""
HEADING_SCALE: Final = 1.3
CELL_PAD_PT: Final = 4.0
ROW_PAD: Final = 0.45
"""Space above and below the text of a row, in lines of body text."""
BOLD_CHAR_WIDTH: Final = 0.64
"""Mean width of a bold sans-serif character, in ems (the theme names are bold)."""
THEME_COLUMN: Final = 1
SOURCE_COLUMN: Final = 2
MAX_SCALE: Final = 1.5
"""Largest font scale: a short table grows to fill the page rather than sit at its top."""
MIN_SCALE: Final = 0.6
SCALE_STEP: Final = 0.05
ZEBRA_COLOR: Final = "#e9ecef"
ROW_RULE_COLOR: Final = "#ced4da"


@dataclass(frozen=True, slots=True)
class ContentsRow:
    """One line of the contents.

    Attributes:
        title: Name of the section (``Declividade``).
        pages: Pages of the PDF (``3-4``); a dash for a section left out.
        source: Publisher and edition of its data.
        fact: One fact from the section, or why it was left out.
        missing: The section was asked for but is not in the dossier.
    """

    title: str
    pages: str
    source: str
    fact: str
    missing: bool = False


@dataclass(frozen=True, slots=True)
class _Cells:
    """The wrapped text of one row and its height, in points."""

    row: ContentsRow
    lines: tuple[tuple[str, ...], ...]
    height: float


@dataclass(frozen=True, slots=True)
class ContentsLayout:
    """How the table fits its panel.

    Attributes:
        scale: Font scale of the table (1 at the normal size; up to 1.5 for few rows).
        shown: Rows that fit, from the first.
        total: Rows asked for.
    """

    scale: float
    shown: int
    total: int

    @property
    def complete(self) -> bool:
        """Every row fits."""
        return self.shown == self.total


class _Table:
    """Measures and draws the contents table inside a panel box, top-down, in points."""

    def __init__(
        self, rows: Sequence[ContentsRow], box: PanelBox, style: SheetStyle, lang: Language
    ) -> None:
        self.rows = tuple(rows)
        self.box = box
        self.style = style
        self.lang = lang

    def _size(self, base: float, scale: float) -> float:
        return base * scale

    def _line(self, scale: float) -> float:
        return self._size(self.style.body_size, scale) * self.style.line_spacing

    def _widths(self) -> list[float]:
        usable = self.box.width_pt - 2 * self.style.padding_pt
        return [share * usable for share in COLUMN_SHARES]

    def _cells(self, row: ContentsRow, scale: float) -> _Cells:
        size = self._size(self.style.body_size, scale)
        texts = (row.pages, row.title, row.source, row.fact)
        lines = tuple(
            tuple(wrap(text, width - 2 * CELL_PAD_PT, size, _char_width(column)))
            for column, (text, width) in enumerate(zip(texts, self._widths(), strict=True))
        )
        line = self._line(scale)
        height = max(len(cell) for cell in lines) * line + 2 * ROW_PAD * line
        return _Cells(row, lines, height)

    def _head_height(self, scale: float) -> float:
        style = self.style
        heading = self._size(style.heading_size * HEADING_SCALE, scale) * style.line_spacing
        note = self._size(style.small_size, scale) * style.line_spacing
        columns = self._size(style.small_size, scale) * style.line_spacing
        return style.padding_pt + heading + note + 2 * columns

    def _footer_height(self, scale: float) -> float:
        return self._size(self.style.small_size, scale) * self.style.line_spacing * 2

    def layout(self) -> ContentsLayout:
        """The largest scale at which every row fits, or the rows that fit at the smallest."""
        scale = MAX_SCALE
        while True:
            shown = self._fitting(scale)
            if shown == len(self.rows) or scale <= MIN_SCALE + 1e-9:
                break
            scale = max(MIN_SCALE, round(scale - SCALE_STEP, 2))
        return ContentsLayout(scale=scale, shown=shown, total=len(self.rows))

    def _fitting(self, scale: float) -> int:
        """Rows that fit at ``scale``: all of them, or as many as leave room for the note."""
        room = self.box.height_pt - self.style.padding_pt - self._head_height(scale)
        heights = [self._cells(row, scale).height for row in self.rows]
        if sum(heights) <= room:
            return len(heights)
        room -= self._footer_height(scale)
        shown, used = 0, 0.0
        while used + heights[shown] <= room:  # stops before the end: the rows overflow
            used += heights[shown]
            shown += 1
        return shown

    def draw(self, figure: Figure, ax: Axes, layout: ContentsLayout) -> None:
        """Draw the heading, the column names and the rows that fit."""
        style, scale = self.style, layout.scale
        pad = style.padding_pt
        y = pad
        heading = self._size(style.heading_size * HEADING_SCALE, scale)
        self._text(figure, ax, (pad, y), label("dossier_contents", self.lang), heading, bold=True)
        y += heading * style.line_spacing
        small = self._size(style.small_size, scale)
        note = label("dossier_contents_note", self.lang)
        self._text(figure, ax, (pad, y), note, small, color=style.muted_text, italic=True)
        y += small * style.line_spacing * 2
        names = (
            label("dossier_column_pages", self.lang),
            label("dossier_column_theme", self.lang),
            label("dossier_column_source", self.lang),
            label("dossier_column_highlight", self.lang),
        )
        for x, name in zip(self._lefts(), names, strict=True):
            self._text(figure, ax, (x + CELL_PAD_PT, y), name.upper(), small, bold=True)
        y += small * style.line_spacing
        self._rule(figure, ax, y, style.rule_color, 0.9)
        for index, row in enumerate(self.rows[: layout.shown]):
            cells = self._cells(row, scale)
            if index % 2:
                self._band(figure, ax, y, cells.height)
            self._row(figure, ax, cells, y + ROW_PAD * self._line(scale), scale)
            y += cells.height
            self._rule(figure, ax, y, ROW_RULE_COLOR, 0.5)
        if not layout.complete:
            missing = label("dossier_contents_overflow", self.lang)
            self._text(figure, ax, (pad, y + small * 0.5), missing, small, italic=True)

    def _lefts(self) -> list[float]:
        lefts, x = [], self.style.padding_pt
        for width in self._widths():
            lefts.append(x)
            x += width
        return lefts

    def _row(self, figure: Figure, ax: Axes, cells: _Cells, top: float, scale: float) -> None:
        style = self.style
        size = self._size(style.body_size, scale)
        color = style.muted_text if cells.row.missing else style.text_color
        for column, (x, lines) in enumerate(zip(self._lefts(), cells.lines, strict=True)):
            for number, text in enumerate(lines):
                self._text(
                    figure,
                    ax,
                    (x + CELL_PAD_PT, top + number * self._line(scale)),
                    text,
                    size,
                    bold=column == THEME_COLUMN and not cells.row.missing,
                    color=style.muted_text if column == SOURCE_COLUMN else color,
                    italic=cells.row.missing,
                )

    def _point(self, x_pt: float, y_pt: float) -> tuple[float, float]:
        return (self.box.left + x_pt / POINTS_PER_INCH, self.box.top - y_pt / POINTS_PER_INCH)

    def _text(  # noqa: PLR0913 - mirrors matplotlib's text keywords
        self,
        figure: Figure,
        ax: Axes,
        at: tuple[float, float],
        text: str,
        size: float,
        *,
        bold: bool = False,
        color: str | None = None,
        italic: bool = False,
    ) -> None:
        ax.text(
            *self._point(*at),
            text,
            fontsize=size,
            fontfamily=self.style.family,
            fontweight="bold" if bold else "normal",
            fontstyle="italic" if italic else "normal",
            color=color or self.style.text_color,
            ha="left",
            va="top",
            transform=figure.dpi_scale_trans,
            clip_on=False,
        )

    def _rule(self, figure: Figure, ax: Axes, y: float, color: str, width: float) -> None:
        pad = self.style.padding_pt
        (x0, y0), (x1, y1) = self._point(pad, y), self._point(self.box.width_pt - pad, y)
        ax.add_line(
            Line2D(
                [x0, x1],
                [y0, y1],
                color=color,
                linewidth=width,
                transform=figure.dpi_scale_trans,
                clip_on=False,
            )
        )

    def _band(self, figure: Figure, ax: Axes, y: float, height: float) -> None:
        pad = self.style.padding_pt
        left, top = self._point(pad, y)
        width = (self.box.width_pt - 2 * pad) / POINTS_PER_INCH
        ax.add_patch(
            Rectangle(
                (left, top - height / POINTS_PER_INCH),
                width,
                height / POINTS_PER_INCH,
                facecolor=ZEBRA_COLOR,
                edgecolor="none",
                transform=figure.dpi_scale_trans,
                clip_on=False,
                zorder=0.5,
            )
        )


def _char_width(column: int) -> float:
    """Width used to wrap a column: the theme names are bold, the rest regular."""
    return BOLD_CHAR_WIDTH if column == THEME_COLUMN else SANS_CHAR_WIDTH


def contents_layout(
    rows: Sequence[ContentsRow], sheet: MapSheet, lang: Language = Language.PT_BR
) -> ContentsLayout:
    """How the contents table fits the map panel of ``sheet``, without drawing it."""
    return _Table(rows, sheet.boxes().map_panel, sheet.style, lang).layout()


def render_contents(
    rows: Sequence[ContentsRow], sheet: MapSheet, panels: Sequence[SidePanel]
) -> tuple[Figure, ContentsLayout]:
    """Draw the contents page: the table in the map panel, ``panels`` in the column.

    Returns:
        The figure and how the table fitted (its font scale and the rows shown).
    """
    figure, page, boxes = sheet.new_page()
    table = _Table(rows, boxes.map_panel, sheet.style, sheet.lang)
    layout = table.layout()
    if not layout.complete:
        log.warning(
            "The contents list %d of %d sections; the others are in the JSON of the dossier",
            layout.shown,
            layout.total,
        )
    table.draw(figure, page, layout)
    sheet.draw_column(figure, page, panels)
    return figure, layout
