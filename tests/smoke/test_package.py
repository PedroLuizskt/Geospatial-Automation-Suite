"""Smoke tests: the package installs, reports its version and exposes the CLI."""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest
from packaging.version import Version
from typer.testing import CliRunner

import geosuite
from geosuite import cli

runner = CliRunner()


def test_version_is_valid_pep440() -> None:
    assert Version(geosuite.__version__) >= Version("2.0.0.dev0")


def test_package_ships_type_marker() -> None:
    package_dir = Path(geosuite.__file__).parent
    assert (package_dir / "py.typed").is_file()


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_cli_version_flag(flag: str) -> None:
    result = runner.invoke(cli.app, [flag])
    assert result.exit_code == 0
    assert result.stdout.strip() == f"geosuite {geosuite.__version__}"


def test_cli_help_lists_info_command() -> None:
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    assert "info" in result.stdout


def test_cli_without_arguments_shows_help() -> None:
    result = runner.invoke(cli.app, [])
    assert "Usage" in result.stdout


def test_cli_info_reports_environment() -> None:
    result = runner.invoke(cli.app, ["info"])
    assert result.exit_code == 0
    assert f"geosuite   {geosuite.__version__}" in result.stdout
    assert "extra[ee]" in result.stdout


def test_extra_status_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: object())
    assert cli.extra_status(cli.OPTIONAL_EXTRAS[0]) == "installed"


def test_extra_status_missing_gives_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda _name: None)
    assert cli.extra_status(cli.OPTIONAL_EXTRAS[0]) == 'missing (pip install -e ".[ee]")'


def test_python_dash_m_entry_point(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["geosuite", "--version"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("geosuite", run_name="__main__")
    assert excinfo.value.code == 0
