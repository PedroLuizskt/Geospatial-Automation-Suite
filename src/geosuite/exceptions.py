"""Exception hierarchy for ``geosuite``.

Every error raised on purpose by the package derives from :class:`GeoSuiteError`,
so callers can catch one base class. Each class carries an ``exit_code`` used by
the command-line interface; the values follow the BSD ``sysexits`` convention
where one applies.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar


class GeoSuiteError(Exception):
    """Base class for every error raised by ``geosuite``."""

    exit_code: ClassVar[int] = 1


class ConfigurationError(GeoSuiteError):
    """Settings are missing or invalid (environment variables, ``.env`` file)."""

    exit_code: ClassVar[int] = 78  # EX_CONFIG


class GeometryError(GeoSuiteError, ValueError):
    """A geometry is empty, of the wrong type, or cannot be repaired.

    Also a ``ValueError``, so Pydantic models report it as a validation error.
    """

    exit_code: ClassVar[int] = 65  # EX_DATAERR


class CRSError(GeoSuiteError, ValueError):
    """A coordinate reference system is invalid or unsuitable for the operation.

    Also a ``ValueError``, so Pydantic models report it as a validation error.
    """

    exit_code: ClassVar[int] = 65  # EX_DATAERR


class LegalRuleError(GeoSuiteError, ValueError):
    """Inputs to a legal rule (e.g. Legal Reserve percentages) are inconsistent."""

    exit_code: ClassVar[int] = 65  # EX_DATAERR


class AOIError(GeoSuiteError):
    """Base class for problems resolving an area of interest."""

    exit_code: ClassVar[int] = 66  # EX_NOINPUT


class AOINotFoundError(AOIError):
    """No territorial unit matches the query."""


class AmbiguousAOIError(AOIError):
    """More than one territorial unit matches the query.

    Attributes:
        query: The text the user searched for.
        candidates: Human-readable labels of every match, e.g. ``"Bom Jesus/RS"``.
    """

    def __init__(self, query: str, candidates: Sequence[str]) -> None:
        """Build the message that lists every candidate.

        Args:
            query: The text the user searched for.
            candidates: Labels of the units that matched it.
        """
        self.query = query
        self.candidates = tuple(candidates)
        listed = ", ".join(self.candidates)
        super().__init__(
            f"{query!r} matches {len(self.candidates)} territorial units: {listed}. "
            "Pass the state (UF) or the IBGE code to disambiguate."
        )


class DataSourceError(GeoSuiteError):
    """An external data source (HTTP API, WFS, Earth Engine) failed or answered badly."""

    exit_code: ClassVar[int] = 69  # EX_UNAVAILABLE


class EarthEngineError(DataSourceError):
    """Google Earth Engine rejected a request or could not be initialized."""


class QuotaExceededError(EarthEngineError):
    """The Earth Engine project ran out of quota for the current period."""

    exit_code: ClassVar[int] = 75  # EX_TEMPFAIL


class ExportError(GeoSuiteError):
    """A result could not be written to the requested file (path, format or permission)."""

    exit_code: ClassVar[int] = 73  # EX_CANTCREAT
