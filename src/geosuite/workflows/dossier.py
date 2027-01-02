"""Use case: the integrated dossier of a unit, every theme in one PDF, from a job.

``geosuite dossier job.toml`` runs :func:`run_job`. For each unit of the job
(:mod:`geosuite.workflows.jobs`):

1. the unit is resolved and its boundary fetched, once (a CAR property's
   perimeter comes from the registry or from its zip);
2. every theme is **measured** at the same time, up to ``[run] workers``
   (:mod:`geosuite.workflows.concurrency`): Earth Engine areas, statistics and
   map pixels, the IBGE and ANA features and the CAR registry, all kept in the
   cache;
3. the pages are **drawn** one theme at a time on one thread (matplotlib is
   not thread-safe) from what was measured, written straight into the PDF
   (:class:`~geosuite.reporting.dossier.DossierPdf`) and released, with the
   data files of each theme in a folder beside it;
4. the contents page is drawn last, when every page number is known, and put
   first; the PDF gets one bookmark per theme and per page;
5. a JSON manifest beside the PDF lists every section with its pages, files,
   timings and, for a theme left out, the reason.

A theme whose source fails is left out with its reason in the contents and in
the manifest, and the dossier is written with the others; ``[run] strict``
stops at the first failure instead.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> job = load_job(Path("examples/jobs/municipio_juiz_de_fora.toml"))  # doctest: +SKIP
    >>> with open_dossier_service(load_settings()) as service:  # doctest: +SKIP
    ...     outcome = run_job(service, plan_job(job), DossierOptions.of(job, load_settings()))
"""

from __future__ import annotations

import gc
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from matplotlib.figure import Figure
from pydantic import AwareDatetime, BaseModel, ConfigDict

from geosuite import __version__
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.earthengine.client import EarthEngineClient
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.adapters.features import FeatureClient
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.adapters.sicar.geoserver import sicar_mounts
from geosuite.adapters.sicar.parquet import PUBLISHER as PARQUET_PUBLISHER
from geosuite.adapters.sicar.records import SICAR_PUBLISHER
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.forest_code import ReserveStatus
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource
from geosuite.domain.car_municipal import CarMunicipalResult
from geosuite.domain.car_property import CarPropertyResult
from geosuite.domain.catalog import THEMES, VECTOR_THEMES, land_cover_dataset
from geosuite.domain.datasets import ClassificationDataset
from geosuite.domain.land_cover import LandCoverResult
from geosuite.domain.mapbiomas import NATIVE_VEGETATION_GROUPS
from geosuite.domain.territory import TerritorialUnit
from geosuite.domain.themes.base import Theme, text
from geosuite.domain.themes.results import ThemeResult
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import DrainageNetwork, DrainageTheme
from geosuite.domain.vector_themes.results import DrainageResult, VectorThemeResult
from geosuite.exceptions import ExportError, GeoSuiteError
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider, BoundaryUnit, CachePolicy
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.dossier import ContentsRow, render_contents
from geosuite.rendering.labels import Language, format_number, label
from geosuite.rendering.land_cover import legend_language
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import TablePanel
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.rendering.themes import share_base
from geosuite.reporting.documents import pdf_metadata, write_json
from geosuite.reporting.dossier import Bookmark, DossierPdf
from geosuite.workflows.aoi import AOIService
from geosuite.workflows.car import FILE_SUFFIXES as CAR_SUFFIXES
from geosuite.workflows.car import (
    AnyCarReport,
    CarReportOptions,
    CarReportService,
    CarWiring,
    PropertyMeasure,
    car_service_on,
    export_car_report,
)
from geosuite.workflows.concurrency import Failure, run_all
from geosuite.workflows.jobs import (
    CAR,
    DOSSIER_THEMES,
    LAND_COVER,
    LOCATION,
    CarOptions,
    HydrographyOptions,
    Job,
    LandCoverOptions,
    LocationOptions,
    PlannedTheme,
    UnitPlan,
    UnitSpec,
)
from geosuite.workflows.land_cover import FILE_SUFFIX as LAND_COVER_SUFFIX
from geosuite.workflows.land_cover import (
    LandCoverReportOptions,
    LandCoverService,
    export_land_cover,
)
from geosuite.workflows.location_map import FILE_SUFFIX as LOCATION_SUFFIX
from geosuite.workflows.location_map import (
    LocationMapOptions,
    LocationMapService,
    LocationSummary,
    export_location_map,
)
from geosuite.workflows.sheets import (
    StateContext,
    locator_panel,
    sources_of,
    stamp_panel,
    title_panel,
)
from geosuite.workflows.themes import ThemeReportOptions, ThemeService, export_theme
from geosuite.workflows.vectors import (
    AnyVectorReport,
    VectorReportOptions,
    VectorThemeService,
    export_vector_report,
)

log = get_logger(__name__)

PDF_SUFFIX: Final = {Language.PT_BR: "dossie", Language.EN: "dossier"}
"""End of the file name of a dossier: ``<unit>_dossie.pdf`` (``_dossier`` in English)."""
CONTEXT_QUALITY: Final = MeshQuality.MINIMA
MAX_REASON_CHARS: Final = 160
FRONT_PAGES: Final = 1
"""The contents page comes before the body."""
LOCATION_PAGE: Final = {Language.PT_BR: "mapa", Language.EN: "map"}


