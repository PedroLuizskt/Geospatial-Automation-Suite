from __future__ import annotations

import pytest
from pydantic import ValidationError

from geosuite.domain.periods import Period
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.territory import UF, State
from geosuite.domain.themes.results import SeriesPoint, ThemeResult, ThemeSeries, ThemeTotal

TABLE = ClassAreaTable.from_areas("Slope", {1: 6.0e6, 2: 4.0e6}, {1: "Flat", 2: "Rolling"})


def result(**changes: object) -> ThemeResult:
    fields: dict[str, object] = {
        "unit": State(uf=UF.MG),
        "theme": "slope",
        "edition": "v1",
        "classes": TABLE,
        "region_area_ha": 1_000.0,
        "analysis_scale_m": 30.0,
    }
    fields.update(changes)
    return ThemeResult.model_validate(fields)


def test_areas_and_shares() -> None:
    measured = result()
    assert measured.mapped_area_ha == 1_000.0
    assert measured.mapped_share == 1.0
    assert measured.area_ha(2) == 400.0
    assert measured.area_ha(9) == 0.0
    dominant = measured.dominant()
    assert dominant is not None
    assert dominant.label == "Flat"


def test_round_trip_through_json() -> None:
    series = ThemeSeries(
        key="annual",
        title_pt="Anual",
        title_en="Annual",
        unit="mm",
        decimals=0,
        points=(
            SeriesPoint(label_pt="2020", label_en="2020", mean=1200.0),
            SeriesPoint(label_pt="2021", label_en="2021"),
        ),
    )
    total = ThemeTotal(
        key="TPP_1km",
        name_pt="Pessoas",
        name_en="People",
        value=10.0,
        unit_pt="pessoas",
        unit_en="people",
    )
    measured = result(series=(series,), totals=(total,), period=Period.span(2020, 2021))
    assert ThemeResult.model_validate_json(measured.model_dump_json()) == measured
    assert series.means() == [1200.0]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"region_area_ha": 0.0}, "greater than 0"),
        ({"analysis_scale_m": 0.0}, "greater than 0"),
        ({"theme": ""}, "at least 1 character"),
    ],
)
def test_validation(changes: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        result(**changes)


def test_a_series_needs_points() -> None:
    with pytest.raises(ValidationError, match="at least 1 item"):
        ThemeSeries(key="a", title_pt="a", title_en="a", unit="", decimals=0, points=())
