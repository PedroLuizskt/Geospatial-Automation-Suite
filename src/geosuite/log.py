"""Logging with the project's plain-text markers: [INFO], [OK], [AVISO] and [ERRO].

The library never configures the root logger. Modules get a logger with
:func:`get_logger`, and applications (the CLI, notebooks, scripts) opt in to
console output with :func:`configure_logging`.

Example:
    >>> from geosuite.log import configure_logging, get_logger
    >>> logger = configure_logging("INFO")
    >>> log = get_logger(__name__)
    >>> log.success("Malha municipal carregada: %s", "Juiz de Fora/MG")
"""

from __future__ import annotations

import logging
import sys
from collections.abc import MutableMapping
from typing import Any, Literal, TextIO

ROOT_LOGGER_NAME = "geosuite"

SUCCESS = 25
"""Level between INFO (20) and WARNING (30) for completed steps, shown as [OK]."""

logging.addLevelName(SUCCESS, "SUCCESS")

LogLevel = Literal["DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]

_MARKERS: dict[int, str] = {
    logging.DEBUG: "[DEBUG]",
    logging.INFO: "[INFO]",
    SUCCESS: "[OK]",
    logging.WARNING: "[AVISO]",
    logging.ERROR: "[ERRO]",
    logging.CRITICAL: "[ERRO]",
}

_HANDLER_NAME = "geosuite-console"


def marker_for(levelno: int) -> str:
    """Return the marker of the highest standard level not above ``levelno``.

    Args:
        levelno: Numeric logging level of a record.

    Returns:
        One of ``[DEBUG]``, ``[INFO]``, ``[OK]``, ``[AVISO]`` or ``[ERRO]``.
    """
    eligible = [level for level in _MARKERS if level <= levelno]
    return _MARKERS[max(eligible)] if eligible else _MARKERS[logging.DEBUG]


class MarkerFormatter(logging.Formatter):
    """Format records as ``[MARKER] message``, optionally with time and logger name."""

    def __init__(self, *, verbose: bool = False) -> None:
        """Create the formatter.

        Args:
            verbose: Prefix each line with the time and the logger name.
        """
        super().__init__(datefmt="%Y-%m-%d %H:%M:%S")
        self.verbose = verbose

    def format(self, record: logging.LogRecord) -> str:
        """Render one record; exceptions are appended as a traceback."""
        message = f"{marker_for(record.levelno):<7} {record.getMessage()}"
        if self.verbose:
            message = f"{self.formatTime(record, self.datefmt)} {record.name}: {message}"
        if record.exc_info:
            message = f"{message}\n{self.formatException(record.exc_info)}"
        return message


class GeoSuiteLogger(logging.LoggerAdapter[logging.Logger]):
    """Logger adapter that adds :meth:`success` without replacing the logger class."""

    def success(self, msg: object, *args: object, **kwargs: Any) -> None:
        """Log a completed step at the SUCCESS level (rendered as ``[OK]``)."""
        self.log(SUCCESS, msg, *args, **kwargs)

    def process(
        self, msg: Any, kwargs: MutableMapping[str, Any]
    ) -> tuple[Any, MutableMapping[str, Any]]:
        """Pass messages through unchanged (no extra context is injected)."""
        return msg, kwargs


def get_logger(name: str) -> GeoSuiteLogger:
    """Return a logger under the ``geosuite`` namespace.

    Args:
        name: Usually ``__name__``. Names outside ``geosuite`` are nested under it.

    Returns:
        A :class:`GeoSuiteLogger` wrapping the standard library logger.
    """
    if name != ROOT_LOGGER_NAME and not name.startswith(f"{ROOT_LOGGER_NAME}."):
        name = f"{ROOT_LOGGER_NAME}.{name}"
    return GeoSuiteLogger(logging.getLogger(name), {})


def configure_logging(
    level: LogLevel | int = "INFO",
    *,
    stream: TextIO | None = None,
    verbose: bool = False,
) -> logging.Logger:
    """Send ``geosuite`` log records to a console stream with the marker format.

    Calling it again replaces the previous console handler instead of adding a
    second one, so repeated calls (notebooks, tests) never duplicate lines.

    Args:
        level: Minimum level shown, by name or number.
        stream: Output stream; defaults to ``sys.stderr``.
        verbose: Prefix lines with the timestamp and the logger name.

    Returns:
        The configured ``geosuite`` logger.
    """
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    for handler in list(logger.handlers):
        if handler.get_name() == _HANDLER_NAME:
            logger.removeHandler(handler)
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(MarkerFormatter(verbose=verbose))
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger
