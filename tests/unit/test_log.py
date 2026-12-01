from __future__ import annotations

import io
import logging
from collections.abc import Iterator

import pytest

from geosuite import log


@pytest.fixture(autouse=True)
def _reset_geosuite_logger() -> Iterator[None]:
    logger = logging.getLogger(log.ROOT_LOGGER_NAME)
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


@pytest.mark.parametrize(
    ("levelno", "marker"),
    [
        (logging.DEBUG, "[DEBUG]"),
        (logging.INFO, "[INFO]"),
        (log.SUCCESS, "[OK]"),
        (logging.WARNING, "[AVISO]"),
        (logging.ERROR, "[ERRO]"),
        (logging.CRITICAL, "[ERRO]"),
        (logging.INFO + 2, "[INFO]"),
        (1, "[DEBUG]"),
    ],
)
def test_marker_for_each_level(levelno: int, marker: str) -> None:
    assert log.marker_for(levelno) == marker


def test_configured_logger_writes_markers_and_filters_by_level() -> None:
    stream = io.StringIO()
    log.configure_logging("SUCCESS", stream=stream)
    logger = log.get_logger("geosuite.core.test")
    logger.info("hidden")
    logger.success("Malha carregada: %s", "Juiz de Fora/MG")
    logger.warning("Camada vazia")
    logger.error("Falhou")
    assert stream.getvalue().splitlines() == [
        "[OK]    Malha carregada: Juiz de Fora/MG",
        "[AVISO] Camada vazia",
        "[ERRO]  Falhou",
    ]


def test_configure_logging_twice_does_not_duplicate_lines() -> None:
    stream = io.StringIO()
    log.configure_logging("INFO", stream=stream)
    log.configure_logging("INFO", stream=stream)
    log.get_logger("geosuite").info("once")
    assert stream.getvalue() == "[INFO]  once\n"


def test_verbose_format_has_time_and_logger_name_and_traceback() -> None:
    stream = io.StringIO()
    log.configure_logging(logging.DEBUG, stream=stream, verbose=True)
    logger = log.get_logger("adapters.ibge")
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("request failed")
    output = stream.getvalue()
    assert "geosuite.adapters.ibge: [ERRO]  request failed" in output
    assert "Traceback" in output
    assert "ValueError: boom" in output


def test_get_logger_nests_foreign_names_under_geosuite() -> None:
    assert log.get_logger("my_script").logger.name == "geosuite.my_script"
    assert log.get_logger("geosuite").logger.name == "geosuite"
    assert log.get_logger("geosuite.cli").logger.name == "geosuite.cli"


def test_library_is_silent_until_configured(capsys: pytest.CaptureFixture[str]) -> None:
    logger = logging.getLogger(log.ROOT_LOGGER_NAME)
    logger.handlers[:] = [logging.NullHandler()]  # the state right after `import geosuite`
    logger.propagate = True
    log.get_logger("geosuite.silent").warning("nobody should see this")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "nobody should see this" not in captured.err
