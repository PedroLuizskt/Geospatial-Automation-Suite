"""Use case: the report of a vector theme (soils, relief, vegetation, biomes, drainage) for a unit.

The polygon themes of the catalog (:data:`geosuite.domain.catalog.VECTOR_THEMES`)
are drawn the same way:

* a **map page**: the classes clipped to the unit over the basemap, with the
  area and share of each class, the statistics, situation maps and the stamp;
* a **summary page**: the share of each class (and of the theme's second
  grouping), the area of every class, the statistics and the notes.

The drainage network has its own pages: stretches drawn by Strahler order and
springs on the map; length by order and the longest rivers on the summary.

Each report is written as one PDF (300 dpi), a PNG per page, the result as
JSON, the areas (or the lengths by order) as CSV and the pieces cut to the unit
as a GeoPackage, longitude/latitude on SIRGAS 2000. Features are read from the
IBGE GeoServer (WFS) and from the ANA ArcGIS services, page by page, and every
page is cached, so rebuilding a report reads nothing from the network.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> with open_vector_service(load_settings()) as service:  # doctest: +SKIP
    ...     unit = service.aois.municipality("Juiz de Fora", uf="MG")
    ...     report = service.build(service.aois.boundary(unit), get_vector_theme("soils"))
    ...     export_vector_report(report, Path("outputs/jf_solos.pdf"))
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Final

from matplotlib.figure import Figure
from shapely.geometry.base import BaseGeometry

from geosuite import __version__
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.analyses.drainage import DrainageAnalysis, DrainageOutcome, DrainagePieces
from geosuite.analyses.vectors import ClassPieces, VectorOutcome, VectorThemeAnalysis
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, crs_label
from geosuite.core.overlay import project_all
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.themes.base import DataSource, Text, text
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import DrainageNetwork, DrainageTheme
from geosuite.domain.vector_themes.results import DrainageResult, VectorThemeResult
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider, CachePolicy, FeatureService
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language, label
from geosuite.rendering.land_cover import legend_language
from geosuite.rendering.layout import (
    MainMap,
    MapFrame,
    MapLayer,
    MapSheet,
    PanelFactory,
    SidePanel,
)
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.vectors import (
    LineLayer,
    PointLayer,
    PolygonLayer,
    class_colors,
    drainage_legend_panel,
    drainage_notes_panel,
    drainage_rivers_panel,
    drainage_statistics_panel,
    render_drainage_summary,
    render_vector_summary,
    vector_areas_panel,
    vector_legend_panel,
    vector_notes_panel,
    vector_statistics_panel,
)
from geosuite.reporting.documents import pdf_metadata, write_csv, write_json, write_pdf, write_png
from geosuite.reporting.exporters import FeatureTable, write_feature_tables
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
CLASS_CSV_HEADER: Final = ("class_id", "class_name", "area_ha", "share")
ORDER_CSV_HEADER: Final = ("strahler_order", "length_km", "stretches", "share")
GPKG_CRS: Final = "EPSG:4674"
AREA_DECIMALS: Final = 4
LENGTH_DECIMALS: Final = 4


@dataclass(frozen=True, slots=True)
class VectorReportOptions:
    """How a vector theme report is printed.

    Attributes:
        paper: Page format.
        basemap: Background of the map.
        lang: Language of every text.
        author: Printed in the stamp.
        organization: Printed in the stamp.
        tile_cache: Folder for basemap tiles.
        today: Date in the stamp (today when ``None``).
        network: Drainage network to read; ``None`` chooses by the area of the unit.
    """

    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None
    network: DrainageNetwork | None = None


@dataclass(frozen=True, slots=True)
class VectorReport:
    """A drawn polygon theme report: the result, the pieces cut to the unit and the pages."""

    aoi: AOI
    theme: VectorTheme
    result: VectorThemeResult
    pieces: ClassPieces
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: VectorReportOptions = field(default_factory=VectorReportOptions)


@dataclass(frozen=True, slots=True)
class DrainageReport:
    """A drawn drainage report: the result, the stretches and springs, and the pages."""

    aoi: AOI
    theme: DrainageTheme
    result: DrainageResult
    pieces: DrainagePieces
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: VectorReportOptions = field(default_factory=VectorReportOptions)


def _subtitle(source: DataSource) -> str:
    return f"{source.publisher} | {source.dataset}, {source.edition}"


class VectorThemeService:
    """Measure and draw vector theme reports from official boundaries and feature services."""

    def __init__(
        self, aois: AOIService, context: BoundaryProvider, features: FeatureService
    ) -> None:
        """Combine the sources of a report.

        Args:
            aois: Resolves units and fetches the boundary that is mapped.
            context: State boundaries for the situation maps (a coarse mesh is enough).
            features: IBGE and ANA feature services (or a fake in tests).
        """
        self.aois = aois
        self._features = features
        self._states = StateContext(context)

    def measure(self, aoi: AOI, theme: VectorTheme) -> VectorOutcome:
        """Read a polygon theme around ``aoi`` and measure its classes, without drawing.

        Raises:
            DataSourceError: If a feature service fails.
        """
        return VectorThemeAnalysis(self._features, theme).run(aoi)

    def measure_drainage(
        self, aoi: AOI, theme: DrainageTheme, network: DrainageNetwork | None = None
    ) -> DrainageOutcome:
        """Read the drainage network around ``aoi`` and measure it, without drawing.

        Args:
            aoi: The unit and its boundary.
            theme: The drainage theme.
            network: BHO network to read; ``None`` chooses by the area of the unit.

        Raises:
            DataSourceError: If a feature service fails.
        """
        return DrainageAnalysis(self._features, theme, network).run(aoi)

    def build(
        self, aoi: AOI, theme: VectorTheme, options: VectorReportOptions | None = None
    ) -> VectorReport:
        """Measure a polygon theme over ``aoi`` and draw the map and summary pages.

        Raises:
            DataSourceError: If a feature service fails.
        """
        return self.draw(aoi, theme, self.measure(aoi, theme), options)

    def draw(
        self,
        aoi: AOI,
        theme: VectorTheme,
        outcome: VectorOutcome,
        options: VectorReportOptions | None = None,
    ) -> VectorReport:
        """Draw the map and summary pages of a polygon theme measured by :meth:`measure`."""
        options = options or VectorReportOptions()
        result = outcome.result
        page = self._page(aoi, options, theme.data_label, theme.source, result.provenance)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=options.lang)
        log.info("Drawing the %s %s map of %s", options.paper.display_name, theme.key, aoi.label)
        colors = class_colors(result)
        pieces = outcome.pieces
        metric = aoi.metric_crs()
        layer = PolygonLayer(
            geometries=tuple(project_all(pieces.geometries, metric)),  # type: ignore[arg-type]
            colors=tuple(colors[class_id] for class_id in pieces.class_ids),
        )
        names = legend_language(page.lang)
        title = text(theme.title, names)
        subtitle = _subtitle(theme.source)

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            return [
                SidePanel(title_panel(title, result.unit, page.lang, subtitle), grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, page.lang), grow=2.0),
                SidePanel(
                    vector_legend_panel(
                        result, theme, page.lang, label(basemap.label_key, page.lang)
                    ),
                    grow=1.0,
                ),
                SidePanel(
                    vector_statistics_panel(result, theme, page.lang, crs_label(frame.crs)),
                    grow=1.0,
                ),
                page.stamp(text(theme.product, names), frame),
            ]

        map_page = self._render(sheet, page, options, (layer,), panels)
        log.info("Drawing the %s summary of %s", theme.key, aoi.label)
        summary_title = f"{title} - {label('theme_summary', page.lang)}"
        summary, _ = render_vector_summary(
            result,
            theme,
            sheet,
            [
                SidePanel(title_panel(summary_title, result.unit, page.lang, subtitle), grow=1.0),
                SidePanel(vector_areas_panel(result, page.lang), grow=1.0),
                SidePanel(vector_statistics_panel(result, theme, page.lang), grow=1.0),
                SidePanel(vector_notes_panel(result, theme, page.lang), grow=1.0),
                page.stamp(text(theme.product, names), None),
            ],
        )
        return VectorReport(
            aoi=aoi,
            theme=theme,
            result=result,
            pieces=pieces,
            pages=(map_page, summary),
            page_names=PAGE_NAMES[page.lang],
            options=options,
        )

    def build_drainage(
        self, aoi: AOI, theme: DrainageTheme, options: VectorReportOptions | None = None
    ) -> DrainageReport:
        """Measure the drainage network over ``aoi`` and draw the map and summary pages.

        Raises:
            DataSourceError: If a feature service fails.
        """
        options = options or VectorReportOptions()
        outcome = self.measure_drainage(aoi, theme, options.network)
        return self.draw_drainage(aoi, theme, outcome, options)

    def draw_drainage(
        self,
        aoi: AOI,
        theme: DrainageTheme,
        outcome: DrainageOutcome,
        options: VectorReportOptions | None = None,
    ) -> DrainageReport:
        """Draw the pages of a drainage network measured by :meth:`measure_drainage`.

        ``options.network`` says whether the network was asked for (``None``:
        chosen by area), which the notes of the summary mention.
        """
        options = options or VectorReportOptions()
        result = outcome.result
        network = DrainageNetwork(result.network)
        source = theme.source(network)
        page = self._page(aoi, options, theme.data_label, source, result.provenance)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=options.lang)
        log.info("Drawing the %s %s map of %s", options.paper.display_name, theme.key, aoi.label)
        pieces = outcome.pieces
        metric = aoi.metric_crs()
        layers: tuple[MapLayer, ...] = (
            LineLayer(
                lines=tuple(project_all(pieces.lines, metric)),  # type: ignore[arg-type]
                orders=pieces.orders,
            ),
            PointLayer(points=tuple(project_all(pieces.springs, metric))),  # type: ignore[arg-type]
        )
        names = legend_language(page.lang)
        title = text(theme.title, names)
        subtitle = _subtitle(source)
        chosen = options.network is None

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            return [
                SidePanel(title_panel(title, result.unit, page.lang, subtitle), grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, page.lang), grow=2.0),
                SidePanel(
                    drainage_legend_panel(result, page.lang, label(basemap.label_key, page.lang)),
                    grow=1.0,
                ),
                SidePanel(
                    drainage_statistics_panel(result, page.lang, crs_label(frame.crs)), grow=1.0
                ),
                page.stamp(text(theme.product, names), frame),
            ]

        map_page = self._render(sheet, page, options, layers, panels)
        log.info("Drawing the %s summary of %s", theme.key, aoi.label)
        summary_title = f"{title} - {label('theme_summary', page.lang)}"
        summary, _ = render_drainage_summary(
            result,
            sheet,
            [
                SidePanel(title_panel(summary_title, result.unit, page.lang, subtitle), grow=1.0),
                SidePanel(drainage_rivers_panel(result, page.lang), grow=1.0),
                SidePanel(drainage_statistics_panel(result, page.lang), grow=1.0),
                SidePanel(drainage_notes_panel(result, theme, page.lang, chosen=chosen), grow=1.0),
                page.stamp(text(theme.product, names), None),
            ],
        )
        return DrainageReport(
            aoi=aoi,
            theme=theme,
            result=result,
            pieces=pieces,
            pages=(map_page, summary),
            page_names=PAGE_NAMES[page.lang],
            options=options,
        )

    def _page(
        self,
        aoi: AOI,
        options: VectorReportOptions,
        data_label: Text,
        source: DataSource,
        provenance: Sequence[Provenance],
    ) -> PageContext:
        lang = options.lang
        names = legend_language(lang)
        data = tuple(
            (text(data_label, names), item) for item in provenance if item.uri == source.uri
        )
        return PageContext(
            aoi=aoi,
            geographic=aoi.to_crs(SIRGAS2000_GEOGRAPHIC),
            states=self._states.states(),
            sources=(*sources_of(aoi, self._states.provenance(), lang), *data),
            paper=options.paper,
            lang=lang,
            author=options.author,
            organization=options.organization,
            today=options.today or date.today(),
        )

    def _render(
        self,
        sheet: MapSheet,
        page: PageContext,
        options: VectorReportOptions,
        layers: tuple[MapLayer, ...],
        panels: PanelFactory,
    ) -> Figure:
        metric = page.aoi.metric_crs()
        main = MainMap(
            crs=metric,
            outlines=(page.aoi.to_crs(metric).geometry,),
            context_lines=context_lines(page.geographic, page.states, metric),
            basemap=options.basemap,
            tile_cache=options.tile_cache,
            layers=layers,
        )
        return sheet.render(main, panels).figure


type AnyVectorReport = VectorReport | DrainageReport
"""Either kind of vector theme report."""


def csv_rows(report: AnyVectorReport) -> tuple[tuple[str, ...], list[list[object]]]:
    """Header and rows of the CSV: every class by area, or every Strahler order by length.

    Shares refer to the mapped area of the classes, or to the length of the network.
    """
    if isinstance(report, DrainageReport):
        result = report.result
        return ORDER_CSV_HEADER, [
            [item.order, item.length_km, item.stretches, result.order_share(item.order)]
            for item in result.orders
        ]
    mapped = report.result.mapped_area_ha
    return CLASS_CSV_HEADER, [
        [row.class_id, row.label, row.area_ha, row.area_ha / mapped if mapped > 0 else 0.0]
        for row in report.result.classes.rows
    ]


def feature_tables(report: AnyVectorReport) -> list[FeatureTable]:
    """Layers of the GeoPackage: ``classes``, or ``stretches`` and ``springs``."""
    if isinstance(report, DrainageReport):
        pieces = report.pieces
        stretches = FeatureTable(
            name="stretches",
            rows=tuple(
                {
                    "cotrecho": code,
                    "river": name or "",
                    "strahler": order,
                    "length_km": round(length, LENGTH_DECIMALS),
                }
                for code, name, order, length in zip(
                    pieces.codes, pieces.names, pieces.orders, pieces.lengths_km, strict=True
                )
            ),
            geometries=pieces.lines,
        )
        springs = FeatureTable(
            name="springs",
            rows=tuple({"spring": number} for number in range(1, len(pieces.springs) + 1)),
            geometries=pieces.springs,
        )
        return [stretches, springs]
    pieces_ = report.pieces
    names = {row.class_id: row.label for row in report.result.classes.rows}
    group = report.theme.secondary is not None
    rows = []
    for index, class_id in enumerate(pieces_.class_ids):
        row: dict[str, object] = {
            "class_id": class_id,
            "class_name": names[class_id],
            "area_ha": round(pieces_.areas_ha[index], AREA_DECIMALS),
        }
        if group:
            row["grouping"] = pieces_.secondary[index]
        rows.append(row)
    geometries: tuple[BaseGeometry, ...] = pieces_.geometries
    return [FeatureTable(name="classes", rows=tuple(rows), geometries=geometries)]


def _has_pieces(report: AnyVectorReport) -> bool:
    pieces = report.pieces
    if isinstance(pieces, DrainagePieces):
        return bool(pieces.lines or pieces.springs)
    return bool(pieces.geometries)


def output_paths(  # noqa: PLR0913 - one switch per kind of file
    report: AnyVectorReport,
    pdf: Path,
    *,
    png: bool,
    json: bool,
    csv: bool,
    gpkg: bool,
    document: bool = True,
) -> list[Path]:
    """Return the files :func:`export_vector_report` writes, the PDF first.

    PNGs are named after the PDF and the page (``<name>_mapa.png``,
    ``<name>_resumo.png``); the GeoPackage is left out when nothing was cut.
    """
    paths = [pdf.with_suffix(".pdf")] if document else []
    if png:
        paths += [_png_path(pdf, name) for name in report.page_names]
    if json:
        paths.append(pdf.with_suffix(".json"))
    if csv:
        paths.append(pdf.with_suffix(".csv"))
    if gpkg and _has_pieces(report):
        paths.append(pdf.with_suffix(".gpkg"))
    return paths


def _png_path(pdf: Path, page: str) -> Path:
    return pdf.with_name(f"{pdf.with_suffix('').name}_{page}.png")


def export_vector_report(  # noqa: PLR0913 - one switch per kind of file
    report: AnyVectorReport,
    pdf: Path,
    *,
    png: bool = True,
    json: bool = True,
    csv: bool = True,
    gpkg: bool = True,
    document: bool = True,
) -> list[Path]:
    """Write the report: one PDF with both pages and, next to it, PNG, JSON, CSV and GeoPackage.

    Args:
        report: A report from :meth:`VectorThemeService.build` or
            :meth:`VectorThemeService.build_drainage`.
        pdf: Path of the PDF; the other files share its name.
        png: Also write one PNG per page (200 dpi).
        json: Also write the result.
        csv: Also write the area of each class (the length of each order for drainage).
        gpkg: Also write the pieces cut to the unit (skipped when there is none).
        document: Write the PDF; ``False`` writes only the other files.

    Returns:
        The paths written, in the order of :func:`output_paths`.

    Raises:
        ExportError: If a file cannot be written.
    """
    names = legend_language(report.options.lang)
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
        header, rows = csv_rows(report)
        written.append(write_csv(list(header), rows, pdf.with_suffix(".csv")))
    if gpkg:
        if _has_pieces(report):
            written.append(
                write_feature_tables(feature_tables(report), pdf.with_suffix(".gpkg"), GPKG_CRS)
            )
        else:
            log.warning("%s: nothing inside the unit, no GeoPackage written", report.aoi.label)
    return written


@contextmanager
def open_vector_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
) -> Iterator[VectorThemeService]:
    """Build a :class:`VectorThemeService` on IBGE and ANA services and close it afterwards.

    Pages of features never expire in the cache: the layers are fixed editions,
    so the same request has the same answer (``--refresh`` asks again).

    Args:
        settings: Cache and HTTP settings.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of the boundary analysed; the insets use ``minima``.

    Yields:
        The service; HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    pages = DiskCache(settings.cache_dir, ttl=None)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy)
        yield VectorThemeService(aois, context, FeatureClient(http, pages, policy=policy))
