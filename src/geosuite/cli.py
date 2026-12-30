"""Command-line interface for ``geosuite``.

The ``geosuite`` console script calls :func:`run`, which turns every
:class:`~geosuite.exceptions.GeoSuiteError` into an ``[ERRO]`` line and the
exception's exit code instead of a traceback.

Commands:
    info    Runtime environment, settings in effect and optional extras.
    aoi     Resolve a region, state, municipality or the Legal Amazon and fetch
            its official IBGE boundary (``geosuite aoi municipality --help``).
    report  Cartographic products; ``report location`` draws the location map
            of a unit as PDF, PNG, JSON and KMZ, ``report land-cover`` the
            multitemporal land use and land cover report from MapBiomas on Earth
            Engine, and ``report slope``, ``soil-texture``, ``soil-carbon``,
            ``precipitation``, ``surface-temperature``, ``ndvi``, ``evi``,
            ``forest-type`` and ``tree-proximate-people`` the raster theme
            reports (``geosuite report slope --help``); ``report soils``,
            ``geomorphology``, ``vegetation``, ``biomes`` and ``hydrography``
            the vector theme reports from the IBGE and ANA feature services,
            and ``report car property`` / ``report car municipality`` the CAR
            characterization of a property from its code and the CAR dossier
            of a municipality.

Data (summaries) goes to stdout and log lines ([INFO], [OK], [AVISO], [ERRO])
to stderr, so ``geosuite aoi ... > summary.txt`` keeps only the data.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from collections.abc import Callable, Sequence
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NamedTuple

import pyproj
import typer
from pyproj.database import get_database_metadata

from geosuite import __version__
from geosuite.adapters.ibge.malhas import MeshQuality
from geosuite.config import load_settings
from geosuite.core.crs import crs_label
from geosuite.domain.aoi import AOI
from geosuite.domain.car import CarSource, car_unit
from geosuite.domain.catalog import (
    THEMES,
    VECTOR_THEMES,
    get_theme,
    get_vector_theme,
    land_cover_dataset,
)
from geosuite.domain.mapbiomas import NATIVE_VEGETATION_GROUPS
from geosuite.domain.periods import Period
from geosuite.domain.themes.base import Theme, text
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import DrainageNetwork, DrainageTheme
from geosuite.exceptions import ExportError, GeoSuiteError
from geosuite.log import configure_logging, get_logger
from geosuite.ports import CachePolicy
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.reporting.exporters import vector_driver, write_aois
from geosuite.workflows.aoi import AOIService, open_aoi_service
from geosuite.workflows.car import (
    CarReportOptions,
    CarReportService,
    DossierReport,
    PropertyReport,
    export_car_report,
    open_car_service,
)
from geosuite.workflows.car import default_pdf_path as car_pdf_path
from geosuite.workflows.land_cover import (
    LandCoverReport,
    LandCoverReportOptions,
    LandCoverService,
    export_land_cover,
    open_land_cover_service,
)
from geosuite.workflows.location_map import (
    LocationMap,
    LocationMapOptions,
    LocationMapService,
    export_location_map,
    open_location_service,
)
from geosuite.workflows.themes import (
    ThemeReport,
    ThemeReportOptions,
    ThemeService,
    export_theme,
    open_theme_service,
)
from geosuite.workflows.vectors import (
    DrainageReport,
    VectorReport,
    VectorReportOptions,
    VectorThemeService,
    export_vector_report,
    open_vector_service,
)

log = get_logger(__name__)


class OptionalExtra(NamedTuple):
    """An optional dependency group declared in ``pyproject.toml``.

    Attributes:
        extra: Name of the extra, as used in ``pip install -e ".[extra]"``.
        module: Top-level module that proves the extra is installed.
        distribution: Distribution name shown to the user.
    """

    extra: str
    module: str
    distribution: str


OPTIONAL_EXTRAS: tuple[OptionalExtra, ...] = (
    OptionalExtra(extra="ee", module="ee", distribution="earthengine-api"),
    OptionalExtra(extra="parquet", module="duckdb", distribution="duckdb"),
)

app = typer.Typer(
    name="geosuite",
    help="Automated geospatial characterization of Brazilian territorial units.",
    no_args_is_help=True,
    add_completion=False,
)
aoi_app = typer.Typer(
    help=(
        "Resolve a territorial unit and fetch its official IBGE boundary. "
        "Downloads are cached; a second run reads the cache."
    ),
    no_args_is_help=True,
)
app.add_typer(aoi_app, name="aoi")
report_app = typer.Typer(
    help="Cartographic products for a territorial unit (alias: relatorio).",
    no_args_is_help=True,
)
location_app = typer.Typer(
    help=(
        "Location map: the unit over a satellite basemap with graticule, scale and "
        "north arrow, situation maps, statistics, legend and stamp (alias: localizacao)."
    ),
    no_args_is_help=True,
)
land_cover_app = typer.Typer(
    help=(
        "Multitemporal land use and land cover (MapBiomas on Earth Engine): one map per "
        "year, a summary page, JSON and CSV (alias: uso-solo)."
    ),
    no_args_is_help=True,
)
app.add_typer(report_app, name="report")
app.add_typer(report_app, name="relatorio", hidden=True)
report_app.add_typer(location_app, name="location")
report_app.add_typer(location_app, name="localizacao", hidden=True)
report_app.add_typer(land_cover_app, name="land-cover")
report_app.add_typer(land_cover_app, name="uso-solo", hidden=True)


def _version_callback(value: bool) -> None:
    """Print the package version and stop when ``--version`` is given."""
    if value:
        typer.echo(f"geosuite {__version__}")
        raise typer.Exit


@app.callback()
def main(
    _version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            help="Show the version and exit.",
            callback=_version_callback,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Automated geospatial characterization of Brazilian territorial units."""


def extra_status(extra: OptionalExtra) -> str:
    """Describe whether an optional extra is importable in this environment.

    Args:
        extra: The optional dependency group to check.

    Returns:
        ``"installed"`` or an install hint for the missing extra.
    """
    if importlib.util.find_spec(extra.module) is not None:
        return "installed"
    return f'missing (pip install -e ".[{extra.extra}]")'


def proj_status() -> str:
    """Describe the PROJ library and EPSG database that pyproj loaded.

    Areas and CRS lookups depend on them (``EPSG:10857`` needs EPSG v12), so
    this line is the first thing to check when a CRS is reported as unknown.

    Returns:
        For example ``"9.8.1 (pyproj 3.8.0, EPSG v12.029)"``.
    """
    epsg = get_database_metadata("EPSG.VERSION") or "unknown"
    return f"{pyproj.proj_version_str} (pyproj {pyproj.__version__}, EPSG {epsg})"