@dataclass(frozen=True, slots=True)
class DossierOptions:
    """Where a dossier goes, how it is printed and how it runs.

    Attributes:
        folder: Folder of the PDF, its manifest and its data folder.
        paper: Page format of every page.
        basemap: Background of the maps.
        lang: Language of every text.
        author: Printed in the stamps.
        organization: Printed in the stamps.
        tile_cache: Folder for basemap tiles.
        today: Date in the stamps and of the default periods (today when ``None``).
        workers: Themes measured at the same time.
        strict: Stop at the first theme that fails.
        data: Write the JSON, CSV and GeoPackage of each theme.
        png: Write one PNG per page.
        title: Printed on the contents page (the job's title).
    """

    folder: Path = Path("outputs")
    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None
    workers: int = 4
    strict: bool = False
    data: bool = True
    png: bool = False
    title: str | None = None

    @classmethod
    def of(cls, job: Job, settings: Settings) -> DossierOptions:
        """The options of ``job``, with the stamp fields of ``settings`` when the job has none."""
        output, run = job.output, job.run
        return cls(
            folder=output.folder,
            paper=output.paper,
            basemap=output.basemap,
            lang=output.lang,
            author=output.author or settings.author,
            organization=output.organization or settings.organization,
            tile_cache=settings.cache_dir / "tiles",
            today=run.date,
            workers=run.workers,
            strict=run.strict,
            data=output.data,
            png=output.png,
            title=job.title,
        )

    @property
    def day(self) -> date:
        """The date of the stamps and of the default periods."""
        return self.today or date.today()


def dossier_pdf_path(folder: Path, slug: str, lang: Language) -> Path:
    """``<folder>/<slug>_dossie.pdf`` (``_dossier.pdf`` in English).

    Example:
        >>> dossier_pdf_path(Path("outputs"), "mg-3136702-juiz-de-fora", Language.EN).name
        'mg-3136702-juiz-de-fora_dossier.pdf'
    """
    return folder / f"{slug}_{PDF_SUFFIX[lang]}.pdf"


class SectionStatus(StrEnum):
    """How a section of a dossier ended."""

    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class SectionRecord(BaseModel):
    """One section of a dossier, as listed in the manifest.

    Attributes:
        key: Theme key (``slope``, ``car``...).
        title: Name of the section in the dossier's language.
        status: Drawn, failed or skipped (does not suit the unit).
        pages: First and last page in the PDF (counted from 1), when drawn.
        page_names: Name of each page (``mapa``, ``1985``...).
        source: Publisher and edition of the data.
        fact: The fact printed in the contents, when drawn.
        reason: Why the section is missing.
        files: Data files written, relative to the manifest.
        measure_seconds: Time spent measuring (in parallel with other themes).
        draw_seconds: Time spent drawing and writing.
    """

    model_config = ConfigDict(frozen=True)

    key: str
    title: str
    status: SectionStatus
    pages: tuple[int, int] | None = None
    page_names: tuple[str, ...] = ()
    source: str = ""
    fact: str | None = None
    reason: str | None = None
    files: tuple[str, ...] = ()
    measure_seconds: float = 0.0
    draw_seconds: float = 0.0


class DossierManifest(BaseModel):
    """What a dossier holds: written as JSON beside the PDF.

    Attributes:
        unit: The territorial unit.
        title: Title of the job, if any.
        pdf: File name of the PDF.
        pages: Pages of the PDF, the contents included.
        paper: Page format.
        lang: Language of the texts.
        sections: Every theme asked for, in the order of the dossier.
        created_at: When the dossier was finished.
        generator: ``geosuite`` and its version.
    """

    model_config = ConfigDict(frozen=True)

    unit: TerritorialUnit
    title: str | None
    pdf: str
    pages: int
    paper: str
    lang: Language
    sections: tuple[SectionRecord, ...]
    created_at: AwareDatetime
    generator: str = f"geosuite {__version__}"

    def count(self, status: SectionStatus) -> int:
        """Sections that ended with ``status``."""
        return sum(1 for section in self.sections if section.status is status)


@dataclass(frozen=True, slots=True)
class DossierOutcome:
    """A dossier written: where its files are and what it holds."""

    pdf: Path
    manifest_path: Path
    manifest: DossierManifest
    files: tuple[Path, ...] = ()

    @property
    def failed(self) -> int:
        """Themes asked for whose source failed."""
        return self.manifest.count(SectionStatus.FAILED)


@dataclass(frozen=True, slots=True)
class Drawn:
    """A section drawn: its pages, what the contents print and how to write its data.

    Attributes:
        pages: The pages, in order (released once written).
        page_names: Name of each page (``mapa``, ``resumo``, a year...).
        fact: One fact for the contents.
        export: Writes the data files beside a stem path and returns them.
    """

    pages: tuple[Figure, ...]
    page_names: tuple[str, ...]
    fact: str
    export: Callable[[Path], list[Path]]


