"""Command-line interface for ``geosuite``.

Phase 1 ships the entry point with ``--version`` and ``info``. The analysis
commands (``aoi``, ``report``, ``dossier``, ``cache`` and ``doctor``) are added
in later phases of the roadmap.
"""

from __future__ import annotations

import importlib.util
import platform
import sys
from typing import Annotated, NamedTuple

import typer

from geosuite import __version__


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


@app.command()
def info() -> None:
    """Show the runtime environment and which optional extras are installed."""
    typer.echo(f"geosuite   {__version__}")
    typer.echo(f"python     {platform.python_version()} ({sys.executable})")
    typer.echo(f"platform   {platform.platform()}")
    for extra in OPTIONAL_EXTRAS:
        typer.echo(f"extra[{extra.extra}]  {extra.distribution}: {extra_status(extra)}")