def gdal_status() -> str:
    """Describe the GDAL build that writes vector files (bundled in the pyogrio wheel).

    Returns:
        For example ``"3.12.4 (pyogrio 0.13.0)"``, or why GDAL is unavailable.
    """
    try:
        import pyogrio  # noqa: PLC0415 - loads GDAL; only this command needs it
    except ImportError as exc:  # pragma: no cover - pyogrio is a required dependency
        return f"unavailable ({exc})"
    return f"{pyogrio.__gdal_version_string__} (pyogrio {pyogrio.__version__})"


@app.command()
def info() -> None:
    """Show the runtime environment, the settings in effect and the installed extras."""
    settings = load_settings()
    typer.echo(f"geosuite   {__version__}")
    typer.echo(f"python     {platform.python_version()} ({sys.executable})")
    typer.echo(f"platform   {platform.platform()}")
    typer.echo(f"proj       {proj_status()}")
    typer.echo(f"gdal       {gdal_status()}")
    typer.echo(f"ee project {settings.ee_project or '(not set: GEOSUITE_EE_PROJECT)'}")
    key = settings.ee_service_account_key
    auth = f"service account ({key})" if key else "user credentials (earthengine authenticate)"
    typer.echo(f"ee auth    {auth}")
    typer.echo(f"cache dir  {settings.cache_dir}")
    ttl = f"{settings.cache_ttl_days:g} days" if settings.cache_ttl else "never expires"
    typer.echo(f"cache ttl  {ttl}")
    typer.echo(f"http       timeout {settings.http_timeout:g} s, {settings.http_retries} retries")
    typer.echo(f"log level  {settings.log_level}")
    typer.echo(f"author     {settings.author or '(not set: GEOSUITE_AUTHOR)'}")
    typer.echo(f"org        {settings.organization or '(not set: GEOSUITE_ORGANIZATION)'}")
    for extra in OPTIONAL_EXTRAS:
        typer.echo(f"extra[{extra.extra}]  {extra.distribution}: {extra_status(extra)}")


# ---------------------------------------------------------------------------
# geosuite aoi
# ---------------------------------------------------------------------------
UfOption = Annotated[
    str | None,
    typer.Option("--uf", help="State that contains the municipality: MG, 31 or 'Minas Gerais'."),
]
OutputOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="Also write the boundary to a file: .gpkg, .geojson, .fgb, .shp, .kml or .kmz.",
        dir_okay=False,
    ),
]
QualityOption = Annotated[
    MeshQuality,
    typer.Option("--quality", help="IBGE mesh detail (maxima keeps official areas)."),
]
RefreshOption = Annotated[
    bool, typer.Option("--refresh", help="Download again even if the cached copy is fresh.")
]
OfflineOption = Annotated[
    bool, typer.Option("--offline", help="Never download; use cached copies, even expired ones.")
]


def cache_policy(*, refresh: bool, offline: bool) -> CachePolicy:
    """Translate the ``--refresh`` / ``--offline`` flags into a cache policy.

    Raises:
        typer.BadParameter: If both flags are given.
    """
    if refresh and offline:
        raise typer.BadParameter("--refresh and --offline cannot be combined")
    if refresh:
        return CachePolicy.REFRESH
    if offline:
        return CachePolicy.OFFLINE
    return CachePolicy.DEFAULT


def _summary_lines(aoi: AOI, output: Path | None) -> list[str]:
    unit = aoi.unit
    min_lon, min_lat, max_lon, max_lat = aoi.geographic_bounds
    metric = aoi.metric_crs()
    lines = [
        f"unit       {unit.label} ({unit.kind}, code {unit.code})",
        f"area       {aoi.area_ha():,.1f} ha (geodesic, GRS80 ellipsoid)",
        f"bounds     {min_lon:.4f}, {min_lat:.4f}, {max_lon:.4f}, {max_lat:.4f} (lon/lat)",
        f"crs        {aoi.crs}; metric: {crs_label(metric)} ({metric.name})",
    ]
    if aoi.provenance is not None:
        lines.append(f"source     {aoi.provenance.citation()}")
    if output is not None:
        lines.append(f"output     {output}")
    return lines


def _run_aoi(
    fetch: Callable[[AOIService], AOI],
    *,
    output: Path | None,
    quality: MeshQuality,
    refresh: bool,
    offline: bool,
) -> None:
    """Shared body of the ``aoi`` commands: settings, cache policy, fetch, print, export."""
    policy = cache_policy(refresh=refresh, offline=offline)
    if output is not None:
        try:
            vector_driver(output)
        except ExportError as exc:
            raise typer.BadParameter(str(exc), param_hint="--output") from None
    settings = load_settings()
    configure_logging(settings.log_level)
    with open_aoi_service(settings, policy=policy, quality=quality) as service:
        aoi = fetch(service)
    log.success("%s: boundary ready (%s)", aoi.label, f"{aoi.area_ha():,.1f} ha")
    if output is not None:
        write_aois([aoi], output)
        log.success("Wrote %s", output)
    for line in _summary_lines(aoi, output):
        typer.echo(line)


@aoi_app.command("municipality")
def aoi_municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
    uf: UfOption = None,
    output: OutputOption = None,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Municipality boundary by name or IBGE code (alias: municipio).

    A name shared by several states (e.g. "Bom Jesus") stops with the list of
    candidates; pass --uf or the IBGE code to choose one.
    """
    _run_aoi(
        lambda service: service.boundary(service.municipality(query, uf)),
        output=output,
        quality=quality,
        refresh=refresh,
        offline=offline,
    )


@aoi_app.command("state")
def aoi_state(
    query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
    output: OutputOption = None,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """State boundary by acronym, IBGE code or name (alias: estado)."""
    _run_aoi(
        lambda service: service.boundary(service.state(query)),
        output=output,
        quality=quality,
        refresh=refresh,
        offline=offline,
    )


@aoi_app.command("region")
def aoi_region(
    query: Annotated[str, typer.Argument(help="Name (Sudeste), IBGE code (3) or acronym (SE).")],
    output: OutputOption = None,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Macro-region boundary (alias: regiao)."""
    _run_aoi(
        lambda service: service.boundary(service.region(query)),
        output=output,
        quality=quality,
        refresh=refresh,
        offline=offline,
    )