class Section(Protocol):
    """A theme of the dossier: measured in a worker thread, then drawn on the main thread."""

    @property
    def key(self) -> str:
        """Theme key."""
        ...

    @property
    def stem(self) -> str:
        """Base name of its data files (``declividade``)."""
        ...

    def measure(self) -> Callable[[], Drawn]:
        """Fetch and measure everything the pages need; return how to draw them.

        Runs in a worker thread: it must not draw anything.
        """
        ...


def _percent(share: float, lang: Language) -> str:
    return f"{format_number(share * 100, lang, 1)}%"


def _decimals(value: float) -> int:
    """Decimals for a mean in the contents: 0,62 (index), 29,4 (°C), 1.540 (mm)."""
    size = abs(value)
    return 2 if size < 10 else (1 if size < 1_000 else 0)  # noqa: PLR2004 - magnitudes


def _short(reason: str) -> str:
    """A failure on one line, cut for the contents."""
    line = " ".join(reason.split())
    return line if len(line) <= MAX_REASON_CHARS else line[: MAX_REASON_CHARS - 1] + "…"


def section_title(key: str, lang: Language, unit: TerritorialUnit | None = None) -> str:
    """Name of a section in ``lang`` (the CAR section is named after the kind of unit).

    Example:
        >>> section_title("soil-carbon", Language.EN)
        'Soil organic carbon'
    """
    if key == CAR:
        kind = "property" if unit is not None and unit.kind == "rural_property" else "municipality"
        return label(f"dossier_section_car_{kind}", lang)
    return label(f"dossier_section_{key.replace('-', '_')}", lang)


def section_source(key: str, *, car_source: str = "wfs") -> str:
    """Publisher and edition of a section's data, as the subtitles of its pages print them.

    Example:
        >>> section_source("precipitation")
        'UCSB Climate Hazards Center v3.0'
    """
    if key == LOCATION:
        return "IBGE"
    if key == LAND_COVER:
        dataset = land_cover_dataset()
        return f"{dataset.publisher} {dataset.edition}"
    if key in THEMES:
        source = THEMES[key].source
        return f"{source.publisher} {source.edition}"
    if key == CAR:
        return PARQUET_PUBLISHER if car_source == "parquet" else SICAR_PUBLISHER
    vector = VECTOR_THEMES[key]
    data = (
        vector.source(DrainageNetwork.FINE) if isinstance(vector, DrainageTheme) else vector.source
    )
    return f"{data.publisher}, {data.dataset}"


def theme_fact(result: ThemeResult, theme: Theme, lang: Language) -> str:
    """One fact of a raster theme: its total, the mean of its variable or its main class."""
    if result.totals:
        total = result.totals[0]
        pt = lang is Language.PT_BR
        return label("dossier_fact_total", lang).format(
            name=total.name_pt if pt else total.name_en,
            value=format_number(total.value, lang, 0),
            unit=total.unit_pt if pt else total.unit_en,
        )
    if result.statistics:
        main = result.statistics[0]
        value = format_number(main.mean, lang, _decimals(main.mean))
        return label("dossier_fact_mean", lang).format(value=value, unit=main.unit).strip()
    dominant = result.dominant()
    if dominant is None:
        return label("dossier_fact_none", lang)
    name = theme.legend.name(dominant.class_id, legend_language(lang))
    share = _percent(dominant.area_ha / share_base(result, theme), lang)
    return label("dossier_fact_dominant", lang).format(name=name, share=share)


def location_fact(summary: LocationSummary, lang: Language) -> str:
    """Area and perimeter of the unit."""
    return label("dossier_fact_location", lang).format(
        area=format_number(summary.area_km2, lang, 1),
        perimeter=format_number(summary.perimeter_km, lang, 1),
    )


def land_cover_fact(result: LandCoverResult, dataset: ClassificationDataset, lang: Language) -> str:
    """Share of native vegetation (forest and herbaceous groups) in the last year."""
    last = result.years[-1]
    share = result.group_share(last, dataset.legend, NATIVE_VEGETATION_GROUPS)
    return label("dossier_fact_native", lang).format(share=_percent(share, lang), year=last)


def vector_fact(result: VectorThemeResult, lang: Language) -> str:
    """The class with the largest area and its share of the mapped area."""
    dominant = result.dominant()
    if dominant is None:
        return label("dossier_fact_none", lang)
    share = _percent(dominant.area_ha / result.mapped_area_ha, lang)
    return label("dossier_fact_dominant", lang).format(name=dominant.label, share=share)


def drainage_fact(result: DrainageResult, lang: Language) -> str:
    """Length and density of the network and its springs."""
    return label("dossier_fact_drainage", lang).format(
        length=format_number(result.length_km, lang, 1),
        density=format_number(result.density_km_per_km2, lang, 2),
        springs=format_number(result.springs, lang, 0),
    )


def car_municipality_fact(result: CarMunicipalResult, lang: Language) -> str:
    """Registrations and the share of the municipality the active ones cover."""
    return label("dossier_fact_car_municipality", lang).format(
        count=format_number(result.count, lang, 0),
        share=_percent(result.active_covered_share, lang),
    )


