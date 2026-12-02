"""Command-line interface for ``geosuite``.

The ``geosuite`` console script calls :func:`run`, which turns every
:class:`~geosuite.exceptions.GeoSuiteError` into an ``[ERRO]`` line and the
exception's exit code instead of a traceback.

Commands:
    info  Runtime environment, settings in effect and optional extras.
    aoi   Resolve a region, state, municipality or the Legal Amazon and fetch
          its official IBGE boundary (``geosuite aoi municipality --help``).

Data (summaries) goes to stdout and log lines ([INFO], [OK], [AVISO], [ERRO])
to stderr, so ``geosuite aoi ... > summary.txt`` keeps only the data.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from collections.abc import Callable, Sequence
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
from geosuite.exceptions import ExportError, GeoSuiteError
from geosuite.log import configure_logging, get_logger
from geosuite.ports import CachePolicy
from geosuite.reporting.exporters import vector_driver, write_aois
from geosuite.workflows.aoi import AOIService, open_aoi_service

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
    typer.echo(f"cache dir  {settings.cache_dir}")
    ttl = f"{settings.cache_ttl_days:g} days" if settings.cache_ttl else "never expires"
    typer.echo(f"cache ttl  {ttl}")
    typer.echo(f"http       timeout {settings.http_timeout:g} s, {settings.http_retries} retries")
    typer.echo(f"log level  {settings.log_level}")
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
        help="Also write the boundary to a file: .gpkg, .geojson, .fgb or .shp.",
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
