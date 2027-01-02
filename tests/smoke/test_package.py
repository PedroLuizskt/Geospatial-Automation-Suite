"""Smoke tests: the package installs, reports its version and exposes the CLI."""

from __future__ import annotations

import faulthandler
import logging
import re
import runpy
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from packaging.version import Version
from typer.testing import CliRunner

import geosuite
from geosuite import cli

runner = CliRunner()
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


@pytest.fixture(autouse=True)
def _restore_logging_and_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[None]:
    for name in (
        "GEOSUITE_EE_PROJECT",
        "GEOSUITE_CACHE_DIR",
        "GEOSUITE_CACHE_TTL_DAYS",
        "GEOSUITE_HTTP_TIMEOUT",
        "GEOSUITE_HTTP_RETRIES",
        "GEOSUITE_LOG_LEVEL",
        "GEOSUITE_AUTHOR",
        "GEOSUITE_ORGANIZATION",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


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


def test_cli_help_lists_the_commands() -> None:
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    assert "info" in result.stdout
    assert "aoi" in result.stdout
    assert "report" in result.stdout
    # CI forces colors (FORCE_COLOR=1): every line of the help then starts with an ANSI code
    lines = ANSI.sub("", result.stdout).splitlines()
    commands = [line.split()[1] for line in lines if line.startswith("│ ")]
    assert {"info", "aoi", "report", "dossier", "cache", "doctor"} <= set(commands)
    assert "relatorio" not in commands  # Portuguese aliases work but stay out of the list
    assert "dossie" not in commands


def test_cli_without_arguments_shows_help() -> None:
    result = runner.invoke(cli.app, [])
    assert "Usage" in result.stdout


def test_cli_info_reports_environment_and_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "my-gcp-project")
    result = runner.invoke(cli.app, ["info"])
    assert result.exit_code == 0
    assert f"geosuite   {geosuite.__version__}" in result.stdout
    assert "ee project my-gcp-project" in result.stdout
    assert "log level  INFO" in result.stdout
    assert "extra[ee]" in result.stdout
    assert "proj       " in result.stdout
    assert "EPSG v" in result.stdout
    assert "gdal       " in result.stdout
    assert "(pyogrio " in result.stdout
    assert "cache ttl  30 days" in result.stdout
    assert "http       timeout 30 s, 3 retries" in result.stdout


def test_cli_info_reports_a_cache_that_never_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEOSUITE_CACHE_TTL_DAYS", "0")
    result = runner.invoke(cli.app, ["info"])
    assert "cache ttl  never expires" in result.stdout


def test_cli_info_without_project_shows_how_to_set_it() -> None:
    result = runner.invoke(cli.app, ["info"])
    assert "(not set: GEOSUITE_EE_PROJECT)" in result.stdout
    assert "author     (not set: GEOSUITE_AUTHOR)" in result.stdout
    assert "org        (not set: GEOSUITE_ORGANIZATION)" in result.stdout


def test_cli_info_shows_the_stamp_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEOSUITE_AUTHOR", "Pedro Luiz")
    monkeypatch.setenv("GEOSUITE_ORGANIZATION", "geosuite portfolio")
    result = runner.invoke(cli.app, ["info"])
    assert "author     Pedro Luiz" in result.stdout
    assert "org        geosuite portfolio" in result.stdout


def test_run_turns_domain_errors_into_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GEOSUITE_LOG_LEVEL", "verbose")
    with pytest.raises(SystemExit) as excinfo:
        cli.run(["info"])
    assert excinfo.value.code == 78
    assert "[ERRO]  Invalid configuration: GEOSUITE_LOG_LEVEL" in capsys.readouterr().err


def test_run_succeeds_with_exit_code_zero() -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.run(["--version"])
    assert excinfo.value.code == 0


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


def test_run_turns_on_the_fault_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(faulthandler, "is_enabled", lambda: False)
    monkeypatch.setattr(faulthandler, "enable", lambda: calls.append("enable"))
    cli.report_native_crashes()
    assert calls == ["enable"]


def test_fault_handler_left_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_descriptor() -> None:
        raise RuntimeError("sys.stderr is None")

    monkeypatch.setattr(faulthandler, "is_enabled", lambda: False)
    monkeypatch.setattr(faulthandler, "enable", no_descriptor)
    cli.report_native_crashes()  # a console without stderr still runs the CLI
    monkeypatch.setattr(faulthandler, "is_enabled", lambda: True)
    monkeypatch.setattr(faulthandler, "enable", lambda: pytest.fail("enabled twice"))
    cli.report_native_crashes()  # pytest already turned it on
