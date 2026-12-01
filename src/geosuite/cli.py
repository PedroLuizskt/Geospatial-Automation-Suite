"""Command-line interface for ``geosuite``.

The ``geosuite`` console script calls :func:`run`, which turns every
:class:`~geosuite.exceptions.GeoSuiteError` into an ``[ERRO]`` line and the
exception's exit code instead of a traceback. Analysis commands (``aoi``,
``report``, ``dossier``, ``cache`` and ``doctor``) are added in later phases.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from collections.abc import Sequence
from typing import Annotated, NamedTuple

import pyproj
import typer
from pyproj.database import get_database_metadata

from geosuite import __version__
from geosuite.config import load_settings
from geosuite.exceptions import GeoSuiteError
from geosuite.log import configure_logging, get_logger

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


@app.command()
def info() -> None:
    """Show the runtime environment, the settings in effect and the installed extras."""
    settings = load_settings()
    typer.echo(f"geosuite   {__version__}")
    typer.echo(f"python     {platform.python_version()} ({sys.executable})")
    typer.echo(f"platform   {platform.platform()}")
    typer.echo(f"proj       {proj_status()}")
    typer.echo(f"ee project {settings.ee_project or '(not set: GEOSUITE_EE_PROJECT)'}")
    typer.echo(f"cache dir  {settings.cache_dir}")
    typer.echo(f"log level  {settings.log_level}")
    for extra in OPTIONAL_EXTRAS:
        typer.echo(f"extra[{extra.extra}]  {extra.distribution}: {extra_status(extra)}")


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