def car_property_fact(result: CarPropertyResult, lang: Language) -> str:
    """The Legal Reserve balance of the property."""
    reserve = result.legal_reserve
    if reserve.status is ReserveStatus.COMPLIANT:
        return label("dossier_fact_car_compliant", lang)
    return label("dossier_fact_car_property", lang).format(
        status=label(f"reserve_{reserve.status.value}", lang),
        balance=format_number(abs(reserve.balance_ha), lang, 2),
    )


class SharedBoundaries:
    """A :class:`~geosuite.ports.BoundaryProvider` that fetches each boundary once.

    Every service of a dossier draws the same situation maps; sharing one
    provider parses the 27 state meshes once instead of once per service.
    """

    def __init__(self, provider: BoundaryProvider) -> None:
        """Remember what ``provider`` returns, for the life of this object."""
        self._provider = provider
        self._known: dict[BoundaryUnit, AOI] = {}
        self._lock = threading.Lock()

    def boundary(self, unit: BoundaryUnit) -> AOI:
        """The boundary of ``unit``, fetched on the first request only."""
        with self._lock:
            if unit not in self._known:
                self._known[unit] = self._provider.boundary(unit)
            return self._known[unit]


@dataclass(frozen=True, slots=True)
class _Context:
    """What every section of one dossier shares."""

    aoi: AOI
    options: DossierOptions

    @property
    def lang(self) -> Language:
        """Language of the dossier."""
        return self.options.lang


@dataclass(frozen=True, slots=True)
class LocationSection:
    """The location map."""

    service: LocationMapService
    context: _Context
    settings: LocationOptions
    key: str = LOCATION

    @property
    def stem(self) -> str:
        """``localizacao`` (``location``)."""
        return LOCATION_SUFFIX[self.context.lang]

    def measure(self) -> Callable[[], Drawn]:
        """Nothing to measure ahead: the map reads only the boundary and the states."""
        return self._draw

    def _draw(self) -> Drawn:
        options = self.context.options
        result = self.service.build(
            self.context.aoi,
            LocationMapOptions(
                paper=options.paper,
                basemap=options.basemap,
                lang=options.lang,
                author=options.author,
                organization=options.organization,
                tile_cache=options.tile_cache,
                today=options.day,
            ),
        )
        lang = options.lang
        fact = location_fact(result.summary, lang)

        def export(stem: Path) -> list[Path]:
            kmz = options.data and self.settings.kmz
            return export_location_map(
                result, stem, png=options.png, json=options.data, kmz=kmz, document=False
            )

        return Drawn((result.sheet.figure,), (LOCATION_PAGE[lang],), fact, export)


@dataclass(frozen=True, slots=True)
class LandCoverSection:
    """Land use and land cover, one map per year and a summary."""

    service: LandCoverService
    context: _Context
    settings: LandCoverOptions
    years: tuple[int, ...]
    key: str = LAND_COVER

    @property
    def stem(self) -> str:
        """``uso_solo`` (``land_cover``)."""
        return LAND_COVER_SUFFIX[self.context.lang]

    def _options(self) -> LandCoverReportOptions:
        options = self.context.options
        return LandCoverReportOptions(
            years=self.years,
            transitions=self.settings.transitions,
            maps=self.settings.maps,
            paper=options.paper,
            basemap=options.basemap,
            lang=options.lang,
            author=options.author,
            organization=options.organization,
            tile_cache=options.tile_cache,
            today=options.day,
        )

    def measure(self) -> Callable[[], Drawn]:
        """Measure every year (and the changes) and fetch the pixels of every map."""
        aoi, options = self.context.aoi, self._options()
        result = self.service.analyse(aoi, self.years, transitions=self.settings.transitions)
        self.service.prefetch(aoi, result, options)

        def draw() -> Drawn:
            report = self.service.draw(aoi, result, options)
            fact = land_cover_fact(result, self.service.dataset, options.lang)
            switches = self.context.options

            def export(stem: Path) -> list[Path]:
                return export_land_cover(
                    report,
                    stem,
                    png=switches.png,
                    json=switches.data,
                    csv=switches.data,
                    document=False,
                )

            return Drawn(report.pages, report.page_names, fact, export)

        return draw


@dataclass(frozen=True, slots=True)
class RasterSection:
    """A raster theme measured on Earth Engine: a map and a summary."""

    service: ThemeService
    context: _Context
    theme: Theme
    planned: PlannedTheme

    @property
    def key(self) -> str:
        """The theme key."""
        return self.theme.key

    @property
    def stem(self) -> str:
        """``declividade``, ``precipitacao``... (``slope``, ``precipitation``... in English)."""
        return text(self.theme.file_suffix, "pt" if self.context.lang is Language.PT_BR else "en")

    def measure(self) -> Callable[[], Drawn]:
        """Measure the theme and fetch the pixels of its map."""
        aoi, options = self.context.aoi, self.context.options
        period = self.planned.period or self.theme.default_period(options.day)
        settings = ThemeReportOptions(
            period=period,
            paper=options.paper,
            basemap=options.basemap,
            lang=options.lang,
            author=options.author,
            organization=options.organization,
            tile_cache=options.tile_cache,
            today=options.day,
        )
        result = self.service.analyse(aoi, self.theme, period)
        self.service.prefetch(aoi, self.theme, result, settings)

        def draw() -> Drawn:
            report = self.service.draw(aoi, self.theme, result, settings)

            def export(stem: Path) -> list[Path]:
                return export_theme(
                    report,
                    stem,
                    png=options.png,
                    json=options.data,
                    csv=options.data,
                    document=False,
                )

            fact = theme_fact(result, self.theme, options.lang)
            return Drawn(report.pages, report.page_names, fact, export)

        return draw


