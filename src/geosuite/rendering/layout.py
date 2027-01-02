"""The map sheet: a framed main map on the left and a column of panels on the right.

The layout follows the v1 maps made for the IEF-MG terms of reference, but it
is computed in inches from the paper size instead of a fixed 24 x 17 inch grid:

* the main map keeps the exact page size (no ``bbox_inches="tight"``), so the
  scale printed on the sheet is the scale on paper;
* the map is drawn in a metric CRS and framed to the aspect of its axes, so
  one map unit has the same length across and up the page;
* fonts and line widths follow the page height (:attr:`PaperSize.type_scale`);
* the side column gives each panel the height it measures, shares the slack
  among the panels that can grow (the situation maps) and shrinks the fonts
  of a column that would overflow, with an ``[AVISO]``.

The panels depend on the map (the stamp prints the scale, the legend the
basemap), so :meth:`MapSheet.render` draws the map first and then asks a
callable for the panels, giving it the :class:`MapFrame` it measured.

Example:
    >>> from geosuite.rendering.layout import MainMap, MapSheet  # doctest: +SKIP
    >>> sheet = MapSheet(PaperSize.A3)  # doctest: +SKIP
    >>> rendered = sheet.render(MainMap(crs, (outline,)), lambda frame: [])  # doctest: +SKIP
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Protocol

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from pyproj import CRS, Transformer

from geosuite.core.cartography import (
    METERS_PER_INCH,
    ScaleBarSpec,
    fit_extent,
    ground_meters_per_unit,
    nominal_scale,
    tile_zoom,
)
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.log import get_logger
from geosuite.rendering.basemaps import Basemap, add_basemap
from geosuite.rendering.cartography import (
    Extent,
    draw_graticule,
    draw_north_arrow,
    draw_outline,
    draw_polygons,
    draw_scale_bar,
)
from geosuite.rendering.labels import Language, format_number, label
from geosuite.rendering.panels import POINTS_PER_INCH, Panel, PanelBox, draw_frame
from geosuite.rendering.styles import IEF_TR, PaperSize, SheetStyle

log = get_logger(__name__)

MIN_FONT_SCALE: Final = 0.6
QUIET_FONT_SCALE: Final = 0.85
"""Font reductions down to this scale are routine (A4) and logged as [INFO], not [AVISO]."""
FONT_SCALE_STEP: Final = 0.05
EPSILON: Final = 1e-9
COLUMN_FRACTION: Final = 0.255
"""Share of the page width taken by the side column."""
MAP_INNER_PAD_IN: Final = 0.12
TICK_ROOM_PT: Final = 22.0
"""Room for tick marks and coordinate labels on the left and bottom of the map."""
BASEMAP_DPI: Final = 150.0


class MapLayer(Protocol):
    """Something drawn on the main map between the basemap and the boundaries.

    Thematic maps add their data this way (a classified raster, for example)
    without changing the layout: the layer receives the axes once the extent
    and the printed size are known.
    """

    def draw(self, ax: Axes, crs: CRS, extent: Extent, size_in: tuple[float, float]) -> None:
        """Draw into ``ax`` (limits ``extent`` in ``crs``), printed at ``size_in`` inches."""
        ...


@dataclass(frozen=True, slots=True)
class MainMap:
    """What the main map shows. Geometries are in ``crs``, a projected CRS in meters."""

    crs: CRS
    outlines: tuple[Polygonal, ...]
    """Areas of interest, drawn as white outlines with a black halo."""
    context_lines: tuple[Polygonal, ...] = ()
    """Boundaries drawn as thin lines for context (state limits, for instance)."""
    basemap: Basemap = Basemap.ESRI
    tile_cache: Path | None = None
    pad_fraction: float = 0.08
    layers: tuple[MapLayer, ...] = ()
    """Thematic layers, drawn in order over the basemap and under the boundaries."""


@dataclass(frozen=True, slots=True)
class MapFrame:
    """What was measured while drawing the main map.

    Attributes:
        crs: CRS of the map.
        extent: ``(xmin, xmax, ymin, ymax)`` in map units.
        printed_size_in: Width and height of the map frame on paper, in inches.
        meters_per_unit: Ground meters per map unit at the center.
        scale_denominator: N of the nominal scale ``1:N``.
        scale_bar: The scale bar drawn.
        north_angle_deg: Rotation of the north arrow, clockwise from up.
        attribution: Basemap attribution, ``None`` when no tiles were drawn.
        tile_zoom: Zoom level of the tiles requested, ``None`` without a basemap.
    """

    crs: CRS
    extent: Extent
    printed_size_in: tuple[float, float]
    meters_per_unit: float
    scale_denominator: int
    scale_bar: ScaleBarSpec
    north_angle_deg: float
    attribution: str | None
    tile_zoom: int | None

    @property
    def ground_size_m(self) -> tuple[float, float]:
        """Ground width and height of the frame, in meters, at the center scale."""
        xmin, xmax, ymin, ymax = self.extent
        return ((xmax - xmin) * self.meters_per_unit, (ymax - ymin) * self.meters_per_unit)


@dataclass(frozen=True, slots=True)
class MapWindow:
    """Where the main map lands, known before anything is drawn.

    Attributes:
        extent: ``(xmin, xmax, ymin, ymax)`` the map shows, in map units.
        size_in: Width and height of the map frame on paper, in inches.
    """

    extent: Extent
    size_in: tuple[float, float]


@dataclass(frozen=True, slots=True)
class SidePanel:
    """A panel of the side column and its share of any spare height."""

    panel: Panel
    grow: float = 0.0


type PanelFactory = Callable[[MapFrame], Sequence[SidePanel]]


@dataclass(frozen=True, slots=True)
class SheetBoxes:
    """Where things go on the page, in inches from the lower-left corner."""

    map_panel: PanelBox
    map_axes: PanelBox
    column: PanelBox
    gap: float


@dataclass(frozen=True, slots=True)
class RenderedSheet:
    """A finished sheet: the figure, the measured map frame and the font scale used."""

    figure: Figure
    frame: MapFrame
    font_scale: float = 1.0
    panel_heights_in: tuple[float, ...] = field(default=())


class MapSheet:
    """Lay out and draw a map sheet on a given paper size."""

    def __init__(
        self,
        paper: PaperSize = PaperSize.A3,
        *,
        style: SheetStyle = IEF_TR,
        lang: Language = Language.PT_BR,
    ) -> None:
        """Prepare a sheet.

        Args:
            paper: Page format, landscape.
            style: Colors, line widths and font sizes for A3; they are scaled to
                the paper (:attr:`PaperSize.type_scale`).
            lang: Language of the coordinates and scale bar.
        """
        self.paper = paper
        self.lang = lang
        self.style = style.scaled(paper.type_scale)

    def boxes(self) -> SheetBoxes:
        """Compute the map and column rectangles for this paper."""
        width, height = self.paper.size_in
        margin = max(0.18, 0.022 * height)
        gap = 0.6 * margin
        column_width = COLUMN_FRACTION * width
        map_panel = PanelBox(
            margin, margin, width - 2 * margin - gap - column_width, height - 2 * margin
        )
        tick_room = TICK_ROOM_PT * self.paper.type_scale / POINTS_PER_INCH
        map_axes = PanelBox(
            map_panel.left + MAP_INNER_PAD_IN + tick_room,
            map_panel.bottom + MAP_INNER_PAD_IN + tick_room,
            map_panel.width - 2 * MAP_INNER_PAD_IN - tick_room,
            map_panel.height - 2 * MAP_INNER_PAD_IN - tick_room,
        )
        column = PanelBox(width - margin - column_width, margin, column_width, height - 2 * margin)
        return SheetBoxes(map_panel=map_panel, map_axes=map_axes, column=column, gap=gap)

    def render(self, main: MainMap, panels: PanelFactory) -> RenderedSheet:
        """Draw the main map, then the panels returned by ``panels`` for its frame.

        Args:
            main: Geometries, CRS and basemap of the main map.
            panels: Builds the side column from the measured map frame.

        Returns:
            The figure (not yet saved) with what was measured.

        Raises:
            ValueError: If there is nothing to frame in the main map.
        """
        window = self.window(main)
        figure, page, boxes = self.new_page()
        frame = self._draw_main_map(figure, boxes.map_axes, main, window.extent)
        scale, heights = self.draw_column(figure, page, panels(frame))
        return RenderedSheet(figure=figure, frame=frame, font_scale=scale, panel_heights_in=heights)

    def new_page(self) -> tuple[Figure, Axes, SheetBoxes]:
        """Start a page: the figure, an axes over the whole page (in page fractions) and the boxes.

        The framed map panel is already drawn; pages without a map (charts,
        tables) put their own axes inside ``boxes.map_panel``.
        """
        figure = Figure(figsize=self.paper.size_in, facecolor=self.style.page_color)
        boxes = self.boxes()
        page = figure.add_axes((0.0, 0.0, 1.0, 1.0))
        page.set_axis_off()
        page.set_xlim(0, 1)
        page.set_ylim(0, 1)
        draw_frame(figure, page, boxes.map_panel, self.style)
        return figure, page, boxes

    def window(self, main: MainMap) -> MapWindow:
        """The extent and printed size of the main map of ``main``, without drawing it.

        The frame depends only on the outlines, the padding and the paper, so a
        workflow can request the data of a map layer (Earth Engine pixels) for
        exactly the grid the drawing will ask for, before the drawing starts.

        Raises:
            ValueError: If there is nothing to frame in the main map.
        """
        if not main.outlines:
            raise ValueError("The main map needs at least one outline to frame")
        box = self.boxes().map_axes
        bounds = (
            min(g.bounds[0] for g in main.outlines),
            min(g.bounds[1] for g in main.outlines),
            max(g.bounds[2] for g in main.outlines),
            max(g.bounds[3] for g in main.outlines),
        )
        extent = fit_extent(bounds, box.width / box.height, main.pad_fraction)
        return MapWindow(extent=extent, size_in=(box.width, box.height))

    def add_axes(self, figure: Figure, box: PanelBox) -> Axes:
        """Add an axes covering ``box`` (inches) to a page of this sheet."""
        return self._axes(figure, box)

    def draw_column(
        self, figure: Figure, page: Axes, panels: Sequence[SidePanel]
    ) -> tuple[float, tuple[float, ...]]:
        """Size and draw the side column of a page from :meth:`new_page`.

        Returns:
            The font scale used and the height of each panel, in inches.
        """
        boxes = self.boxes()
        scale, heights = self.fit_column(panels, boxes.column, boxes.gap)
        top = boxes.column.top
        for side, height in zip(panels, heights, strict=True):
            box = PanelBox(boxes.column.left, top - height, boxes.column.width, height)
            side.panel.draw(figure, page, box, self.style, scale)
            top -= height + boxes.gap
        return scale, tuple(heights)

    def _axes(self, figure: Figure, box: PanelBox) -> Axes:
        page_width, page_height = self.paper.size_in
        return figure.add_axes(
            (
                box.left / page_width,
                box.bottom / page_height,
                box.width / page_width,
                box.height / page_height,
            )
        )

    def _draw_main_map(
        self, figure: Figure, box: PanelBox, main: MainMap, extent: Extent
    ) -> MapFrame:
        style, lang = self.style, self.lang
        ax = self._axes(figure, box)
        ax.set_facecolor(style.map_background)
        for spine in ax.spines.values():
            spine.set_linewidth(style.frame_width)
            spine.set_zorder(30)
        xmin, xmax, ymin, ymax = extent
        ax.set_xlim(xmin, xmax)
        ax.set_ylim(ymin, ymax)
        center = ((xmin + xmax) / 2, (ymin + ymax) / 2)
        meters_per_unit = ground_meters_per_unit(main.crs, *center)
        ground_width = (xmax - xmin) * meters_per_unit
        denominator = nominal_scale(ground_width, box.width * METERS_PER_INCH)
        zoom: int | None = None
        if main.basemap is not Basemap.NONE:
            to_geo = Transformer.from_crs(main.crs, SIRGAS2000_GEOGRAPHIC, always_xy=True)
            _, latitude = to_geo.transform(*center)
            ground_height = (ymax - ymin) * meters_per_unit
            zoom = tile_zoom((ground_width, ground_height), box.width, latitude, dpi=BASEMAP_DPI)
        attribution = add_basemap(ax, main.crs, main.basemap, zoom=zoom, cache_dir=main.tile_cache)
        for layer in main.layers:
            layer.draw(ax, main.crs, extent, (box.width, box.height))
            ax.set_xlim(xmin, xmax)
            ax.set_ylim(ymin, ymax)
        if main.context_lines:
            draw_polygons(
                ax,
                list(main.context_lines),
                "none",
                style.context_line_color,
                linewidth=style.context_line_width,
            )
        for outline in main.outlines:
            draw_outline(ax, outline, style)
        draw_graticule(ax, main.crs, extent, style, lang)
        caption = f"1:{format_number(denominator, lang, 0)}"
        spec, _ = draw_scale_bar(ax, main.crs, extent, style, lang, caption=caption)
        angle = draw_north_arrow(ax, main.crs, extent, style)
        return MapFrame(
            crs=main.crs,
            extent=extent,
            printed_size_in=(box.width, box.height),
            meters_per_unit=meters_per_unit,
            scale_denominator=denominator,
            scale_bar=spec,
            north_angle_deg=angle,
            attribution=attribution,
            tile_zoom=zoom if attribution is not None else None,
        )

    def fit_column(
        self, panels: Sequence[SidePanel], column: PanelBox, gap: float
    ) -> tuple[float, list[float]]:
        """Choose a font scale and a height (inches) for each panel of the column.

        Returns:
            The font scale (1 unless the column overflows) and the panel heights.
        """
        if not panels:
            return 1.0, []
        available = column.height * POINTS_PER_INCH - gap * POINTS_PER_INCH * (len(panels) - 1)
        scale = 1.0
        while True:
            needs = [p.panel.required_height(column.width, self.style, scale) for p in panels]
            if sum(needs) <= available or scale <= MIN_FONT_SCALE + 1e-9:
                break
            scale = max(MIN_FONT_SCALE, round(scale - FONT_SCALE_STEP, 2))
        total = sum(needs)
        if total > available:
            log.warning(
                "Side column text does not fit even at %d%% font size; panels were compressed",
                round(MIN_FONT_SCALE * 100),
            )
            heights = [need * available / total for need in needs]
        else:
            if scale < 1.0:
                report = log.warning if scale < QUIET_FONT_SCALE else log.info
                report(
                    "Side column text set at %d%% to fit the %s page",
                    round(scale * 100),
                    self.paper.display_name,
                )
            caps = [p.panel.max_height(column.width, self.style, scale) for p in panels]
            heights = share_slack(needs, [p.grow for p in panels], caps, available - total)
        return scale, [height / POINTS_PER_INCH for height in heights]


def share_slack(
    needs: Sequence[float],
    weights: Sequence[float],
    caps: Sequence[float | None],
    slack: float,
) -> list[float]:
    """Add ``slack`` to ``needs`` in proportion to ``weights``, never past a cap.

    What a capped panel cannot take goes to the others; when every weighted
    panel is capped, the rest is shared equally among the uncapped panels (or
    all of them), so the column always ends at its full height.

    Examples:
        >>> share_slack([10, 10], [1, 1], [None, 12], 10)
        [18.0, 12.0]
        >>> share_slack([10, 10], [0, 0], [None, None], 4)
        [12.0, 12.0]
    """
    heights = [float(need) for need in needs]

    def has_room(index: int) -> bool:
        cap = caps[index]
        return cap is None or cap > heights[index] + EPSILON

    open_panels = [index for index in range(len(heights)) if has_room(index)]
    remaining = slack
    while remaining > EPSILON and open_panels:
        active = [index for index in open_panels if weights[index] > 0] or open_panels
        total_weight = sum(weights[index] for index in active) or len(active)
        given = 0.0
        for index in active:
            share = remaining * (weights[index] or 1.0) / total_weight
            cap = caps[index]
            room = share if cap is None else min(share, cap - heights[index])
            heights[index] += room
            given += room
        remaining -= given
        open_panels = [index for index in open_panels if has_room(index)]
    if remaining > EPSILON:
        extra = remaining / len(heights)
        heights = [height + extra for height in heights]
    return heights


def scale_text(frame: MapFrame, paper: PaperSize, lang: Language) -> str:
    """Nominal scale with the paper it holds for, e.g. ``1:166.000 (impresso em A3)``."""
    denominator = format_number(frame.scale_denominator, lang, 0)
    return f"1:{denominator} ({label('printed_on', lang)} {paper.display_name})"
