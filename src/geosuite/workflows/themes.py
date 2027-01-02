"""Use case: the report of a raster theme (slope, soil, climate, vegetation, forests) for a unit.

Every theme of the catalog (:data:`geosuite.domain.catalog.THEMES`) is drawn
the same way:

* a **map page**: the classes of the theme clipped to the unit, over the
  basemap, with the area and share of each class, the statistics of the
  variable, situation maps and the technical stamp;
* a **summary page**: the theme's charts (class shares, distribution, series
  per year or month, scenes, totals), the area of each class, the statistics
  and the notes on method and caveats.

It is written as one PDF (300 dpi), a PNG per page, the
:class:`~geosuite.domain.themes.results.ThemeResult` as JSON and the area of
each class as CSV. Areas and statistics come from Earth Engine (sums on the
server), map pixels at the print resolution on the grid of the map frame;
both are cached, so rebuilding a report only redraws it.

:meth:`ThemeService.build` measures and draws in one call. A caller that runs
several themes at once (the integrated dossier) measures them in parallel with
:meth:`~ThemeService.analyse` and :meth:`~ThemeService.prefetch`, which also
fetch the map pixels, and then draws them one by one with
:meth:`~ThemeService.draw`, which only reads the cache.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> with open_theme_service(load_settings()) as service:  # doctest: +SKIP
    ...     unit = service.aois.municipality("Juiz de Fora", uf="MG")
    ...     report = service.build(service.aois.boundary(unit), get_theme("slope"))
    ...     export_theme(report, Path("outputs/jf_declividade.pdf"))
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Final

import numpy as np
from matplotlib.figure import Figure
from numpy.typing import NDArray

from geosuite import __version__
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.earthengine.client import EarthEngineClient
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.analyses.themes import ThemeAnalysis
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, crs_label
from geosuite.core.geometry import Polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import Layer
from geosuite.domain.periods import Period
from geosuite.domain.themes.base import Theme, text
from geosuite.domain.themes.results import ThemeResult
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider, CachePolicy, EarthEngineGateway
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language, label
from geosuite.rendering.land_cover import legend_language
from geosuite.rendering.layout import MainMap, MapFrame, MapSheet, SidePanel
from geosuite.rendering.raster import ClassRasterLayer
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.themes import (
    render_theme_summary,
    share_base,
    theme_areas_panel,
    theme_legend_panel,
    theme_notes_panel,
    theme_statistics_panel,
)
from geosuite.reporting.documents import pdf_metadata, write_csv, write_json, write_pdf, write_png
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.sheets import (
    PageContext,
    StateContext,
    context_lines,
    locator_panel,
    sources_of,
    title_panel,
)

log = get_logger(__name__)

CONTEXT_QUALITY: Final = MeshQuality.MINIMA
PAGE_NAMES: Final = {Language.PT_BR: ("mapa", "resumo"), Language.EN: ("map", "summary")}
CSV_HEADER: Final = ("class_id", "class_name", "area_ha", "share")


@dataclass(frozen=True, slots=True)
class ThemeReportOptions:
    """What the report covers and how it is printed.

    Attributes:
        period: Period of the theme; ``None`` uses the theme's default.
        paper: Page format.
        basemap: Background of the map, around the classified area.
        lang: Language of every text.
        author: Printed in the stamp.
        organization: Printed in the stamp.
        tile_cache: Folder for basemap tiles.
        today: Date in the stamp and of the default period (today when ``None``).
    """

    period: Period | None = None
    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None


@dataclass(frozen=True, slots=True)
class ThemeReport:
    """A drawn report: the result, its pages and a short name per page (used for PNGs)."""

    aoi: AOI
    theme: Theme
    result: ThemeResult
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: ThemeReportOptions = field(default_factory=ThemeReportOptions)


@dataclass(frozen=True, slots=True)
class LayerPixels:
    """Classes of a theme on a map grid, read through the gateway.

    It is the :data:`~geosuite.rendering.raster.PixelSource` of the map page:
    rendering calls it with the grid of the measured frame.
    """

    gateway: EarthEngineGateway
    layer: Layer
    region: Polygonal
    unit_label: str

    def __call__(self, grid: PixelGrid) -> NDArray[np.uint8]:
        """Class values on ``grid``, 0 outside the unit."""
        return self.gateway.layer_pixels(self.layer, self.region, grid, label=self.unit_label)


class ThemeService:
    """Measure and draw raster theme reports from official boundaries and Earth Engine."""

    def __init__(
        self, aois: AOIService, context: BoundaryProvider, gateway: EarthEngineGateway
    ) -> None:
        """Combine the sources of a report.

        Args:
            aois: Resolves units and fetches the boundary that is mapped.
            context: State boundaries for the situation maps (a coarse mesh is enough).
            gateway: Earth Engine (or a fake in tests).
        """
        self.aois = aois
        self._gateway = gateway
        self._states = StateContext(context)

    def analyse(self, aoi: AOI, theme: Theme, period: Period | None = None) -> ThemeResult:
        """Measure ``theme`` over ``aoi`` without drawing anything.

        Args:
            aoi: The unit and its boundary.
            theme: The theme, from :data:`~geosuite.domain.catalog.THEMES`.
            period: Period to measure; ``None`` uses the theme's default.
        """
        chosen = period if period is not None else theme.default_period(date.today())
        return ThemeAnalysis(self._gateway, theme).run(aoi, chosen)

    def prefetch(
        self,
        aoi: AOI,
        theme: Theme,
        result: ThemeResult,
        options: ThemeReportOptions | None = None,
    ) -> None:
        """Fetch the pixels of the map page of ``result``, so :meth:`draw` reads them cached.

        The frame of the map depends only on the unit and the paper
        (:meth:`~geosuite.rendering.layout.MapSheet.window`), so the grid asked
        for here is exactly the grid the drawing asks for.

        Raises:
            EarthEngineError: If Earth Engine fails.
        """
        options = options or ThemeReportOptions()
        metric = aoi.metric_crs()
        raster = self._raster(aoi, aoi.to_crs(SIRGAS2000_GEOGRAPHIC), theme, result)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=options.lang)
        window = sheet.window(MainMap(crs=metric, outlines=(aoi.to_crs(metric).geometry,)))
        raster.source(raster.grid(metric, window.extent, window.size_in))

    def build(
        self, aoi: AOI, theme: Theme, options: ThemeReportOptions | None = None
    ) -> ThemeReport:
        """Measure ``theme`` over ``aoi`` and draw the map and summary pages.

        Raises:
            ValueError: If the period does not suit the theme.
            EarthEngineError: If Earth Engine fails.
        """
        options = options or ThemeReportOptions()
        today = options.today or date.today()
        period = options.period if options.period is not None else theme.default_period(today)
        result = ThemeAnalysis(self._gateway, theme).run(aoi, period)
        return self.draw(aoi, theme, result, options)

    def draw(
        self,
        aoi: AOI,
        theme: Theme,
        result: ThemeResult,
        options: ThemeReportOptions | None = None,
    ) -> ThemeReport:
        """Draw the map and summary pages of a result measured by :meth:`analyse`.

        Raises:
            EarthEngineError: If the map pixels are not cached and Earth Engine fails.
        """
        options = options or ThemeReportOptions()
        today = options.today or date.today()
        lang = options.lang
        names = legend_language(lang)
        data = tuple(
            (text(theme.data_label, names), item)
            for item in result.provenance
            if item.uri == theme.source.uri
        )
        page = PageContext(
            aoi=aoi,
            geographic=aoi.to_crs(SIRGAS2000_GEOGRAPHIC),
            states=self._states.states(),
            sources=(*sources_of(aoi, self._states.provenance(), lang), *data),
            paper=options.paper,
            lang=lang,
            author=options.author,
            organization=options.organization,
            today=today,
        )
        sheet = MapSheet(options.paper, style=IEF_TR, lang=lang)
        log.info("Drawing the %s %s map of %s", options.paper.display_name, theme.key, aoi.label)
        map_page = self._map_page(sheet, page, options, theme, result)
        log.info("Drawing the %s summary of %s", theme.key, aoi.label)
        summary, _ = render_theme_summary(
            result, theme, sheet, self._summary_panels(page, theme, result)
        )
        return ThemeReport(
            aoi=aoi,
            theme=theme,
            result=result,
            pages=(map_page, summary),
            page_names=PAGE_NAMES[lang],
            options=options,
        )

    def _raster(
        self, aoi: AOI, geographic: AOI, theme: Theme, result: ThemeResult
    ) -> ClassRasterLayer:
        """The classes of ``result`` on the map, read through the gateway."""
        layer = theme.plan(result.period).classes
        source = LayerPixels(self._gateway, layer, geographic.geometry, aoi.label)
        return ClassRasterLayer(source=source, palette=theme.legend.palette())

    def _subtitle(self, theme: Theme, result: ThemeResult) -> str:
        period = theme.describe_period(result.period)
        source = f"{theme.source.publisher} {theme.source.edition}"
        return source if period is None else f"{period} | {source}"

    def _map_page(
        self,
        sheet: MapSheet,
        page: PageContext,
        options: ThemeReportOptions,
        theme: Theme,
        result: ThemeResult,
    ) -> Figure:
        lang, names = page.lang, legend_language(page.lang)
        metric_crs = page.aoi.metric_crs()
        main = MainMap(
            crs=metric_crs,
            outlines=(page.aoi.to_crs(metric_crs).geometry,),
            context_lines=context_lines(page.geographic, page.states, metric_crs),
            basemap=options.basemap,
            tile_cache=options.tile_cache,
            layers=(self._raster(page.aoi, page.geographic, theme, result),),
        )

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            title = title_panel(
                text(theme.title, names), result.unit, lang, self._subtitle(theme, result)
            )
            return [
                SidePanel(title, grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, lang), grow=2.0),
                SidePanel(
                    theme_legend_panel(result, theme, lang, label(basemap.label_key, lang)),
                    grow=1.0,
                ),
                SidePanel(
                    theme_statistics_panel(result, theme, lang, crs_label(frame.crs)), grow=1.0
                ),
                page.stamp(text(theme.product, names), frame),
            ]

        return sheet.render(main, panels).figure

    def _summary_panels(
        self, page: PageContext, theme: Theme, result: ThemeResult
    ) -> list[SidePanel]:
        lang, names = page.lang, legend_language(page.lang)
        title = title_panel(
            f"{text(theme.title, names)} - {label('theme_summary', lang)}",
            result.unit,
            lang,
            self._subtitle(theme, result),
        )
        return [
            SidePanel(title, grow=1.0),
            SidePanel(theme_areas_panel(result, theme, lang), grow=1.0),
            SidePanel(theme_statistics_panel(result, theme, lang), grow=1.0),
            SidePanel(theme_notes_panel(result, theme, lang), grow=1.0),
            page.stamp(text(theme.product, names), None),
        ]


def class_rows(result: ThemeResult, theme: Theme, lang: Language) -> list[list[object]]:
    """Rows of the CSV: every class present, in legend order, with its area and share.

    Shares refer to the mapped area, or to the unit for themes that do not cover it
    (:func:`~geosuite.rendering.themes.share_base`); both are positive when a class is present.
    """
    names = legend_language(lang)
    whole = share_base(result, theme)
    present = {row.class_id for row in result.classes.rows}
    order = [item.id for item in theme.legend.classes if item.id in present]
    order += sorted(present - set(order))
    return [
        [
            class_id,
            theme.legend.name(class_id, names),
            result.area_ha(class_id),
            result.area_ha(class_id) / whole,
        ]
        for class_id in order
    ]


def output_paths(  # noqa: PLR0913 - one switch per kind of file
    report: ThemeReport,
    pdf: Path,
    *,
    png: bool,
    json: bool,
    csv: bool,
    document: bool = True,
) -> list[Path]:
    """Return the files :func:`export_theme` writes, the PDF first.

    PNGs are named after the PDF and the page: ``<name>_mapa.png`` and
    ``<name>_resumo.png`` (``_map`` and ``_summary`` in English).
    """
    paths = [pdf.with_suffix(".pdf")] if document else []
    if png:
        paths += [_png_path(pdf, name) for name in report.page_names]
    if json:
        paths.append(pdf.with_suffix(".json"))
    if csv:
        paths.append(pdf.with_suffix(".csv"))
    return paths


def _png_path(pdf: Path, page: str) -> Path:
    return pdf.with_name(f"{pdf.with_suffix('').name}_{page}.png")


def export_theme(  # noqa: PLR0913 - one switch per kind of file
    report: ThemeReport,
    pdf: Path,
    *,
    png: bool = True,
    json: bool = True,
    csv: bool = True,
    document: bool = True,
) -> list[Path]:
    """Write the report: one PDF with both pages and, next to it, PNGs, JSON and CSV.

    Args:
        report: A report from :meth:`ThemeService.build`.
        pdf: Path of the PDF; the other files share its name.
        png: Also write one PNG per page (200 dpi).
        json: Also write the :class:`~geosuite.domain.themes.results.ThemeResult`.
        csv: Also write the area and share of each class.
        document: Write the PDF; ``False`` writes only the other files (the
            integrated dossier prints the pages in its own PDF).

    Returns:
        The paths written, in the order of :func:`output_paths`.

    Raises:
        ExportError: If a file cannot be written.
    """
    lang, names = report.options.lang, legend_language(report.options.lang)
    metadata = pdf_metadata(
        f"{text(report.theme.product, names)} - {report.aoi.label}",
        author=report.options.author,
        subject=report.aoi.label,
        creator=f"geosuite {__version__}",
    )
    written: list[Path] = []
    if document:
        written.append(write_pdf(list(report.pages), pdf.with_suffix(".pdf"), metadata=metadata))
    if png:
        for figure, name in zip(report.pages, report.page_names, strict=True):
            written.append(write_png(figure, _png_path(pdf, name)))
    if json:
        written.append(write_json(report.result, pdf.with_suffix(".json")))
    if csv:
        rows = class_rows(report.result, report.theme, lang)
        written.append(write_csv(list(CSV_HEADER), rows, pdf.with_suffix(".csv")))
    return written


@contextmanager
def open_theme_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
) -> Iterator[ThemeService]:
    """Build a :class:`ThemeService` on IBGE and Earth Engine and close it afterwards.

    Earth Engine results never expire in the cache: the recipes name fixed
    datasets and periods, so the same request has the same answer
    (``--refresh`` asks again). Earth Engine starts on the first request, so a
    run that only reads the cache needs no credentials.

    Args:
        settings: Cache, HTTP and Earth Engine settings.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of the boundary analysed; the insets use ``minima``.

    Yields:
        The service; HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    results = DiskCache(settings.cache_dir, ttl=None)
    session = EarthEngineSession(
        settings.ee_project, service_account_key=settings.ee_service_account_key
    )
    gateway = EarthEngineClient.on(session, results, policy=policy)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy)
        yield ThemeService(aois, context, gateway)