@dataclass(frozen=True, slots=True)
class VectorSection:
    """A polygon theme of the IBGE, or the ANA drainage network: a map and a summary."""

    service: VectorThemeService
    context: _Context
    theme: VectorTheme | DrainageTheme
    network: DrainageNetwork | None = None

    @property
    def key(self) -> str:
        """The theme key."""
        return self.theme.key

    @property
    def stem(self) -> str:
        """``solos``, ``hidrografia``... (``soils``, ``hydrography``... in English)."""
        return text(self.theme.file_suffix, "pt" if self.context.lang is Language.PT_BR else "en")

    def _options(self) -> VectorReportOptions:
        options = self.context.options
        return VectorReportOptions(
            paper=options.paper,
            basemap=options.basemap,
            lang=options.lang,
            author=options.author,
            organization=options.organization,
            tile_cache=options.tile_cache,
            today=options.day,
            network=self.network,
        )

    def measure(self) -> Callable[[], Drawn]:
        """Read the features around the unit and measure them."""
        aoi, options, lang = self.context.aoi, self._options(), self.context.lang
        switches = self.context.options
        if isinstance(self.theme, DrainageTheme):
            drainage = self.theme
            network = self.service.measure_drainage(aoi, drainage, self.network)

            def draw_network() -> Drawn:
                report = self.service.draw_drainage(aoi, drainage, network, options)
                fact = drainage_fact(report.result, lang)
                return Drawn(
                    report.pages, report.page_names, fact, _vector_export(report, switches)
                )

            return draw_network
        polygons = self.theme
        outcome = self.service.measure(aoi, polygons)

        def draw_classes() -> Drawn:
            report = self.service.draw(aoi, polygons, outcome, options)
            fact = vector_fact(report.result, lang)
            return Drawn(report.pages, report.page_names, fact, _vector_export(report, switches))

        return draw_classes


def _vector_export(
    report: AnyVectorReport, switches: DossierOptions
) -> Callable[[Path], list[Path]]:
    """The data files of a vector report: JSON, CSV and GeoPackage, and PNGs when asked."""

    def export(stem: Path) -> list[Path]:
        return export_vector_report(
            report,
            stem,
            png=switches.png,
            json=switches.data,
            csv=switches.data,
            gpkg=switches.data,
            document=False,
        )

    return export


@dataclass(frozen=True, slots=True)
class CarSection:
    """The CAR: the dossier of a municipality, or the characterization of a property."""

    service: CarReportService
    context: _Context
    settings: CarOptions
    measured: PropertyMeasure | None = None
    key: str = CAR

    @property
    def stem(self) -> str:
        """``car_municipio`` or ``car_imovel`` (``car_municipality``, ``car_property``)."""
        kind = "property" if self.measured is not None else "municipality"
        return CAR_SUFFIXES[kind][self.context.lang]

    def _options(self) -> CarReportOptions:
        options = self.context.options
        return CarReportOptions(
            paper=options.paper,
            basemap=options.basemap,
            lang=options.lang,
            author=options.author,
            organization=options.organization,
            tile_cache=options.tile_cache,
            today=options.day,
        )

    def measure(self) -> Callable[[], Drawn]:
        """Read the registrations of the municipality (a property was read to frame it)."""
        options, lang = self._options(), self.context.lang
        switches = self.context.options

        def export(report: AnyCarReport) -> Callable[[Path], list[Path]]:
            def write(stem: Path) -> list[Path]:
                return export_car_report(
                    report,
                    stem,
                    png=switches.png,
                    json=switches.data,
                    csv=switches.data,
                    gpkg=switches.data,
                    document=False,
                )

            return write

        if self.measured is not None:
            measured = self.measured

            def draw_property() -> Drawn:
                report = self.service.draw_property(measured, options)
                fact = car_property_fact(report.result, lang)
                return Drawn(report.pages, report.page_names, fact, export(report))

            return draw_property
        aoi = self.context.aoi
        municipal = self.service.measure_municipality(aoi)

        def draw_municipality() -> Drawn:
            report = self.service.draw_municipality(aoi, municipal, options)
            fact = car_municipality_fact(report.result, lang)
            return Drawn(report.pages, report.page_names, fact, export(report))

        return draw_municipality


type CarFactory = Callable[[CarSource, Path | None], CarReportService]
"""Builds the CAR service of a source (``wfs``, ``parquet``) or of a property zip."""


