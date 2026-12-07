"""Turn Earth Engine exceptions into ``geosuite`` exceptions with an actionable message.

``ee`` raises one exception class, ``ee.EEException``, for everything from a
typo in an asset ID to an exhausted quota; the message is the only clue. The
classification below keys on the stable phrases of those messages.
"""

from __future__ import annotations

from typing import Final

from geosuite.exceptions import ConfigurationError, EarthEngineError, QuotaExceededError

TOO_LARGE_PHRASES: Final = (
    "computation timed out",
    "user memory limit exceeded",
    "too many pixels",
    "request payload size exceeds",
    "aggregation limit",
)
"""The request asked for too much at once: a smaller region or fewer years will work."""

QUOTA_PHRASES: Final = (
    "quota",
    "too many concurrent",
    "rate limit",
    "too many requests",
    "resource exhausted",
)

AUTH_PHRASES: Final = (
    "earthengine authenticate",
    "not signed up",
    "not registered",
    "credentials",
    "permission",
    "caller does not have",
    "project",
    "unauthenticated",
    "invalid_grant",
)

AUTH_HINT: Final = (
    "log in with `earthengine authenticate`, and check that GEOSUITE_EE_PROJECT names a "
    "Google Cloud project registered for Earth Engine"
)


class RequestTooLargeError(EarthEngineError):
    """Earth Engine gave up on a request; splitting it in smaller pieces may succeed."""


def _message(exc: BaseException) -> str:
    return " ".join(str(exc).split()) or type(exc).__name__


def translate(exc: BaseException, action: str) -> EarthEngineError:
    """Classify an exception raised while ``action`` was running on Earth Engine.

    Args:
        exc: What ``ee`` (or its HTTP layer) raised.
        action: What was being done, e.g. ``"class areas of Juiz de Fora/MG"``.

    Returns:
        :class:`RequestTooLargeError` (time-outs and memory limits),
        :class:`~geosuite.exceptions.QuotaExceededError` or a plain
        :class:`~geosuite.exceptions.EarthEngineError`.

    Examples:
        >>> type(translate(RuntimeError("Computation timed out."), "areas")).__name__
        'RequestTooLargeError'
        >>> str(translate(RuntimeError("Quota exceeded"), "areas"))
        'Earth Engine quota exceeded while computing areas: Quota exceeded'
    """
    message = _message(exc)
    lowered = message.lower()
    if any(phrase in lowered for phrase in TOO_LARGE_PHRASES):
        return RequestTooLargeError(f"Earth Engine could not finish {action}: {message}")
    if any(phrase in lowered for phrase in QUOTA_PHRASES):
        return QuotaExceededError(
            f"Earth Engine quota exceeded while computing {action}: {message}"
        )
    return EarthEngineError(f"Earth Engine failed on {action}: {message}")


def translate_initialization(exc: BaseException, project: str | None) -> Exception:
    """Classify a failure of ``ee.Initialize``: credentials and project problems are configuration.

    Returns:
        :class:`~geosuite.exceptions.ConfigurationError` for authentication and
        project problems, otherwise what :func:`translate` returns.
    """
    message = _message(exc)
    if any(phrase in message.lower() for phrase in AUTH_PHRASES):
        target = f"project {project!r}" if project else "the default project"
        return ConfigurationError(
            f"Earth Engine refused to start with {target}: {message}. To fix it, {AUTH_HINT}"
        )
    return translate(exc, "the session start")
