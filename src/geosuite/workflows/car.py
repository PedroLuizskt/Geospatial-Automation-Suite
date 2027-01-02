"""Use case: the CAR reports, one property from its code or the dossier of a municipality.

* :meth:`CarReportService.build_property` reads the perimeter of a CAR code
  (SICAR GeoServer by default, the GeoParquet copy, or the zip of the
  portal), its declared themes (public consultation WFS, or the same zip)
  and the IBGE biome map, characterizes it and draws a map page (themes over
  the basemap) and a summary page (general table of areas, declared themes
  and the Legal Reserve balance);
* :meth:`CarReportService.build_municipality` reads every registration of a
  municipality and draws a map of the perimeters by status and a summary of
  the registry (status, type, size, condition, largest properties).

Each report is written as one PDF (300 dpi), a PNG per page, the result as
JSON, a CSV (the general table of a property, or one row per property of a
dossier) and a GeoPackage of what was drawn, longitude/latitude on SIRGAS 2000.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> with open_car_service(load_settings()) as service:  # doctest: +SKIP
    ...     report = service.build_property("MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2")
    ...     export_property_report(report, Path("outputs/imovel.pdf"))
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Final

from matplotlib.figure import Figure
from pyproj import CRS

from geosuite import __version__
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.adapters.sicar.archive import SicarArchive
from geosuite.adapters.sicar.consulta import ConsultaThemes
from geosuite.adapters.sicar.geoserver import SicarGeoServer, sicar_mounts
from geosuite.adapters.sicar.parquet import ParquetCar
from geosuite.analyses.car_municipal import MunicipalDossier, MunicipalOutcome, MunicipalPieces
from geosuite.analyses.car_property import (
    PropertyCharacterization,
    PropertyOutcome,
    PropertyPieces,
)
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC, crs_label
from geosuite.core.geometry import Polygonal, to_polygonal, transform_geometry
from geosuite.core.overlay import project_all
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarRead, CarSource, CarThemes, ThemeGroup, car_unit
from geosuite.domain.car_municipal import CarMunicipalResult
from geosuite.domain.car_property import CarPropertyResult
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality
from geosuite.exceptions import ConfigurationError
from geosuite.log import get_logger
from geosuite.ports import (
    BoundaryProvider,
    CachePolicy,
    CarPropertySource,
    CarRepository,
    CarThemeSource,
    FeatureService,
)
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.car import (
    StatusLayer,
    dossier_kind_panel,
    dossier_largest_panel,
    dossier_legend_panel,
    dossier_notes_panel,
    dossier_size_panel,
    dossier_statistics_panel,
    dossier_status_panel,
    property_areas_panel,
    property_legend_panel,
    property_notes_panel,
    property_statistics_panel,
    property_themes_panel,
    render_dossier_summary,
    render_property_summary,
    reserve_panel,
    theme_layers,
)
from geosuite.rendering.labels import Language, label
from geosuite.rendering.layout import MainMap, MapFrame, MapLayer, MapSheet, PanelFactory, SidePanel
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.reporting.documents import pdf_metadata, write_csv, write_json, write_pdf, write_png
from geosuite.reporting.exporters import FeatureTable, write_feature_tables
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.sheets import (
    PageContext,
    StateContext,
    context_lines,
    locator_panel,
    title_panel,
)

log = get_logger(__name__)

CONTEXT_QUALITY: Final = MeshQuality.MINIMA
PAGE_NAMES: Final = {Language.PT_BR: ("mapa", "resumo"), Language.EN: ("map", "summary")}
FILE_SUFFIXES: Final = {
    "property": {Language.PT_BR: "car_imovel", Language.EN: "car_property"},
    "municipality": {Language.PT_BR: "car_municipio", Language.EN: "car_municipality"},
}
AREAS_CSV_HEADER: Final = ("row", "name", "area_ha", "share")
PROPERTIES_CSV_HEADER: Final = (
    "cod_imovel",
    "status",
    "kind",
    "condition",
    "area_ha",
    "measured_ha",
    "fiscal_modules",
    "size_class",
    "created_on",
    "updated_on",
    "lon",
    "lat",
)
GPKG_CRS: Final = "EPSG:4674"
AREA_DECIMALS: Final = 4


@dataclass(frozen=True, slots=True)
class CarReportOptions:
    """How a CAR report is printed.

    Attributes:
        paper: Page format.
        basemap: Background of the map.
        lang: Language of every text.
        author: Printed in the stamp.
        organization: Printed in the stamp.
        tile_cache: Folder for basemap tiles.
        today: Date in the stamp (today when ``None``).
    """

    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None


@dataclass(frozen=True, slots=True)
class PropertyReport:
    """A drawn property report: the result, what the map drew and the pages."""

    aoi: AOI
    result: CarPropertyResult
    pieces: PropertyPieces
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: CarReportOptions = field(default_factory=CarReportOptions)


@dataclass(frozen=True, slots=True)
class DossierReport:
    """A drawn municipal dossier: the result, the perimeters and the pages."""

    aoi: AOI
    result: CarMunicipalResult
    pieces: MunicipalPieces
    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    options: CarReportOptions = field(default_factory=CarReportOptions)


type AnyCarReport = PropertyReport | DossierReport
"""Either kind of CAR report."""


@dataclass(frozen=True, slots=True)
class PropertyMeasure:
    """A property read and characterized, not yet drawn.

    Attributes:
        read: The perimeter read from the registry (or the zip).
        themes: The themes the property declares.
        outcome: The characterization and the pieces the map draws.
    """

    read: CarRead
    themes: CarThemes
    outcome: PropertyOutcome

    @property
    def aoi(self) -> AOI:
        """The property as an area of interest: its perimeter, cited as read."""
        result = self.outcome.result
        return AOI(
            unit=result.unit,
            geometry=self.outcome.pieces.perimeter,
            provenance=self.read.provenance,
        )


@dataclass(frozen=True, slots=True)
class MunicipalMeasure:
    """The registrations of a municipality read and summarized, not yet drawn.

    Attributes:
        read: The perimeters read from the registry.
        outcome: The dossier and the pieces the map draws.
    """

    read: CarRead
    outcome: MunicipalOutcome


def _project(geometry: Polygonal, crs: CRS) -> Polygonal:
    return to_polygonal(transform_geometry(geometry, SIRGAS2000_GEOGRAPHIC, crs))


def _subtitle(provenance: Provenance) -> str:
    return f"{provenance.source} | {provenance.dataset}"


class CarReportService:
    """Measure and draw CAR reports from the registry, the IBGE boundaries and biome map."""

    def __init__(  # noqa: PLR0913 - every source of the reports
        self,
        aois: AOIService,
        context: BoundaryProvider,
        perimeters: CarPropertySource,
        themes: CarThemeSource,
        biomes: FeatureService,
        *,
        registry: CarRepository | None = None,
    ) -> None:
        """Combine the sources of the reports.

        Args:
            aois: Resolves municipalities and fetches their boundaries.
            context: State boundaries for the situation maps (a coarse mesh is enough).
            perimeters: Perimeter of one property (registry or zip).
            themes: Declared themes of one property.
            biomes: Feature services that read the IBGE biome map.
            registry: Perimeters of every property of a municipality; ``None``
                when the source is the zip of one property.
        """
        self.aois = aois
        self._perimeters = perimeters
        self._themes = themes
        self._biomes = biomes
        self._registry = registry
        self._states = StateContext(context)

    def build_property(self, code: str, options: CarReportOptions | None = None) -> PropertyReport:
        """Characterize the property ``code`` and draw its map and summary pages.

        Raises:
            AOINotFoundError: If the code is invalid or not in the source.
            DataSourceError: If a source fails.
        """
        return self.draw_property(self.measure_property(code), options)

    def measure_property(self, code: str) -> PropertyMeasure:
        """Read the property ``code`` and characterize it, without drawing.

        Raises:
            AOINotFoundError: If the code is invalid or not in the source.
            DataSourceError: If a source fails.
        """
        unit = car_unit(code)
        read = self._perimeters.property(unit.car_code)
        themes = self._themes.themes(unit.car_code)
        outcome = PropertyCharacterization(self._biomes).run(read, themes)
        return PropertyMeasure(read=read, themes=themes, outcome=outcome)

    def draw_property(
        self, measure: PropertyMeasure, options: CarReportOptions | None = None
    ) -> PropertyReport:
        """Draw the map and summary pages of a property measured by :meth:`measure_property`."""
        options = options or CarReportOptions()
        read, themes = measure.read, measure.themes
        result, pieces = measure.outcome.result, measure.outcome.pieces
        unit = result.unit
        aoi = measure.aoi
        sources = [(label("car_perimeters", options.lang), read.provenance)]
        if themes.provenance.uri != read.provenance.uri:
            sources.append((label("car_themes", options.lang), themes.provenance))
        sources += [
            (label("car_biomes", options.lang), item)
            for item in result.provenance
            if item not in (read.provenance, themes.provenance)
        ]
        page = self._page(aoi, options, sources)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=options.lang)
        metric = CRS.from_user_input(result.crs)
        groups = {group: _project(geometry, metric) for group, geometry in pieces.groups.items()}
        layers: tuple[MapLayer, ...] = theme_layers(groups)
        lang = options.lang
        title = label("car_property_title", lang)
        subtitle = _subtitle(read.provenance)
        present: Sequence[ThemeGroup] = list(groups)
        log.info("Drawing the %s CAR map of %s", options.paper.display_name, unit.car_code)

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            return [
                SidePanel(title_panel(title, result.unit, lang, subtitle), grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, lang), grow=2.0),
                SidePanel(
                    property_legend_panel(result, present, lang, label(basemap.label_key, lang)),
                    grow=1.0,
                ),
                SidePanel(property_statistics_panel(result, lang, crs_label(frame.crs)), grow=1.0),
                page.stamp(label("car_property_product", lang), frame),
            ]

        map_page = self._render(sheet, page, options, metric=metric, layers=layers, panels=panels)
        log.info("Drawing the CAR summary of %s", unit.car_code)
        summary_title = f"{title} - {label('car_property_summary', lang)}"
        summary, _ = render_property_summary(
            result,
            sheet,
            [
                SidePanel(title_panel(summary_title, result.unit, lang, subtitle), grow=1.0),
                SidePanel(property_areas_panel(result, lang), grow=1.0),
                SidePanel(property_themes_panel(result, lang), grow=1.0),
                SidePanel(reserve_panel(result, lang), grow=1.0),
                SidePanel(property_notes_panel(result, lang), grow=1.0),
                page.stamp(label("car_property_product", lang), None),
            ],
        )
        return PropertyReport(
            aoi=aoi,
            result=result,
            pieces=pieces,
            pages=(map_page, summary),
            page_names=PAGE_NAMES[lang],
            options=options,
        )

    def build_municipality(
        self, aoi: AOI, options: CarReportOptions | None = None
    ) -> DossierReport:
        """Summarize the registrations of the municipality of ``aoi`` and draw the dossier.

        Raises:
            ConfigurationError: If the source holds one property only (a zip).
            DataSourceError: If a source fails.
        """
        return self.draw_municipality(aoi, self.measure_municipality(aoi), options)

    def measure_municipality(self, aoi: AOI) -> MunicipalMeasure:
        """Read the registrations of the municipality of ``aoi`` and summarize them.

        Raises:
            ConfigurationError: If the source holds one property only (a zip).
            ValueError: If ``aoi`` is not a municipality.
            DataSourceError: If a source fails.
        """
        if self._registry is None:
            raise ConfigurationError(
                "A municipal dossier needs the SICAR or the GeoParquet copy, not a property zip"
            )
        unit = aoi.unit
        if not isinstance(unit, Municipality):
            raise ValueError(f"A CAR dossier is made for a municipality, not for {unit.label}")
        read = self._registry.municipality(unit, aoi.to_crs(SIRGAS2000_GEOGRAPHIC).geometry)
        return MunicipalMeasure(read=read, outcome=MunicipalDossier().run(aoi, read))

    def draw_municipality(
        self, aoi: AOI, measure: MunicipalMeasure, options: CarReportOptions | None = None
    ) -> DossierReport:
        """Draw the map and summary pages of a dossier measured by :meth:`measure_municipality`."""
        options = options or CarReportOptions()
        lang = options.lang
        read = measure.read
        result, pieces = measure.outcome.result, measure.outcome.pieces
        sources: list[tuple[str, Provenance]] = []
        if aoi.provenance is not None:
            sources.append((label("boundaries", lang), aoi.provenance))
        sources.append((label("car_perimeters", lang), read.provenance))
        page = self._page(aoi, options, sources)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=lang)
        metric = aoi.metric_crs()
        layer = StatusLayer(
            geometries=tuple(project_all(pieces.geometries, metric)),  # type: ignore[arg-type]
            statuses=pieces.statuses,
        )
        title = label("car_dossier_title", lang)
        subtitle = _subtitle(read.provenance)
        log.info("Drawing the %s CAR dossier map of %s", options.paper.display_name, aoi.label)

        def panels(frame: MapFrame) -> list[SidePanel]:
            basemap = options.basemap if frame.attribution is not None else Basemap.NONE
            return [
                SidePanel(title_panel(title, result.unit, lang, subtitle), grow=1.0),
                SidePanel(locator_panel(page.geographic, page.states, lang), grow=2.0),
                SidePanel(
                    dossier_legend_panel(result, lang, label(basemap.label_key, lang)), grow=1.0
                ),
                SidePanel(dossier_statistics_panel(result, lang, crs_label(frame.crs)), grow=1.0),
                page.stamp(label("car_dossier_product", lang), frame),
            ]

        map_page = self._render(sheet, page, options, metric=metric, layers=(layer,), panels=panels)
        log.info("Drawing the CAR dossier summary of %s", aoi.label)
        summary_title = f"{title} - {label('car_dossier_summary', lang)}"
        summary, _ = render_dossier_summary(
            result,
            sheet,
            [
                SidePanel(title_panel(summary_title, result.unit, lang, subtitle), grow=1.0),
                SidePanel(dossier_status_panel(result, lang), grow=1.0),
                SidePanel(dossier_kind_panel(result, lang), grow=1.0),
                SidePanel(dossier_size_panel(result, lang), grow=1.0),
                SidePanel(dossier_largest_panel(result, lang), grow=1.0),
                SidePanel(dossier_notes_panel(result, lang), grow=1.0),
                page.stamp(label("car_dossier_product", lang), None),
            ],
        )
        return DossierReport(
            aoi=aoi,
            result=result,
            pieces=pieces,
            pages=(map_page, summary),
            page_names=PAGE_NAMES[lang],
            options=options,
        )

    def _page(
        self, aoi: AOI, options: CarReportOptions, sources: Sequence[tuple[str, Provenance]]
    ) -> PageContext:
        states = self._states
        context = states.provenance()
        cited = list(sources)
        if context is not None:
            cited.append((label("situation_source", options.lang), context))
        return PageContext(
            aoi=aoi,
            geographic=aoi.to_crs(SIRGAS2000_GEOGRAPHIC),
            states=states.states(),
            sources=tuple(cited),
            paper=options.paper,
            lang=options.lang,
            author=options.author,
            organization=options.organization,
            today=options.today or date.today(),
        )

    @staticmethod
    def _render(  # noqa: PLR0913 - the page, its map and its column
        sheet: MapSheet,
        page: PageContext,
        options: CarReportOptions,
        *,
        metric: CRS,
        layers: tuple[MapLayer, ...],
        panels: PanelFactory,
    ) -> Figure:
        main = MainMap(
            crs=metric,
            outlines=(page.aoi.to_crs(metric).geometry,),
            context_lines=context_lines(page.geographic, page.states, metric),
            basemap=options.basemap,
            tile_cache=options.tile_cache,
            layers=layers,
        )
        return sheet.render(main, panels).figure


def default_pdf_path(report_kind: str, slug: str, lang: Language) -> Path:
    """``outputs/<slug>_car_imovel.pdf`` or ``outputs/<slug>_car_municipio.pdf``.

    English reports end in ``_car_property`` and ``_car_municipality``.
    """
    return Path("outputs") / f"{slug}_{FILE_SUFFIXES[report_kind][lang]}.pdf"


def csv_rows(report: AnyCarReport) -> tuple[tuple[str, ...], list[list[object]]]:
    """CSV header and rows: the general table of a property, or each property of a dossier."""
    if isinstance(report, PropertyReport):
        return AREAS_CSV_HEADER, [
            [row.key.value, row.key.words[0], row.area_ha, row.share] for row in report.result.areas
        ]
    return PROPERTIES_CSV_HEADER, [
        [
            row.code,
            row.status.value if row.status else "",
            row.kind.value if row.kind else "",
            row.condition or "",
            row.area_ha,
            row.measured_ha,
            "" if row.fiscal_modules is None else row.fiscal_modules,
            row.size_class.value if row.size_class else "",
            row.created_on.isoformat() if row.created_on else "",
            row.updated_on.isoformat() if row.updated_on else "",
            row.lon,
            row.lat,
        ]
        for row in report.result.properties
    ]


def feature_tables(report: AnyCarReport) -> list[FeatureTable]:
    """Layers of the GeoPackage: ``perimeter`` and ``themes``, or ``properties``."""
    if isinstance(report, PropertyReport):
        result, pieces = report.result, report.pieces
        perimeter = FeatureTable(
            name="perimeter",
            rows=(
                {
                    "cod_imovel": result.unit.car_code,
                    "status": result.registry.status.value if result.registry.status else "",
                    "area_ha": round(result.area_ha, AREA_DECIMALS),
                },
            ),
            geometries=(pieces.perimeter,),
        )
        themes = FeatureTable(
            name="themes",
            rows=tuple(
                {"tema": name, "group": group.value, "area_ha": round(area, AREA_DECIMALS)}
                for name, group, _, area in pieces.themes
            ),
            geometries=tuple(geometry for _, _, geometry, _ in pieces.themes),
        )
        return [perimeter, themes]
    by_code = {row.code: row for row in report.result.properties}
    pieces_ = report.pieces
    rows = []
    for code in pieces_.codes:
        row = by_code[code]
        rows.append(
            {
                "cod_imovel": code,
                "status": row.status.value if row.status else "",
                "kind": row.kind.value if row.kind else "",
                "condition": row.condition or "",
                "area_ha": round(row.area_ha, AREA_DECIMALS),
                "measured_ha": round(row.measured_ha, AREA_DECIMALS),
                "size_class": row.size_class.value if row.size_class else "",
            }
        )
    return [FeatureTable(name="properties", rows=tuple(rows), geometries=pieces_.geometries)]


def _png_path(pdf: Path, page: str) -> Path:
    return pdf.with_name(f"{pdf.with_suffix('').name}_{page}.png")


def output_paths(  # noqa: PLR0913 - one switch per kind of file
    report: AnyCarReport,
    pdf: Path,
    *,
    png: bool,
    json: bool,
    csv: bool,
    gpkg: bool,
    document: bool = True,
) -> list[Path]:
    """Return the files :func:`export_car_report` writes, the PDF first.

    The GeoPackage is left out of a dossier without properties.
    """
    paths = [pdf.with_suffix(".pdf")] if document else []
    if png:
        paths += [_png_path(pdf, name) for name in report.page_names]
    if json:
        paths.append(pdf.with_suffix(".json"))
    if csv:
        paths.append(pdf.with_suffix(".csv"))
    if gpkg and _has_features(report):
        paths.append(pdf.with_suffix(".gpkg"))
    return paths


def _has_features(report: AnyCarReport) -> bool:
    return isinstance(report, PropertyReport) or bool(report.pieces.geometries)


def export_car_report(  # noqa: PLR0913 - one switch per kind of file
    report: AnyCarReport,
    pdf: Path,
    *,
    png: bool = True,
    json: bool = True,
    csv: bool = True,
    gpkg: bool = True,
    document: bool = True,
) -> list[Path]:
    """Write a CAR report: one PDF with both pages and, beside it, PNG, JSON, CSV and GeoPackage.

    ``document=False`` writes only the files beside the PDF (the integrated
    dossier prints the pages in its own PDF).

    Returns:
        The paths written, in the order of :func:`output_paths`.

    Raises:
        ExportError: If a file cannot be written.
    """
    lang = report.options.lang
    product = label(
        "car_property_product" if isinstance(report, PropertyReport) else "car_dossier_product",
        lang,
    )
    metadata = pdf_metadata(
        f"{product} - {report.aoi.label}",
        author=report.options.author,
        subject=report.aoi.unit.code,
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
        if _has_features(report):
            written.append(
                write_feature_tables(feature_tables(report), pdf.with_suffix(".gpkg"), GPKG_CRS)
            )
        else:
            log.warning("%s: no property to write, no GeoPackage written", report.aoi.label)
    return written


@contextmanager
def open_car_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
    source: CarSource = CarSource.WFS,
    archive: Path | None = None,
) -> Iterator[CarReportService]:
    """Build a :class:`CarReportService` and close its connections afterwards.

    CAR reads are cached with the regular lifetime (the registry changes);
    the pages of the IBGE biome map never expire.

    Args:
        settings: Cache and HTTP settings.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of a municipality's boundary; the insets use ``minima``.
        source: Perimeters from the SICAR (``wfs``) or the GeoParquet copy (``parquet``).
        archive: Zip of one property from the portal: its perimeter and themes
            are read from it, and ``source`` is ignored.

    Yields:
        The service; HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    pages = DiskCache(settings.cache_dir, ttl=None)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry, mounts=sicar_mounts()) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy)
        yield car_service_on(
            CarWiring(http, cache, pages, aois, context, policy), source=source, archive=archive
        )