class DossierService:
    """Measure, draw and write the integrated dossier of each unit of a job."""

    def __init__(  # noqa: PLR0913, PLR0917 - one service per family of themes
        self,
        aois: AOIService,
        context: BoundaryProvider,
        location: LocationMapService,
        land_cover: LandCoverService,
        themes: ThemeService,
        vectors: VectorThemeService,
        car: CarFactory,
    ) -> None:
        """Combine the report services of every theme.

        Args:
            aois: Resolves units and fetches their boundaries.
            context: State boundaries for the situation maps (shared by the services).
            location: Draws the location map.
            land_cover: Measures and draws land cover.
            themes: Measures and draws the raster themes.
            vectors: Measures and draws the vector themes.
            car: Builds the CAR service of a source or a zip.
        """
        self.aois = aois
        self._location = location
        self._land_cover = land_cover
        self._themes = themes
        self._vectors = vectors
        self._car = car
        self._states = StateContext(context)

    def resolve(self, unit: UnitSpec, plan: UnitPlan) -> tuple[AOI, PropertyMeasure | None]:
        """The boundary of ``unit`` (and, for a CAR property, its measured characterization).

        Raises:
            AOIError: If the unit is not found or is ambiguous.
            DataSourceError: If the boundary cannot be fetched.
        """
        if unit.municipality is not None:
            return self.aois.boundary(self.aois.municipality(unit.municipality, unit.uf)), None
        if unit.state is not None:
            return self.aois.boundary(self.aois.state(unit.state)), None
        if unit.region is not None:
            return self.aois.boundary(self.aois.region(unit.region)), None
        if unit.car is not None:
            measured = self._car_service(unit, plan).measure_property(unit.car)
            return measured.aoi, measured
        return self.aois.legal_amazon(), None

    def _car_service(self, unit: UnitSpec, plan: UnitPlan) -> CarReportService:
        source = next(
            (
                theme.options.source
                for theme in plan.themes
                if isinstance(theme.options, CarOptions)
            ),
            "wfs",
        )
        return self._car(CarSource(source), unit.archive)

    def sections(
        self,
        plan: UnitPlan,
        aoi: AOI,
        options: DossierOptions,
        measured: PropertyMeasure | None = None,
    ) -> list[Section]:
        """One section per theme of ``plan``, in dossier order."""
        context = _Context(aoi, options)
        built: list[Section] = []
        for planned in plan.themes:
            settings = planned.options
            if isinstance(settings, LocationOptions):
                built.append(LocationSection(self._location, context, settings))
            elif isinstance(settings, LandCoverOptions):
                years = planned.years or self._land_cover.dataset.default_years()
                built.append(LandCoverSection(self._land_cover, context, settings, years))
            elif isinstance(settings, CarOptions):
                service = self._car_service(plan.unit, plan)
                built.append(CarSection(service, context, settings, measured))
            elif planned.key in THEMES:
                built.append(RasterSection(self._themes, context, THEMES[planned.key], planned))
            else:
                network = settings.network if isinstance(settings, HydrographyOptions) else None
                theme = VECTOR_THEMES[planned.key]
                built.append(VectorSection(self._vectors, context, theme, network))
        return built

    def build(self, plan: UnitPlan, options: DossierOptions) -> DossierOutcome:
        """Write the dossier of one unit: measure in parallel, draw one by one, finish the PDF.

        Raises:
            AOIError: If the unit is not found.
            DataSourceError: If its boundary cannot be fetched, or (with
                ``strict``) a theme fails.
            ExportError: If a file cannot be written.
        """
        aoi, measured = self.resolve(plan.unit, plan)
        log.info("Dossier of %s: %d theme(s) to measure", aoi.label, len(plan.themes))
        sections = self.sections(plan, aoi, options, measured)
        outcomes = run_all(
            [(section.key, section.measure) for section in sections],
            workers=options.workers,
            strict=options.strict,
        )
        pdf_path = dossier_pdf_path(options.folder, aoi.unit.slug, options.lang)
        data_folder = pdf_path.with_suffix("")
        lang = options.lang
        metadata = pdf_metadata(
            f"{label('dossier_product', lang)} - {aoi.label}",
            author=options.author,
            subject=aoi.label,
            creator=f"geosuite {__version__}",
        )
        records: dict[str, SectionRecord] = {}
        bookmarks: list[Bookmark] = []
        files: list[Path] = []
        with DossierPdf(pdf_path, metadata=metadata) as pdf:
            for section, outcome in zip(sections, outcomes, strict=True):
                title = section_title(section.key, lang, aoi.unit)
                source = self._source(section)
                if outcome.value is None:
                    records[section.key] = self._failed(aoi, section, title, source, outcome.error)
                    continue
                started = time.perf_counter()
                try:
                    drawn = outcome.value()
                except (GeoSuiteError, ValueError) as exc:
                    if options.strict:
                        raise
                    records[section.key] = self._failed(aoi, section, title, source, exc)
                    continue
                first = pdf.pages
                for figure in drawn.pages:
                    pdf.add(figure)
                written = (
                    drawn.export(data_folder / f"{section.stem}.pdf")
                    if options.data or options.png
                    else []
                )
                files += written
                names = drawn.page_names
                bookmarks.append(_bookmark(title, first, names, lang))
                records[section.key] = SectionRecord(
                    key=section.key,
                    title=title,
                    status=SectionStatus.DONE,
                    pages=(FRONT_PAGES + first + 1, FRONT_PAGES + pdf.pages),
                    page_names=names,
                    source=source,
                    fact=drawn.fact,
                    files=tuple(_relative(path, options.folder) for path in written),
                    measure_seconds=round(outcome.seconds, 3),
                    draw_seconds=round(time.perf_counter() - started, 3),
                )
                log.success("%s: %s drawn (%d page(s))", aoi.label, title, len(drawn.pages))
                del drawn
                gc.collect()  # the pages hold large images; free them before the next theme
            ordered = _in_order(records, plan, lang, aoi.unit)
            total = FRONT_PAGES + pdf.pages
            front = self._contents(aoi, options, ordered, total)
            contents = Bookmark(label("dossier_contents_page", lang), 0, front=True)
            pdf.finish([front], [contents, *bookmarks])
        manifest = DossierManifest(
            unit=aoi.unit,
            title=options.title,
            pdf=pdf_path.name,
            pages=total,
            paper=options.paper.display_name,
            lang=lang,
            sections=tuple(ordered),
            created_at=datetime.now().astimezone(),
        )
        manifest_path = write_json(manifest, pdf_path.with_suffix(".json"))
        done = manifest.count(SectionStatus.DONE)
        log.success(
            "%s: dossier written with %d of %d theme(s), %d page(s): %s",
            aoi.label,
            done,
            len(plan.themes),
            manifest.pages,
            pdf_path,
        )
        return DossierOutcome(pdf_path, manifest_path, manifest, tuple(files))

    def _source(self, section: Section) -> str:
        if isinstance(section, CarSection):
            return section_source(CAR, car_source=section.settings.source)
        if isinstance(section, LocationSection) and section.context.aoi.provenance is not None:
            return section.context.aoi.provenance.source
        return section_source(section.key)

    @staticmethod
    def _failed(
        aoi: AOI, section: Section, title: str, source: str, error: Failure | None
    ) -> SectionRecord:
        reason = _short(str(error))
        log.error("%s: %s left out: %s", aoi.label, title, reason)
        return SectionRecord(
            key=section.key,
            title=title,
            status=SectionStatus.FAILED,
            source=source,
            reason=reason,
        )

    def _contents(
        self, aoi: AOI, options: DossierOptions, records: Sequence[SectionRecord], pages: int
    ) -> Figure:
        lang = options.lang
        rows = [_contents_row(record, lang) for record in records]
        geographic = aoi.to_crs(SIRGAS2000_GEOGRAPHIC)
        states = self._states.states()
        done = sum(1 for record in records if record.status is SectionStatus.DONE)
        asked = sum(1 for record in records if record.status is not SectionStatus.SKIPPED)
        summary = TablePanel(
            heading=label("dossier_summary", lang),
            rows=(
                (label("area", lang), f"{format_number(aoi.area_ha(), lang, 1)} ha"),
                (
                    label("dossier_themes", lang),
                    label("dossier_themes_count", lang).format(done=done, asked=asked),
                ),
                (label("dossier_pages", lang), str(pages)),
                (label("dossier_paper", lang), options.paper.display_name),
            ),
        )
        notes = [label("dossier_note_sources", lang)]
        missing = len(records) - done
        if missing:
            notes.append(label("dossier_note_missing", lang).format(count=missing))
        if options.data:
            folder = dossier_pdf_path(options.folder, aoi.unit.slug, lang).with_suffix("").name
            notes.append(label("dossier_note_data", lang).format(folder=f"{folder}/"))
        stamp = stamp_panel(
            label("dossier_product", lang),
            sources_of(aoi, self._states.provenance(), lang),
            None,
            options.paper,
            lang,
            author=options.author,
            organization=options.organization,
            today=options.day,
        )
        panels = [
            SidePanel(
                title_panel(label("dossier_title", lang), aoi.unit, lang, options.title or ""),
                grow=1.0,
            ),
            SidePanel(locator_panel(geographic, states, lang), grow=2.0),
            SidePanel(summary, grow=1.0),
            SidePanel(
                TablePanel(
                    heading=label("dossier_notes", lang),
                    rows=tuple((str(number), note) for number, note in enumerate(notes, 1)),
                ),
                grow=1.0,
            ),
            SidePanel(stamp, grow=1.0),
        ]
        sheet = MapSheet(options.paper, style=IEF_TR, lang=lang)
        log.info("Drawing the contents of the dossier of %s", aoi.label)
        figure, _ = render_contents(rows, sheet, panels)
        return figure


