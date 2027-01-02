"""Use case: the multitemporal land use and land cover report of a territorial unit.

For any set of years of the catalog edition (MapBiomas Collection 11 by
default), the report has:

* one map page per year: the classified image clipped to the unit, over the
  basemap, with the classes and their areas, level-1 statistics, situation maps
  and the technical stamp;
* a summary page: level-1 shares per year, net change per class, the area of
  the largest classes in the first and last year, the main transitions and
  notes on how the areas were measured.

It is written as one PDF (300 dpi), a PNG per page, the
:class:`~geosuite.domain.land_cover.LandCoverResult` as JSON and the area per
class and year as CSV.

Areas come from Earth Engine (pixel areas summed on the server); map pixels are
requested at the print resolution on the grid of each map frame. Both are
cached, so rebuilding a report only redraws it.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> with open_land_cover_service(load_settings()) as service:  # doctest: +SKIP
    ...     unit = service.aois.municipality("Juiz de Fora", uf="MG")
    ...     report = service.build(service.aois.boundary(unit))
    ...     export_land_cover(report, Path("outputs/jf_uso_solo.pdf"))
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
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
from geosuite.analyses.land_cover import LandCoverAnalysis
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, crs_label
from geosuite.core.geometry import Polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import DEFAULT_LAND_COVER, land_cover_dataset
from geosuite.domain.datasets import ClassificationDataset
from geosuite.domain.land_cover import LandCoverResult
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider, CachePolicy, EarthEngineGateway
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language, label
from geosuite.rendering.land_cover import (
    areas_panel,
    class_legend_panel,
    legend_language,
    notes_panel,
    render_summary,
    statistics_panel,
    transitions_panel,
)
from geosuite.rendering.layout import MainMap, MapFrame, MapSheet, SidePanel
from geosuite.rendering.raster import ClassRasterLayer
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.reporting.documents import (
    pdf_metadata,
    write_csv,
    write_json,
    write_pdf,
    write_png,
)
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
SUMMARY_PAGE: Final = {Language.PT_BR: "resumo", Language.EN: "summary"}
FILE_SUFFIX: Final = {Language.PT_BR: "uso_solo", Language.EN: "land_cover"}
"""End of the file names of the report: ``<unit>_uso_solo.pdf`` (``_land_cover`` in English)."""
CSV_COLUMNS: Final = ("class_id", "class_name", "group_id", "group_name")


@dataclass(frozen=True, slots=True)
class LandCoverReportOptions:
    """What the report covers and how it is printed.

    Attributes:
        years: Years to analyse; ``None`` means one per decade plus the last.
        transitions: Measure the changes between the first and last year.
        maps: Draw one map page per year (the summary page is always drawn).
        paper: Page format.
        basemap: Background of the maps, around the classified area.
        lang: Language of every text.
        author: Printed in the stamp.
        organization: Printed in the stamp.
        tile_cache: Folder for basemap tiles.
        today: Date in the stamp (today when ``None``).
    """

    years: tuple[int, ...] | None = None
    transitions: bool = True
    maps: bool = True
    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None


@dataclass(frozen=True, slots=True)
class LandCoverReport:
    """A drawn report: the result, its pages and a short name per page (used for PNGs)."""

    aoi: AOI
    dataset: ClassificationDataset
    result: LandCoverResult
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: LandCoverReportOptions = field(default_factory=LandCoverReportOptions)


@dataclass(frozen=True, slots=True)
class YearPixels:
    """Class values of one year on a map grid, read through the gateway.

    It is the :data:`~geosuite.rendering.raster.PixelSource` of a map page:
    rendering calls it with the grid of the measured frame.
    """

    gateway: EarthEngineGateway
    dataset: ClassificationDataset
    year: int
    region: Polygonal
    unit_label: str

    def __call__(self, grid: PixelGrid) -> NDArray[np.uint8]:
        """Class values on ``grid``, 0 outside the unit."""
        return self.gateway.class_pixels(
            self.dataset.asset_id,
            self.dataset.band(self.year),
            self.region,
            grid,
            label=f"{self.unit_label} {self.year}",
        )


class LandCoverService:
    """Measure and draw land cover reports from official boundaries and Earth Engine."""

    def __init__(
        self,
        aois: AOIService,
        context: BoundaryProvider,
        gateway: EarthEngineGateway,
        dataset: ClassificationDataset,
    ) -> None:
        """Combine the sources of a report.

        Args:
            aois: Resolves units and fetches the boundary that is mapped.
            context: State boundaries for the situation maps (a coarse mesh is enough).
            gateway: Earth Engine (or a fake in tests).
            dataset: Edition of the land cover data.
        """
        self.aois = aois
        self.dataset = dataset
        self._gateway = gateway
        self._states = StateContext(context)

    def analyse(
        self, aoi: AOI, years: Sequence[int] | None = None, *, transitions: bool = True
    ) -> LandCoverResult:
        """Measure land cover in ``aoi`` without drawing anything.

        Args:
            aoi: The unit and its boundary.
            years: Years to measure; ``None`` means one per decade plus the last.
            transitions: Also measure the changes between the first and last year.
        """
        analysis = LandCoverAnalysis(self._gateway, self.dataset)
        chosen = self.dataset.default_years() if years is None else tuple(years)
        return analysis.run(aoi, chosen, transitions=transitions)

    def prefetch(
        self, aoi: AOI, result: LandCoverResult, options: LandCoverReportOptions | None = None
    ) -> None:
        """Fetch the pixels of every map page of ``result``, so :meth:`draw` reads them cached.

        Nothing is fetched when ``options.maps`` is off (the summary has no map).

        Raises:
            EarthEngineError: If Earth Engine fails.
        """
        options = options or LandCoverReportOptions()
        if not options.maps:
            return
        metric = aoi.metric_crs()
        geographic = aoi.to_crs(SIRGAS2000_GEOGRAPHIC)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=options.lang)
        window = sheet.window(MainMap(crs=metric, outlines=(aoi.to_crs(metric).geometry,)))
        palette = self.dataset.legend.palette()
        for year in result.years:
            source = YearPixels(self._gateway, self.dataset, year, geographic.geometry, aoi.label)
            raster = ClassRasterLayer(source=source, palette=palette)
            source(raster.grid(metric, window.extent, window.size_in))

    def build(self, aoi: AOI, options: LandCoverReportOptions | None = None) -> LandCoverReport:
        """Measure land cover in ``aoi`` and draw every page of the report.

        Args:
            aoi: The unit and its boundary, in any CRS.
            options: Years, pages, paper, language and stamp fields.

        Returns:
            The result and the pages; nothing is written yet (see :func:`export_land_cover`).

        Raises:
            ValueError: If a year is outside the edition.
            EarthEngineError: If Earth Engine fails.
        """
        options = options or LandCoverReportOptions()
        result = self.analyse(aoi, options.years, transitions=options.transitions)
        return self.draw(aoi, result, options)

    def draw(
        self, aoi: AOI, result: LandCoverResult, options: LandCoverReportOptions | None = None
    ) -> LandCoverReport:
        """Draw the pages of a result measured by :meth:`analyse`.

        Args:
            aoi: The unit and its boundary, in any CRS.
            result: The areas of every year (and the transitions).
            options: Pages, paper, language and stamp fields; the years are the result's.

        Raises:
            EarthEngineError: If the map pixels are not cached and Earth Engine fails.
        """
        options = options or LandCoverReportOptions()
        lang = options.lang
        states = self._states.states()
        cover = tuple(
            (label("land_cover_data", lang), item)
            for item in result.provenance
            if item.uri == self.dataset.asset_id
        )
        page = PageContext(
            aoi=aoi,
            geographic=aoi.to_crs(SIRGAS2000_GEOGRAPHIC),
            states=states,
            sources=(*sources_of(aoi, self._states.provenance(), lang), *cover),
            paper=options.paper,
            lang=lang,
            author=options.author,
            organization=options.organization,
            today=options.today or date.today(),
        )
        sheet = MapSheet(options.paper, style=IEF_TR, lang=lang)
        pages: list[Figure] = []
        names: list[str] = []
        if options.maps:
            for year in result.years:
                pages.append(self._map_page(sheet, page, options, result, year))
                names.append(str(year))
        log.info("Drawing the land cover summary of %s", aoi.label)
        figure, _ = render_summary(
            result, self.dataset.legend, sheet, self._summary_panels(page, result)
        )
        pages.append(figure)
        names.append(SUMMARY_PAGE[lang])
        return LandCoverReport(
            aoi=aoi,
            dataset=self.dataset,
            result=result,
            pages=tuple(pages),
            page_names=tuple(names),
            options=options,
        )

    def _edition(self, years: str) -> str:
        return f"{years} | {self.dataset.publisher} {self.dataset.edition}"

    def _map_page(
        self,
        sheet: MapSheet,
        page: PageContext,
        options: LandCoverReportOptions,
        result: LandCoverResult,
        year: int,
    ) -> Figure:
        lang, legend = page.lang, self.dataset.legend
        log.info(
            "Drawing the %s land cover map of %s in %d",
            options.paper.display_name,
            page.aoi.label,
            year,
        )
        metric_crs = page.aoi.metric_crs()
        source = YearPixels(
            self._gateway, self.dataset, year, page.geographic.geometry, page.aoi.label
        )
        main = MainMap(
            crs=metric_crs,
            outlines=(page.aoi.to_crs(metric_crs).geometry,),
            context_lines=context_lines(page.geographic, page.states, metric_crs),
            basemap=options.basemap,
            tile_cache=options.tile_cache,
            layers=(ClassRasterLayer(source=source, palette=legend.palette()),),
        )

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            title = title_panel(
                label("land_cover_map", lang), result.unit, lang, self._edition(str(year))
            )
            legend_note = label(basemap.label_key, lang)
            return [
                SidePanel(title, grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, lang), grow=2.0),
                SidePanel(class_legend_panel(result, year, legend, lang, legend_note), grow=1.0),
                SidePanel(
                    statistics_panel(result, year, legend, lang, crs_label(frame.crs)), grow=1.0
                ),
                page.stamp(label("land_cover_product", lang), frame),
            ]

        return sheet.render(main, panels).figure

    def _summary_panels(self, page: PageContext, result: LandCoverResult) -> list[SidePanel]:
        lang, legend = page.lang, self.dataset.legend
        first, last = result.years[0], result.years[-1]
        span = str(first) if first == last else f"{first}-{last}"
        title = title_panel(
            label("land_cover_summary", lang), result.unit, lang, self._edition(span)
        )
        panels = [
            SidePanel(title, grow=1.0),
            SidePanel(areas_panel(result, legend, lang), grow=1.0),
        ]
        transitions = transitions_panel(result, legend, lang)
        if transitions is not None:
            panels.append(SidePanel(transitions, grow=1.0))
        panels.append(SidePanel(notes_panel(result, self.dataset, lang), grow=1.0))
        panels.append(page.stamp(label("land_cover_summary_product", lang), None))
        return panels


def area_rows(
    result: LandCoverResult, dataset: ClassificationDataset, lang: Language
) -> list[list[object]]:
    """Rows of the CSV: one per class found in any year, with its area (ha) in each year.

    Classes are ordered as in the report (largest in the last year first).
    """
    legend, names = dataset.legend, legend_language(lang)
    rows: list[list[object]] = []
    for class_id in result.class_ids():
        group = legend.group_of(class_id)
        rows.append(
            [
                class_id,
                legend.name(class_id, names),
                "" if group is None else group.id,
                "" if group is None else group.name(names),
                *(result.area_ha(year, class_id) for year in result.years),
            ]
        )
    return rows


def output_paths(  # noqa: PLR0913 - one switch per kind of file
    report: LandCoverReport,
    pdf: Path,
    *,
    png: bool,
    json: bool,
    csv: bool,
    document: bool = True,
) -> list[Path]:
    """Return the files :func:`export_land_cover` writes, the PDF first.

    PNGs are named after the PDF and the page: ``<name>_<year>.png`` and
    ``<name>_resumo.png`` (``_summary`` in English).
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