@aoi_app.command("legal-amazon")
def aoi_legal_amazon(
    output: OutputOption = None,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Legal Amazon derived from the state meshes, LC 124/2007 art. 2 (alias: amazonia-legal)."""
    _run_aoi(
        lambda service: service.legal_amazon(),
        output=output,
        quality=quality,
        refresh=refresh,
        offline=offline,
    )


# Portuguese aliases, hidden from --help to keep it short (each command's help names its alias).
aoi_app.command("municipio", hidden=True)(aoi_municipality)
aoi_app.command("estado", hidden=True)(aoi_state)
aoi_app.command("regiao", hidden=True)(aoi_region)
aoi_app.command("amazonia-legal", hidden=True)(aoi_legal_amazon)


# ---------------------------------------------------------------------------
# geosuite report location
# ---------------------------------------------------------------------------
PdfOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="PDF to write; PNG, JSON and KMZ beside it (default: outputs/<unit>_localizacao.pdf).",
        dir_okay=False,
    ),
]
PngOption = Annotated[bool, typer.Option("--png/--no-png", help="Also write a 200 dpi PNG.")]
JsonOption = Annotated[
    bool, typer.Option("--json/--no-json", help="Also write the statistics as JSON.")
]
KmzOption = Annotated[bool, typer.Option("--kmz", help="Also write the boundary as KMZ.")]
BasemapOption = Annotated[
    Basemap, typer.Option("--basemap", help="Background of the main map (tiles are cached).")
]
PaperOption = Annotated[
    PaperSize, typer.Option("--paper", help="Landscape page; ief-tr is the 24 x 17 in v1 sheet.")
]
LangOption = Annotated[
    Language, typer.Option("--lang", help="Language of the map: pt (default) or en.")
]
OUTPUT_DIR = Path("outputs")
_FILE_SUFFIX = {Language.PT_BR: "localizacao", Language.EN: "location"}


class LocationRequest(NamedTuple):
    """Options shared by the ``report location`` commands."""

    output: Path | None
    png: bool
    json: bool
    kmz: bool
    basemap: Basemap
    paper: PaperSize
    lang: Language
    quality: MeshQuality
    refresh: bool
    offline: bool


def default_pdf_path(slug: str, lang: Language) -> Path:
    """Return ``outputs/<slug>_localizacao.pdf`` (``_location.pdf`` in English)."""
    return OUTPUT_DIR / f"{slug}_{_FILE_SUFFIX[lang]}.pdf"


def _location_summary(result: LocationMap, files: list[Path]) -> list[str]:
    aoi, frame = result.aoi, result.sheet.frame
    unit = aoi.unit
    lines = [
        f"unit       {unit.label} ({unit.kind}, code {unit.code})",
        f"area       {result.summary.area_ha:,.1f} ha (geodesic, GRS80 ellipsoid)",
        f"map        1:{frame.scale_denominator:,} on {result.options.paper.display_name}, "
        f"{crs_label(frame.crs)}",
        f"basemap    {frame.attribution or 'none'}",
    ]
    lines += [f"{path.suffix.lstrip('.'):<10} {path}" for path in files]
    return lines


def _run_location(fetch: Callable[[LocationMapService], AOI], request: LocationRequest) -> None:
    """Shared body of the ``report location`` commands: fetch, render, export, print."""
    policy = cache_policy(refresh=request.refresh, offline=request.offline)
    if request.output is not None and request.output.suffix.lower() != ".pdf":
        raise typer.BadParameter(
            "the map is written as PDF: use a .pdf name", param_hint="--output"
        )
    settings = load_settings()
    configure_logging(settings.log_level)
    options = LocationMapOptions(
        paper=request.paper,
        basemap=request.basemap,
        lang=request.lang,
        author=settings.author,
        organization=settings.organization,
        tile_cache=settings.cache_dir / "tiles",
    )
    with open_location_service(settings, policy=policy, quality=request.quality) as service:
        aoi = fetch(service)
        result = service.build(aoi, options)
    pdf = request.output or default_pdf_path(aoi.unit.slug, request.lang)
    files = export_location_map(result, pdf, png=request.png, json=request.json, kmz=request.kmz)
    log.success("%s: location map written (%d file(s))", aoi.label, len(files))
    for line in _location_summary(result, files):
        typer.echo(line)


@location_app.command("municipality")
def location_municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
    uf: UfOption = None,
    output: PdfOption = None,
    png: PngOption = True,
    json: JsonOption = True,
    kmz: KmzOption = False,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Location map of a municipality by name or IBGE code (alias: municipio)."""
    request = LocationRequest(
        output, png, json, kmz, basemap, paper, lang, quality, refresh, offline
    )
    _run_location(
        lambda service: service.aois.boundary(service.aois.municipality(query, uf)), request
    )


@location_app.command("state")
def location_state(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
    output: PdfOption = None,
    png: PngOption = True,
    json: JsonOption = True,
    kmz: KmzOption = False,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Location map of a state (alias: estado)."""
    request = LocationRequest(
        output, png, json, kmz, basemap, paper, lang, quality, refresh, offline
    )
    _run_location(lambda service: service.aois.boundary(service.aois.state(query)), request)


@location_app.command("region")
def location_region(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name (Sudeste), IBGE code (3) or acronym (SE).")],
    output: PdfOption = None,
    png: PngOption = True,
    json: JsonOption = True,
    kmz: KmzOption = False,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Location map of a macro-region (alias: regiao)."""
    request = LocationRequest(
        output, png, json, kmz, basemap, paper, lang, quality, refresh, offline
    )
    _run_location(lambda service: service.aois.boundary(service.aois.region(query)), request)


@location_app.command("legal-amazon")
def location_legal_amazon(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    output: PdfOption = None,
    png: PngOption = True,
    json: JsonOption = True,
    kmz: KmzOption = False,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Location map of the Legal Amazon, LC 124/2007 art. 2 (alias: amazonia-legal)."""
    request = LocationRequest(
        output, png, json, kmz, basemap, paper, lang, quality, refresh, offline
    )
    _run_location(lambda service: service.aois.legal_amazon(), request)


location_app.command("municipio", hidden=True)(location_municipality)
location_app.command("estado", hidden=True)(location_state)
location_app.command("regiao", hidden=True)(location_region)
location_app.command("amazonia-legal", hidden=True)(location_legal_amazon)


# ---------------------------------------------------------------------------
# geosuite report land-cover
# ---------------------------------------------------------------------------
LandCoverPdfOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="PDF to write; PNG, JSON and CSV beside it (default: outputs/<unit>_uso_solo.pdf).",
        dir_okay=False,
    ),
]
YearsOption = Annotated[
    str,
    typer.Option(
        "--years",
        "-y",
        help=(
            "Years: '1985,2000,2025', '2015-2025', '1985-2025:5', 'all', 'last' or "
            "'default' (one per decade and the last)."
        ),
    ),
]
TransitionsOption = Annotated[
    bool,
    typer.Option(
        "--transitions/--no-transitions", help="Measure class changes, first to last year."
    ),
]
MapsOption = Annotated[
    bool, typer.Option("--maps/--no-maps", help="Draw one map page per year (summary always).")
]
PagesPngOption = Annotated[
    bool, typer.Option("--png/--no-png", help="Also write one 200 dpi PNG per page.")
]
ResultJsonOption = Annotated[
    bool, typer.Option("--json/--no-json", help="Also write the areas and transitions as JSON.")
]
CsvOption = Annotated[
    bool, typer.Option("--csv/--no-csv", help="Also write the area per class and year as CSV.")
]
_LAND_COVER_SUFFIX = {Language.PT_BR: "uso_solo", Language.EN: "land_cover"}


class LandCoverRequest(NamedTuple):
    """Options shared by the ``report land-cover`` commands."""

    years: str
    transitions: bool
    maps: bool
    output: Path | None
    png: bool
    json: bool
    csv: bool
    basemap: Basemap
    paper: PaperSize
    lang: Language
    quality: MeshQuality
    refresh: bool
    offline: bool


def land_cover_pdf_path(slug: str, lang: Language) -> Path:
    """Return ``outputs/<slug>_uso_solo.pdf`` (``_land_cover.pdf`` in English)."""
    return OUTPUT_DIR / f"{slug}_{_LAND_COVER_SUFFIX[lang]}.pdf"


def _land_cover_summary(report: LandCoverReport, files: list[Path]) -> list[str]:
    result, dataset = report.result, report.dataset
    unit, last = result.unit, result.years[-1]
    mapped = result.mapped_area_ha(last)
    native = result.group_share(last, dataset.legend, NATIVE_VEGETATION_GROUPS)
    lines = [
        f"unit       {unit.label} ({unit.kind}, code {unit.code})",
        f"dataset    {dataset.publisher} {dataset.edition} ({dataset.key})",
        f"years      {', '.join(map(str, result.years))}",
        f"mapped     {mapped:,.1f} of {result.region_area_ha:,.1f} ha in {last} "
        f"({result.mapped_share(last):.1%})",
        f"native     {native:.1%} of the mapped area in {last} (forest and herbaceous groups)",
    ]
    if result.transition_years is not None:
        first, end = result.transition_years
        lines.append(
            f"changed    {result.changed_area_ha():,.1f} ha changed class, {first} > {end}"
        )
    lines += [f"{path.suffix.lstrip('.'):<10} {path}" for path in files]
    return lines


def _run_land_cover(fetch: Callable[[LandCoverService], AOI], request: LandCoverRequest) -> None:
    """Shared body of the ``report land-cover`` commands: fetch, measure, draw, export, print."""
    policy = cache_policy(refresh=request.refresh, offline=request.offline)
    if request.output is not None and request.output.suffix.lower() != ".pdf":
        raise typer.BadParameter(
            "the report is written as PDF: use a .pdf name", param_hint="--output"
        )
    try:
        years = land_cover_dataset().parse_years(request.years)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--years") from None
    settings = load_settings()
    configure_logging(settings.log_level)
    options = LandCoverReportOptions(
        years=years,
        transitions=request.transitions,
        maps=request.maps,
        paper=request.paper,
        basemap=request.basemap,
        lang=request.lang,
        author=settings.author,
        organization=settings.organization,
        tile_cache=settings.cache_dir / "tiles",
    )
    with open_land_cover_service(settings, policy=policy, quality=request.quality) as service:
        aoi = fetch(service)
        report = service.build(aoi, options)
    pdf = request.output or land_cover_pdf_path(aoi.unit.slug, request.lang)
    files = export_land_cover(report, pdf, png=request.png, json=request.json, csv=request.csv)
    log.success(
        "%s: land cover report written (%d page(s), %d file(s))",
        aoi.label,
        len(report.pages),
        len(files),
    )
    for line in _land_cover_summary(report, files):
        typer.echo(line)


@land_cover_app.command("municipality")
def land_cover_municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
    uf: UfOption = None,
    years: YearsOption = "default",
    transitions: TransitionsOption = True,
    maps: MapsOption = True,
    output: LandCoverPdfOption = None,
    png: PagesPngOption = True,
    json: ResultJsonOption = True,
    csv: CsvOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Land cover report of a municipality by name or IBGE code (alias: municipio)."""
    request = LandCoverRequest(
        years, transitions, maps, output, png, json, csv, basemap, paper, lang, quality,
        refresh, offline,
    )  # fmt: skip
    _run_land_cover(
        lambda service: service.aois.boundary(service.aois.municipality(query, uf)), request
    )


@land_cover_app.command("state")
def land_cover_state(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
    years: YearsOption = "default",
    transitions: TransitionsOption = True,
    maps: MapsOption = True,
    output: LandCoverPdfOption = None,
    png: PagesPngOption = True,
    json: ResultJsonOption = True,
    csv: CsvOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Land cover report of a state (alias: estado)."""
    request = LandCoverRequest(
        years, transitions, maps, output, png, json, csv, basemap, paper, lang, quality,
        refresh, offline,
    )  # fmt: skip
    _run_land_cover(lambda service: service.aois.boundary(service.aois.state(query)), request)


@land_cover_app.command("region")
def land_cover_region(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name (Sudeste), IBGE code (3) or acronym (SE).")],
    years: YearsOption = "default",
    transitions: TransitionsOption = True,
    maps: MapsOption = True,
    output: LandCoverPdfOption = None,
    png: PagesPngOption = True,
    json: ResultJsonOption = True,
    csv: CsvOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Land cover report of a macro-region (alias: regiao)."""
    request = LandCoverRequest(
        years, transitions, maps, output, png, json, csv, basemap, paper, lang, quality,
        refresh, offline,
    )  # fmt: skip
    _run_land_cover(lambda service: service.aois.boundary(service.aois.region(query)), request)


@land_cover_app.command("legal-amazon")
def land_cover_legal_amazon(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    years: YearsOption = "default",
    transitions: TransitionsOption = True,
    maps: MapsOption = True,
    output: LandCoverPdfOption = None,
    png: PagesPngOption = True,
    json: ResultJsonOption = True,
    csv: CsvOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Land cover report of the Legal Amazon, LC 124/2007 art. 2 (alias: amazonia-legal)."""
    request = LandCoverRequest(
        years, transitions, maps, output, png, json, csv, basemap, paper, lang, quality,
        refresh, offline,
    )  # fmt: skip
    _run_land_cover(lambda service: service.aois.legal_amazon(), request)


land_cover_app.command("municipio", hidden=True)(land_cover_municipality)
land_cover_app.command("estado", hidden=True)(land_cover_state)
land_cover_app.command("regiao", hidden=True)(land_cover_region)
land_cover_app.command("amazonia-legal", hidden=True)(land_cover_legal_amazon)


# ---------------------------------------------------------------------------
# geosuite report <theme>: slope, soil, climate, vegetation and forests
# ---------------------------------------------------------------------------
ThemePdfOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help="PDF to write; PNG, JSON and CSV beside it (default: outputs/<unit>_<theme>.pdf).",
        dir_okay=False,
    ),
]
PeriodOption = Annotated[
    str | None,
    typer.Option(
        "--period",
        "-p",
        help=(
            "Years ('1985,2005,2024'), a range of years ('1991-2020') or a month ('2025-08'), "
            "depending on the theme (see 'geosuite report <theme> --help'); themes without a "
            "period reject it."
        ),
    ),
]
ThemeJsonOption = Annotated[
    bool, typer.Option("--json/--no-json", help="Also write the measurements as JSON.")
]
ThemeCsvOption = Annotated[
    bool, typer.Option("--csv/--no-csv", help="Also write the area of each class as CSV.")
]
THEME_ALIASES: dict[str, str] = {
    "slope": "declividade",
    "soil-texture": "textura-solo",
    "soil-carbon": "carbono-solo",
    "precipitation": "precipitacao",
    "surface-temperature": "temperatura-superficie",
    "forest-type": "tipologia-florestal",
    "tree-proximate-people": "pessoas-arvores",
}
"""Portuguese names of the theme commands (hidden aliases)."""


class ThemeRequest(NamedTuple):
    """Options shared by the ``report <theme>`` commands."""

    theme: str
    period: str | None
    output: Path | None
    png: bool
    json: bool
    csv: bool
    basemap: Basemap
    paper: PaperSize
    lang: Language
    quality: MeshQuality
    refresh: bool
    offline: bool


def theme_pdf_path(slug: str, theme: Theme, lang: Language) -> Path:
    """Return ``outputs/<slug>_<theme>.pdf`` (``_declividade.pdf``, ``_slope.pdf``...)."""
    suffix = text(theme.file_suffix, "pt" if lang is Language.PT_BR else "en")
    return OUTPUT_DIR / f"{slug}_{suffix}.pdf"


def _theme_summary(report: ThemeReport, files: list[Path]) -> list[str]:
    result, theme = report.result, report.theme
    unit = result.unit
    lines = [
        f"unit       {unit.label} ({unit.kind}, code {unit.code})",
        f"theme      {theme.key}: {theme.source.publisher}, {theme.source.dataset}, "
        f"{theme.source.edition}",
    ]
    period = theme.describe_period(result.period)
    if period is not None:
        lines.append(f"period     {period}")
    lines.append(
        f"covered    {result.mapped_area_ha:,.1f} of {result.region_area_ha:,.1f} ha "
        f"({result.mapped_share:.1%})"
    )
    if result.statistics:
        main = result.statistics[0]
        lines.append(
            f"{main.variable:<10} mean {main.mean:,.2f} {main.unit}, median {main.median:,.2f}, "
            f"p10-p90 {main.p10:,.2f}-{main.p90:,.2f}"
        )
    dominant = result.dominant()
    if dominant is not None:
        lines.append(f"dominant   {dominant.label} ({dominant.area_ha:,.1f} ha)")
    lines += [
        f"total      {item.name_en}: {item.value:,.0f} {item.unit_en}" for item in result.totals
    ]
    lines += [f"{path.suffix.lstrip('.'):<10} {path}" for path in files]
    return lines


def _run_theme(fetch: Callable[[ThemeService], AOI], request: ThemeRequest) -> None:
    """Shared body of the ``report <theme>`` commands: fetch, measure, draw, export, print."""
    theme = get_theme(request.theme)
    policy = cache_policy(refresh=request.refresh, offline=request.offline)
    if request.output is not None and request.output.suffix.lower() != ".pdf":
        raise typer.BadParameter(
            "the report is written as PDF: use a .pdf name", param_hint="--output"
        )
    today = date.today()
    period: Period | None = None
    if request.period is not None:
        try:
            period = theme.parse_period(request.period, today)
        except ValueError as exc:
            raise typer.BadParameter(str(exc), param_hint="--period") from None
    settings = load_settings()
    configure_logging(settings.log_level)
    options = ThemeReportOptions(
        period=period,
        paper=request.paper,
        basemap=request.basemap,
        lang=request.lang,
        author=settings.author,
        organization=settings.organization,
        tile_cache=settings.cache_dir / "tiles",
        today=today,
    )
    with open_theme_service(settings, policy=policy, quality=request.quality) as service:
        aoi = fetch(service)
        try:
            report = service.build(aoi, theme, options)
        except ValueError as exc:  # e.g. no clear scene in the year of a monthly composite
            raise typer.BadParameter(str(exc), param_hint="--period") from None
    pdf = request.output or theme_pdf_path(aoi.unit.slug, theme, request.lang)
    files = export_theme(report, pdf, png=request.png, json=request.json, csv=request.csv)
    log.success(
        "%s: %s report written (%d page(s), %d file(s))",
        aoi.label,
        theme.key,
        len(report.pages),
        len(files),
    )
    for line in _theme_summary(report, files):
        typer.echo(line)


def _theme_help(theme: Theme) -> str:
    product = text(theme.product, "en")
    source = f"{theme.source.publisher}, {theme.source.dataset}, {theme.source.edition}"
    period = f" Period (--period): {theme.period_help}" if theme.period_help else ""
    alias = THEME_ALIASES.get(theme.key)
    named = f" (alias: {alias})" if alias else ""
    return f"{product} from {source}: a map page and a summary page, JSON and CSV.{period}{named}"


def _theme_app(key: str) -> typer.Typer:
    """The ``report <key>`` group: municipality, state, region and legal-amazon."""
    app_ = typer.Typer(help=_theme_help(THEMES[key]), no_args_is_help=True)

    @app_.command("municipality")
    def municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
        uf: UfOption = None,
        period: PeriodOption = None,
        output: ThemePdfOption = None,
        png: PagesPngOption = True,
        json: ThemeJsonOption = True,
        csv: ThemeCsvOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a municipality by name or IBGE code (alias: municipio)."""
        request = ThemeRequest(
            key, period, output, png, json, csv, basemap, paper, lang, quality, refresh, offline
        )
        _run_theme(
            lambda service: service.aois.boundary(service.aois.municipality(query, uf)), request
        )

    @app_.command("state")
    def state(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
        period: PeriodOption = None,
        output: ThemePdfOption = None,
        png: PagesPngOption = True,
        json: ThemeJsonOption = True,
        csv: ThemeCsvOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a state (alias: estado)."""
        request = ThemeRequest(
            key, period, output, png, json, csv, basemap, paper, lang, quality, refresh, offline
        )
        _run_theme(lambda service: service.aois.boundary(service.aois.state(query)), request)

    @app_.command("region")
    def region(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[
            str, typer.Argument(help="Name (Sudeste), IBGE code (3) or acronym (SE).")
        ],
        period: PeriodOption = None,
        output: ThemePdfOption = None,
        png: PagesPngOption = True,
        json: ThemeJsonOption = True,
        csv: ThemeCsvOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a macro-region (alias: regiao)."""
        request = ThemeRequest(
            key, period, output, png, json, csv, basemap, paper, lang, quality, refresh, offline
        )
        _run_theme(lambda service: service.aois.boundary(service.aois.region(query)), request)

    @app_.command("legal-amazon")
    def legal_amazon(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        period: PeriodOption = None,
        output: ThemePdfOption = None,
        png: PagesPngOption = True,
        json: ThemeJsonOption = True,
        csv: ThemeCsvOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of the Legal Amazon, LC 124/2007 art. 2 (alias: amazonia-legal)."""
        request = ThemeRequest(
            key, period, output, png, json, csv, basemap, paper, lang, quality, refresh, offline
        )
        _run_theme(lambda service: service.aois.legal_amazon(), request)

    app_.command("municipio", hidden=True)(municipality)
    app_.command("estado", hidden=True)(state)
    app_.command("regiao", hidden=True)(region)
    app_.command("amazonia-legal", hidden=True)(legal_amazon)
    return app_


for _key, _theme in THEMES.items():
    _group = _theme_app(_key)
    _alias = THEME_ALIASES.get(_key)
    _named = f" (alias: {_alias})" if _alias else ""
    _short = f"{text(_theme.product, 'en')}, {_theme.source.publisher}{_named}."
    report_app.add_typer(_group, name=_key, short_help=_short)
    if _alias:
        report_app.add_typer(_group, name=_alias, hidden=True)


# ---------------------------------------------------------------------------
# geosuite report <vector theme>: soils, relief, vegetation, biomes, drainage
# ---------------------------------------------------------------------------

VectorPdfOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help=(
            "PDF to write; PNG, JSON, CSV and GeoPackage beside it "
            "(default: outputs/<unit>_<theme>.pdf)."
        ),
        dir_okay=False,
    ),
]
VectorJsonOption = Annotated[
    bool, typer.Option("--json/--no-json", help="Also write the measurements as JSON.")
]
VectorCsvOption = Annotated[
    bool,
    typer.Option(
        "--csv/--no-csv", help="Also write the area of each class (length per order) as CSV."
    ),
]
GpkgOption = Annotated[
    bool,
    typer.Option(
        "--gpkg/--no-gpkg", help="Also write the features cut to the unit as a GeoPackage."
    ),
]
NetworkOption = Annotated[
    DrainageNetwork | None,
    typer.Option(
        "--network",
        help=(
            "BHO network to read: 5k (courses draining 5 km2 or more) or 50k "
            "(50 km2 or more). Default: 5k up to 20,000 km2, 50k above."
        ),
    ),
]
VECTOR_ALIASES: dict[str, str] = {
    "soils": "solos",
    "geomorphology": "geomorfologia",
    "vegetation": "vegetacao",
    "biomes": "biomas",
    "hydrography": "hidrografia",
}
"""Portuguese names of the vector theme commands (hidden aliases); every theme has one."""


class VectorRequest(NamedTuple):
    """Options shared by the ``report <vector theme>`` commands."""

    theme: str
    output: Path | None
    png: bool
    json: bool
    csv: bool
    gpkg: bool
    basemap: Basemap
    paper: PaperSize
    lang: Language
    quality: MeshQuality
    refresh: bool
    offline: bool
    network: DrainageNetwork | None = None


def vector_pdf_path(slug: str, theme: VectorTheme | DrainageTheme, lang: Language) -> Path:
    """Return ``outputs/<slug>_<theme>.pdf`` (``_solos.pdf``, ``_soils.pdf``...)."""
    suffix = text(theme.file_suffix, "pt" if lang is Language.PT_BR else "en")
    return OUTPUT_DIR / f"{slug}_{suffix}.pdf"


def _vector_summary(report: VectorReport | DrainageReport, files: list[Path]) -> list[str]:
    unit = report.result.unit
    lines = [f"unit       {unit.label} ({unit.kind}, code {unit.code})"]
    if isinstance(report, DrainageReport):
        drainage = report.result
        source = report.theme.source(DrainageNetwork(drainage.network))
        chosen = "chosen by area" if report.options.network is None else "asked with --network"
        lines += [
            f"theme      {report.theme.key}: {source.publisher}, {source.dataset}, "
            f"{source.edition}",
            f"network    {drainage.network} ({chosen})",
            f"length     {drainage.length_km:,.1f} km, "
            f"density {drainage.density_km_per_km2:,.2f} km/km2",
            f"springs    {drainage.springs:,} ({drainage.springs_per_km2:,.3f} per km2)",
            f"stretches  {drainage.stretches:,}, highest Strahler order {drainage.max_order}",
        ]
        if drainage.rivers:
            river = drainage.rivers[0]
            lines.append(f"river      {river.name} ({river.length_km:,.1f} km)")
    else:
        result, theme = report.result, report.theme
        lines += [
            f"theme      {theme.key}: {theme.source.publisher}, {theme.source.dataset}, "
            f"{theme.source.edition}",
            f"covered    {result.mapped_area_ha:,.1f} of {result.region_area_ha:,.1f} ha "
            f"({result.mapped_share:.1%})",
            f"classes    {len(result.classes.rows)} ({result.features_read:,} feature(s) read)",
        ]
        dominant = result.dominant()
        if dominant is not None:
            lines.append(f"dominant   {dominant.label} ({dominant.area_ha:,.1f} ha)")
    lines += [f"{path.suffix.lstrip('.'):<10} {path}" for path in files]
    return lines


def _run_vector(fetch: Callable[[VectorThemeService], AOI], request: VectorRequest) -> None:
    """Shared body of the vector theme commands: fetch, read, measure, draw, export, print."""
    theme = get_vector_theme(request.theme)
    policy = cache_policy(refresh=request.refresh, offline=request.offline)
    if request.output is not None and request.output.suffix.lower() != ".pdf":
        raise typer.BadParameter(
            "the report is written as PDF: use a .pdf name", param_hint="--output"
        )
    settings = load_settings()
    configure_logging(settings.log_level)
    options = VectorReportOptions(
        paper=request.paper,
        basemap=request.basemap,
        lang=request.lang,
        author=settings.author,
        organization=settings.organization,
        tile_cache=settings.cache_dir / "tiles",
        today=date.today(),
        network=request.network,
    )
    with open_vector_service(settings, policy=policy, quality=request.quality) as service:
        aoi = fetch(service)
        report: VectorReport | DrainageReport = (
            service.build_drainage(aoi, theme, options)
            if isinstance(theme, DrainageTheme)
            else service.build(aoi, theme, options)
        )
    pdf = request.output or vector_pdf_path(aoi.unit.slug, theme, request.lang)
    files = export_vector_report(
        report, pdf, png=request.png, json=request.json, csv=request.csv, gpkg=request.gpkg
    )
    log.success(
        "%s: %s report written (%d page(s), %d file(s))",
        aoi.label,
        theme.key,
        len(report.pages),
        len(files),
    )
    for line in _vector_summary(report, files):
        typer.echo(line)


def _vector_help(theme: VectorTheme | DrainageTheme) -> str:
    product = text(theme.product, "en")
    if isinstance(theme, DrainageTheme):
        source = theme.source(DrainageNetwork.FINE)
        origin = f"{source.publisher}, {source.dataset} (5k or 50k)"
        extras = "CSV of length per Strahler order and a GeoPackage of stretches and springs"
    else:
        origin = f"{theme.source.publisher}, {theme.source.dataset}, {theme.source.edition}"
        extras = "CSV of area per class and a GeoPackage of the classes cut to the unit"
    alias = VECTOR_ALIASES[theme.key]
    return (
        f"{product} from {origin}: a map page and a summary page, JSON, {extras} (alias: {alias})."
    )


def _vector_app(key: str) -> typer.Typer:
    """The ``report <key>`` group of a polygon theme: municipality and state."""
    app_ = typer.Typer(help=_vector_help(VECTOR_THEMES[key]), no_args_is_help=True)

    @app_.command("municipality")
    def municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
        uf: UfOption = None,
        output: VectorPdfOption = None,
        png: PagesPngOption = True,
        json: VectorJsonOption = True,
        csv: VectorCsvOption = True,
        gpkg: GpkgOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a municipality by name or IBGE code (alias: municipio)."""
        request = VectorRequest(
            key, output, png, json, csv, gpkg, basemap, paper, lang, quality, refresh, offline
        )
        _run_vector(
            lambda service: service.aois.boundary(service.aois.municipality(query, uf)), request
        )

    @app_.command("state")
    def state(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
        output: VectorPdfOption = None,
        png: PagesPngOption = True,
        json: VectorJsonOption = True,
        csv: VectorCsvOption = True,
        gpkg: GpkgOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a state; the first run downloads thousands of features (alias: estado)."""
        request = VectorRequest(
            key, output, png, json, csv, gpkg, basemap, paper, lang, quality, refresh, offline
        )
        _run_vector(lambda service: service.aois.boundary(service.aois.state(query)), request)

    app_.command("municipio", hidden=True)(municipality)
    app_.command("estado", hidden=True)(state)
    return app_


def _hydrography_app(key: str) -> typer.Typer:
    """The ``report <key>`` group of the drainage network: municipality and state."""
    app_ = typer.Typer(help=_vector_help(VECTOR_THEMES[key]), no_args_is_help=True)

    @app_.command("municipality")
    def municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Name ('Juiz de Fora') or 7-digit IBGE code.")],
        uf: UfOption = None,
        network: NetworkOption = None,
        output: VectorPdfOption = None,
        png: PagesPngOption = True,
        json: VectorJsonOption = True,
        csv: VectorCsvOption = True,
        gpkg: GpkgOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a municipality by name or IBGE code (alias: municipio)."""
        request = VectorRequest(
            key,
            output,
            png,
            json,
            csv,
            gpkg,
            basemap,
            paper,
            lang,
            quality,
            refresh,
            offline,
            network,
        )
        _run_vector(
            lambda service: service.aois.boundary(service.aois.municipality(query, uf)), request
        )

    @app_.command("state")
    def state(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
        query: Annotated[str, typer.Argument(help="Acronym (MG), IBGE code (31) or name.")],
        network: NetworkOption = None,
        output: VectorPdfOption = None,
        png: PagesPngOption = True,
        json: VectorJsonOption = True,
        csv: VectorCsvOption = True,
        gpkg: GpkgOption = True,
        basemap: BasemapOption = Basemap.ESRI,
        paper: PaperOption = PaperSize.A3,
        lang: LangOption = Language.PT_BR,
        quality: QualityOption = MeshQuality.MAXIMA,
        refresh: RefreshOption = False,
        offline: OfflineOption = False,
    ) -> None:
        """Report of a state; the first run downloads thousands of stretches (alias: estado)."""
        request = VectorRequest(
            key,
            output,
            png,
            json,
            csv,
            gpkg,
            basemap,
            paper,
            lang,
            quality,
            refresh,
            offline,
            network,
        )
        _run_vector(lambda service: service.aois.boundary(service.aois.state(query)), request)

    app_.command("municipio", hidden=True)(municipality)
    app_.command("estado", hidden=True)(state)
    return app_


for _key, _vector in VECTOR_THEMES.items():
    _group = _hydrography_app(_key) if isinstance(_vector, DrainageTheme) else _vector_app(_key)
    _alias = VECTOR_ALIASES[_key]
    _publisher = (
        _vector.source(DrainageNetwork.FINE).publisher
        if isinstance(_vector, DrainageTheme)
        else _vector.source.publisher
    )
    _short = f"{text(_vector.product, 'en')}, {_publisher} (alias: {_alias})."
    report_app.add_typer(_group, name=_key, short_help=_short)
    report_app.add_typer(_group, name=_alias, hidden=True)


# ---------------------------------------------------------------------------
# geosuite report car: one property from its code, the dossier of a municipality
# ---------------------------------------------------------------------------

car_app = typer.Typer(
    help=(
        "CAR (Cadastro Ambiental Rural): the characterization of a property from its code "
        "and the dossier of a municipality, from the SICAR web services."
    ),
    no_args_is_help=True,
)
report_app.add_typer(car_app, name="car")


class PerimeterSource(StrEnum):
    """Where the CAR perimeters are read from (``--source``)."""

    WFS = "wfs"
    PARQUET = "parquet"


CarPdfOption = Annotated[
    Path | None,
    typer.Option(
        "--output",
        "-o",
        help=(
            "PDF to write; PNG, JSON, CSV and GeoPackage beside it "
            "(default: outputs/<unit>_car_imovel.pdf or _car_municipio.pdf)."
        ),
        dir_okay=False,
    ),
]
SourceOption = Annotated[
    PerimeterSource,
    typer.Option(
        "--source",
        help=(
            "Perimeters from the SICAR GeoServer (wfs, default) or from the GeoParquet copy "
            "on Source Cooperative (parquet, needs the 'parquet' extra; flagged in the stamp)."
        ),
    ),
]
ZipOption = Annotated[
    Path | None,
    typer.Option(
        "--zip",
        help=(
            "Zip of the property downloaded from the SICAR public consultation (or its "
            "unzipped folder): perimeter and themes are read from it, offline."
        ),
        exists=True,
    ),
]
CarJsonOption = Annotated[
    bool, typer.Option("--json/--no-json", help="Also write the measurements as JSON.")
]
CarCsvOption = Annotated[
    bool,
    typer.Option(
        "--csv/--no-csv",
        help="Also write a CSV: the table of areas, or one row per property of a dossier.",
    ),
]
CarGpkgOption = Annotated[
    bool,
    typer.Option(
        "--gpkg/--no-gpkg", help="Also write the perimeters (and themes) as a GeoPackage."
    ),
]


class CarRequest(NamedTuple):
    """Options shared by the ``report car`` commands."""

    output: Path | None
    png: bool
    json: bool
    csv: bool
    gpkg: bool
    basemap: Basemap
    paper: PaperSize
    lang: Language
    refresh: bool
    offline: bool
    source: PerimeterSource = PerimeterSource.WFS
    archive: Path | None = None
    quality: MeshQuality = MeshQuality.MAXIMA


def _property_summary(report: PropertyReport) -> list[str]:
    result = report.result
    registry = result.registry
    reserve = result.legal_reserve
    status = registry.status.value if registry.status else "?"
    kind = registry.kind.value if registry.kind else "?"
    modules = f", {registry.fiscal_modules:,.2f} fiscal modules" if registry.fiscal_modules else ""
    declared = (
        f" (declared {registry.declared_area_ha:,.4f} ha)"
        if registry.declared_area_ha is not None
        else ""
    )
    areas = {row.key.value: row for row in result.areas}
    return [
        f"unit       {result.unit.car_code} (rural_property, {registry.municipality or '?'}"
        f"/{result.unit.uf.value})",
        f"registry   status {status}, type {kind}{modules}; source {registry.source.value}",
        f"area       {result.area_ha:,.4f} ha in {result.crs}{declared}",
        f"cover      native vegetation {areas['native_vegetation'].area_ha:,.4f} ha "
        f"({areas['native_vegetation'].share:.1%}), consolidated "
        f"{areas['consolidated'].area_ha:,.4f} ha",
        f"app        {areas['app'].area_ha:,.4f} ha; legal reserve "
        f"{areas['legal_reserve'].area_ha:,.4f} ha",
        f"reserve    required {reserve.required_ha:,.4f} ha ({reserve.effective_fraction:.2%}), "
        f"balance {reserve.balance_ha:+,.4f} ha ({reserve.status.value})",
    ]


def _dossier_summary(report: DossierReport) -> list[str]:
    result = report.result
    statuses = ", ".join(f"{row.key or '?'} {row.count:,}" for row in result.by_status)
    return [
        f"unit       {result.unit.label} (municipality, code {result.unit.geocode})",
        f"source     {result.source.value}: {report.result.provenance[-1].citation()}",
        f"registry   {result.count:,} propert(ies), declared {result.declared_area_ha:,.1f} ha",
        f"status     {statuses or 'none'}",
        f"active     cover {result.active_covered_share:.1%} of the municipality, "
        f"overlap {result.active_overlap_ha:,.1f} ha",
    ]


def _run_car(
    build: Callable[[CarReportService, CarReportOptions], PropertyReport | DossierReport],
    request: CarRequest,
) -> None:
    """Shared body of the ``report car`` commands: read, measure, draw, export, print."""
    policy = cache_policy(refresh=request.refresh, offline=request.offline)
    if request.output is not None and request.output.suffix.lower() != ".pdf":
        raise typer.BadParameter(
            "the report is written as PDF: use a .pdf name", param_hint="--output"
        )
    settings = load_settings()
    configure_logging(settings.log_level)
    options = CarReportOptions(
        paper=request.paper,
        basemap=request.basemap,
        lang=request.lang,
        author=settings.author,
        organization=settings.organization,
        tile_cache=settings.cache_dir / "tiles",
        today=date.today(),
    )
    with open_car_service(
        settings,
        policy=policy,
        quality=request.quality,
        source=CarSource(request.source.value),
        archive=request.archive,
    ) as service:
        report = build(service, options)
    kind = "property" if isinstance(report, PropertyReport) else "municipality"
    pdf = request.output or car_pdf_path(kind, report.aoi.unit.slug, request.lang)
    files = export_car_report(
        report, pdf, png=request.png, json=request.json, csv=request.csv, gpkg=request.gpkg
    )
    log.success(
        "%s: CAR %s report written (%d page(s), %d file(s))",
        report.aoi.label,
        kind,
        len(report.pages),
        len(files),
    )
    lines = (
        _property_summary(report)
        if isinstance(report, PropertyReport)
        else _dossier_summary(report)
    )
    for line in [*lines, *(f"{path.suffix.lstrip('.'):<10} {path}" for path in files)]:
        typer.echo(line)


@car_app.command("property")
def car_property(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    code: Annotated[
        str, typer.Argument(help="CAR code: UF-GEOCODE-HASH (MG-3121605-0C5F...38E2).")
    ],
    source: SourceOption = PerimeterSource.WFS,
    archive: ZipOption = None,
    output: CarPdfOption = None,
    png: PagesPngOption = True,
    json: CarJsonOption = True,
    csv: CarCsvOption = True,
    gpkg: CarGpkgOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """Characterize a property from its CAR code: map, areas, RL balance (alias: imovel)."""
    unit = car_unit(code)
    request = CarRequest(
        output, png, json, csv, gpkg, basemap, paper, lang, refresh, offline, source, archive
    )
    _run_car(lambda service, options: service.build_property(unit.car_code, options), request)


@car_app.command("municipality")
def car_municipality(  # noqa: PLR0913, PLR0917 - one parameter per CLI option
    query: Annotated[str, typer.Argument(help="Name ('Buritizeiro') or 7-digit IBGE code.")],
    uf: UfOption = None,
    source: SourceOption = PerimeterSource.WFS,
    output: CarPdfOption = None,
    png: PagesPngOption = True,
    json: CarJsonOption = True,
    csv: CarCsvOption = True,
    gpkg: CarGpkgOption = True,
    basemap: BasemapOption = Basemap.ESRI,
    paper: PaperOption = PaperSize.A3,
    lang: LangOption = Language.PT_BR,
    quality: QualityOption = MeshQuality.MAXIMA,
    refresh: RefreshOption = False,
    offline: OfflineOption = False,
) -> None:
    """CAR dossier of a municipality: registrations by status and size (alias: municipio)."""
    request = CarRequest(
        output,
        png,
        json,
        csv,
        gpkg,
        basemap,
        paper,
        lang,
        refresh,
        offline,
        source,
        None,
        quality,
    )

    def build(service: CarReportService, options: CarReportOptions) -> DossierReport:
        aoi = service.aois.boundary(service.aois.municipality(query, uf))
        return service.build_municipality(aoi, options)

    _run_car(build, request)


car_app.command("imovel", hidden=True)(car_property)
car_app.command("municipio", hidden=True)(car_municipality)


def run(argv: Sequence[str] | None = None) -> None:
    """Console entry point: run the CLI and map domain errors to exit codes.

    Args:
        argv: Arguments without the program name; ``None`` reads ``sys.argv``.

    Raises:
        SystemExit: Always, with 0 on success or the error's exit code.
    """
    configure_logging("INFO")
    try:
        app(args=None if argv is None else list(argv), prog_name="geosuite")
    except GeoSuiteError as exc:
        log.error("%s", exc)
        raise SystemExit(exc.exit_code) from None
