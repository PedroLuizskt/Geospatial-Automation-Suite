from __future__ import annotations

import pytest

from geosuite.adapters.earthengine.errors import (
    AUTH_HINT,
    RequestTooLargeError,
    translate,
    translate_initialization,
)
from geosuite.exceptions import ConfigurationError, EarthEngineError, QuotaExceededError


@pytest.mark.parametrize(
    "message",
    [
        "Computation timed out.",
        "User memory limit exceeded.",
        "Too many pixels in the region. Found 1e10, but maxPixels allows only 1e9.",
        "Request payload size exceeds the limit: 10485760 bytes.",
    ],
)
def test_too_large_requests_can_be_split(message: str) -> None:
    error = translate(RuntimeError(message), "class areas of MG")
    assert type(error) is RequestTooLargeError
    assert str(error) == f"Earth Engine could not finish class areas of MG: {message}"


@pytest.mark.parametrize(
    "message", ["Quota exceeded for quota metric", "Too many concurrent aggregations."]
)
def test_quota_errors_are_temporary(message: str) -> None:
    error = translate(RuntimeError(message), "class areas")
    assert type(error) is QuotaExceededError
    assert error.exit_code == QuotaExceededError.exit_code


def test_other_errors_keep_the_message_on_one_line() -> None:
    error = translate(RuntimeError("Image.load:\n  Asset 'x' not found."), "map pixels")
    assert type(error) is EarthEngineError
    assert str(error) == "Earth Engine failed on map pixels: Image.load: Asset 'x' not found."


def test_an_empty_message_names_the_exception() -> None:
    assert str(translate(TimeoutError(), "areas")) == "Earth Engine failed on areas: TimeoutError"


@pytest.mark.parametrize(
    ("project", "target"), [("geosuite-demo", "project 'geosuite-demo'"), (None, "the default")]
)
def test_authentication_failures_are_configuration_errors(project: str | None, target: str) -> None:
    exc = RuntimeError("Not signed up for Earth Engine or project is not registered.")
    error = translate_initialization(exc, project)
    assert type(error) is ConfigurationError
    assert target in str(error)
    assert AUTH_HINT in str(error)


def test_other_initialization_failures_are_translated() -> None:
    error = translate_initialization(RuntimeError("Too many requests"), "p")
    assert type(error) is QuotaExceededError
    assert "the session start" in str(error)