def _relative(path: Path, folder: Path) -> str:
    """``path`` from the folder of the manifest, with forward slashes."""
    try:
        return path.relative_to(folder).as_posix()
    except ValueError:
        return path.as_posix()


_PAGE_LABELS: Final = {"mapa": "dossier_page_map", "map": "dossier_page_map"}
_SUMMARY_PAGES: Final = frozenset({"resumo", "summary"})


def _page_title(name: str, lang: Language) -> str:
    """``Mapa``, ``Resumo`` or a year, for the bookmarks."""
    if name in _PAGE_LABELS:
        return label(_PAGE_LABELS[name], lang)
    if name in _SUMMARY_PAGES:
        return label("dossier_page_summary", lang)
    return name


def _bookmark(title: str, first: int, names: Sequence[str], lang: Language) -> Bookmark:
    """The bookmark of a section, with one child per page when it has several."""
    if len(names) < 2:  # noqa: PLR2004 - one page needs no children
        return Bookmark(title, first)
    children = tuple(
        Bookmark(_page_title(name, lang), first + index) for index, name in enumerate(names)
    )
    return Bookmark(title, first, children=children)


def _contents_row(record: SectionRecord, lang: Language) -> ContentsRow:
    if record.status is SectionStatus.DONE and record.pages is not None:
        first, last = record.pages
        pages = str(first) if first == last else f"{first}-{last}"
        return ContentsRow(record.title, pages, record.source, record.fact or "")
    reason = (
        record.reason
        if record.status is SectionStatus.SKIPPED
        else label("dossier_failed", lang).format(reason=record.reason)
    )
    return ContentsRow(
        record.title, label("dossier_left_out", lang), record.source, reason or "", missing=True
    )