def export_land_cover(  # noqa: PLR0913 - one switch per kind of file
    report: LandCoverReport,
    pdf: Path,
    *,
    png: bool = True,
    json: bool = True,
    csv: bool = True,
    document: bool = True,
) -> list[Path]:
    """Write the report: one PDF with every page and, next to it, PNGs, JSON and CSV.

    Args:
        report: A report from :meth:`LandCoverService.build`.
        pdf: Path of the PDF; the other files share its name.
        png: Also write one PNG per page (200 dpi).
        json: Also write the :class:`~geosuite.domain.land_cover.LandCoverResult`.
        csv: Also write the area of each class in each year, in hectares.
        document: Write the PDF; ``False`` writes only the other files.

    Returns:
        The paths written, in the order of :func:`output_paths`.

    Raises:
        ExportError: If a file cannot be written.
    """
    lang = report.options.lang
    title = f"{label('land_cover_summary_product', lang)} - {report.aoi.label}"
    metadata = pdf_metadata(
        title,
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
        header = [*CSV_COLUMNS, *(f"area_ha_{year}" for year in report.result.years)]
        rows = area_rows(report.result, report.dataset, lang)
        written.append(write_csv(header, rows, pdf.with_suffix(".csv")))
    return written


@contextmanager
def open_land_cover_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
    dataset_key: str = DEFAULT_LAND_COVER,
) -> Iterator[LandCoverService]:
    """Build a :class:`LandCoverService` on IBGE and Earth Engine and close it afterwards.

    Earth Engine results never expire in the cache: an edition is a fixed asset,
    so the same request always has the same answer (``--refresh`` asks again).
    Earth Engine itself starts on the first request, so a run that only reads
    the cache needs no credentials.

    Args:
        settings: Cache, HTTP and Earth Engine settings.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of the boundary analysed; the insets use ``minima``.
        dataset_key: Catalog key of the edition.

    Yields:
        The service; HTTP connections are closed when the block exits.

    Raises:
        ConfigurationError: If the dataset key is unknown.
    """
    dataset = land_cover_dataset(dataset_key)
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    results = DiskCache(settings.cache_dir, ttl=None)
    session = EarthEngineSession(
        settings.ee_project, service_account_key=settings.ee_service_account_key
    )
    gateway = EarthEngineClient.on(session, results, policy=policy, scale_m=dataset.scale_m)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy)
        yield LandCoverService(aois, context, gateway, dataset)
