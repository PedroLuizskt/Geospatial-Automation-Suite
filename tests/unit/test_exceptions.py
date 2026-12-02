from __future__ import annotations

import pytest

from geosuite import exceptions as exc


@pytest.mark.parametrize(
    ("error_class", "exit_code"),
    [
        (exc.GeoSuiteError, 1),
        (exc.ConfigurationError, 78),
        (exc.GeometryError, 65),
        (exc.CRSError, 65),
        (exc.LegalRuleError, 65),
        (exc.AOIError, 66),
        (exc.AOINotFoundError, 66),
        (exc.DataSourceError, 69),
        (exc.EarthEngineError, 69),
        (exc.QuotaExceededError, 75),
        (exc.ExportError, 73),
    ],
)
def test_every_error_derives_from_base_and_has_exit_code(
    error_class: type[exc.GeoSuiteError], exit_code: int
) -> None:
    assert issubclass(error_class, exc.GeoSuiteError)
    assert error_class.exit_code == exit_code


def test_ambiguous_aoi_lists_candidates_and_hint() -> None:
    error = exc.AmbiguousAOIError("Bom Jesus", ["Bom Jesus/PI", "Bom Jesus/RS", "Bom Jesus/SC"])
    assert error.query == "Bom Jesus"
    assert error.candidates == ("Bom Jesus/PI", "Bom Jesus/RS", "Bom Jesus/SC")
    message = str(error)
    assert "matches 3 territorial units" in message
    assert "Bom Jesus/RS" in message
    assert "UF" in message
    assert isinstance(error, exc.AOIError)