def _in_order(
    records: dict[str, SectionRecord], plan: UnitPlan, lang: Language, unit: TerritorialUnit
) -> list[SectionRecord]:
    """Every section asked for, drawn or not, in dossier order."""
    skipped = {
        key: SectionRecord(
            key=key,
            title=section_title(key, lang, unit),
            status=SectionStatus.SKIPPED,
            source=section_source(key),
            reason=label("dossier_not_for_car" if key == CAR else "dossier_not_for_vector", lang),
        )
        for key, _ in plan.skipped
    }
    merged = {**records, **skipped}
    return [merged[key] for key in DOSSIER_THEMES if key in merged]


@dataclass(frozen=True, slots=True)
class JobOutcome:
    """Every dossier a job wrote, and the units it could not make.

    Attributes:
        dossiers: One per unit made, in the order of the job.
        failures: ``(unit, reason)`` for units that could not be resolved.
    """

    dossiers: tuple[DossierOutcome, ...] = ()
    failures: tuple[tuple[UnitSpec, str], ...] = field(default=())

    @property
    def complete(self) -> bool:
        """Every unit has its dossier, with every theme asked for."""
        return not self.failures and all(dossier.failed == 0 for dossier in self.dossiers)


def run_job(
    service: DossierService, plans: Sequence[UnitPlan], options: DossierOptions
) -> JobOutcome:
    """Write one dossier per unit; a unit that fails is reported and the others go on.

    Args:
        service: The dossier service (:func:`open_dossier_service`).
        plans: What each unit gets (:func:`~geosuite.workflows.jobs.plan_job`).
        options: Output and run options (:meth:`DossierOptions.of`).

    Raises:
        GeoSuiteError: With ``options.strict``, the first failure.
        ExportError: If a file cannot be written.
    """
    dossiers: list[DossierOutcome] = []
    failures: list[tuple[UnitSpec, str]] = []
    for plan in plans:
        try:
            dossiers.append(service.build(plan, options))
        except ExportError:
            raise
        except GeoSuiteError as exc:
            if options.strict:
                raise
            log.error("%s: no dossier: %s", plan.unit.describe(), exc)
            failures.append((plan.unit, str(exc)))
    return JobOutcome(tuple(dossiers), tuple(failures))


@contextmanager
def open_dossier_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
) -> Iterator[DossierService]:
    """Build a :class:`DossierService` on one HTTP client, one cache and one Earth Engine session.

    Every service of the dossier shares them: the boundary of the unit and the
    state meshes are fetched once, Earth Engine starts once (on the first
    request, so a dossier read from the cache needs no credentials), and the
    SICAR transport is mounted for the CAR theme.

    Args:
        settings: Cache, HTTP and Earth Engine settings.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of the boundaries analysed; the insets use ``minima``.

    Yields:
        The service; HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    results = DiskCache(settings.cache_dir, ttl=None)
    session = EarthEngineSession(
        settings.ee_project, service_account_key=settings.ee_service_account_key
    )
    dataset = land_cover_dataset()
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry, mounts=sicar_mounts()) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = SharedBoundaries(IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy))
        wiring = CarWiring(http, cache, results, aois, context, policy)

        def car(source: CarSource, archive: Path | None) -> CarReportService:
            return car_service_on(wiring, source=source, archive=archive)

        land_cover = EarthEngineClient.on(session, results, policy=policy, scale_m=dataset.scale_m)
        yield DossierService(
            aois,
            context,
            LocationMapService(aois, context),
            LandCoverService(aois, context, land_cover, dataset),
            ThemeService(aois, context, EarthEngineClient.on(session, results, policy=policy)),
            VectorThemeService(aois, context, FeatureClient(http, results, policy=policy)),
            car,
        )