@dataclass(frozen=True, slots=True)
class CarWiring:
    """What a CAR service is built on: shared by :func:`open_car_service` and the dossier.

    Attributes:
        http: Client with the SICAR transport mounted (:func:`sicar_mounts`).
        cache: Cache of registry reads (regular lifetime: the registry changes).
        pages: Cache of the IBGE biome map pages (never expire).
        aois: Resolves municipalities and fetches their boundaries.
        context: State boundaries for the situation maps.
        policy: Cache behaviour for this run.
    """

    http: HttpClient
    cache: DiskCache
    pages: DiskCache
    aois: AOIService
    context: BoundaryProvider
    policy: CachePolicy = CachePolicy.DEFAULT


def car_service_on(
    wiring: CarWiring, *, source: CarSource = CarSource.WFS, archive: Path | None = None
) -> CarReportService:
    """A :class:`CarReportService` on the SICAR (or its GeoParquet copy, or a property zip).

    Args:
        wiring: Client, caches and IBGE services the service shares.
        source: Perimeters from the SICAR (``wfs``) or the GeoParquet copy (``parquet``).
        archive: Zip of one property: its perimeter and themes are read from it,
            and ``source`` is ignored.
    """
    http, cache, policy = wiring.http, wiring.cache, wiring.policy
    biomes = FeatureClient(http, wiring.pages, policy=policy)
    if archive is not None:
        zipped = SicarArchive(archive)
        return CarReportService(wiring.aois, wiring.context, zipped, zipped, biomes)
    registry: CarRepository = (
        ParquetCar(cache, policy=policy)
        if source is CarSource.PARQUET
        else SicarGeoServer(http, cache, policy=policy)
    )
    themes = ConsultaThemes(http, cache, policy=policy)
    return CarReportService(
        wiring.aois, wiring.context, registry, themes, biomes, registry=registry
    )
