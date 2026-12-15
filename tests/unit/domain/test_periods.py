from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from geosuite.domain.periods import (
    Period,
    decade_years,
    last_complete_year,
    parse_month,
    parse_year_range,
    parse_year_spec,
)


def test_decade_years_always_end_with_the_last_year() -> None:
    assert decade_years(1985, 2025) == (1985, 1995, 2005, 2015, 2025)
    assert decade_years(1985, 2024) == (1985, 1995, 2005, 2015, 2024)
    assert decade_years(2020, 2020) == (2020,)


@pytest.mark.parametrize(
    ("spec", "years"),
    [
        ("2000", (2000,)),
        ("default", (1985, 2025)),
        ("last", (2025,)),
        ("2020-2022", (2020, 2021, 2022)),
        ("1985-2005:10, 2025", (1985, 1995, 2005, 2025)),
        (" ,2001,,2000", (2000, 2001)),
    ],
)
def test_parse_year_spec(spec: str, years: tuple[int, ...]) -> None:
    assert parse_year_spec(spec, first=1985, last=2025, default=(1985, 2025)) == years


def test_parse_year_spec_all() -> None:
    assert len(parse_year_spec("all", first=1985, last=2024, default=())) == 40


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("", "No year given"),
        ("abc", "Invalid year 'abc'"),
        ("2020-2010", "Invalid year range"),
        ("2010-2020:0", "Invalid year range"),
        ("1980,2030", "Soil maps 1985-2025; not available: 1980, 2030"),
    ],
)
def test_parse_year_spec_errors(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_year_spec(spec, first=1985, last=2025, default=(), name="Soil")


@pytest.mark.parametrize(
    ("spec", "years"),
    [("1996-2025", (1996, 2025)), (" 2020 ", (2020, 2020)), ("2001 - 2010", (2001, 2010))],
)
def test_parse_year_range(spec: str, years: tuple[int, int]) -> None:
    assert parse_year_range(spec, first=1981, last=2025) == years


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("2000-2010:2", "Invalid period"),
        ("last", "Invalid period"),
        ("2010-2000", "first year comes after the last"),
        ("1970-1990", "CHIRPS covers 1981-2025; 1970-1990 is outside it"),
    ],
)
def test_parse_year_range_errors(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_year_range(spec, first=1981, last=2025, name="CHIRPS")


@pytest.mark.parametrize(
    ("spec", "expected"),
    [("2025-08", (2025, 8)), ("2025-8", (2025, 8)), ("2024", (2024, None))],
)
def test_parse_month(spec: str, expected: tuple[int, int | None]) -> None:
    assert parse_month(spec, first=2017, last=2025) == expected


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("2025-13", "months go from 01 to 12"),
        ("2025-00", "months go from 01 to 12"),
        ("08/2025", "use a month"),
        ("20251", "use a month"),
        ("2015-06", "Sentinel-2 covers 2017-2025; 2015 is outside it"),
    ],
)
def test_parse_month_errors(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_month(spec, first=2017, last=2025, name="Sentinel-2")


def test_last_complete_year_waits_for_the_data() -> None:
    assert last_complete_year(date(2026, 12, 9)) == 2025
    assert last_complete_year(date(2026, 3, 1)) == 2025
    assert last_complete_year(date(2026, 2, 28)) == 2024
    assert last_complete_year(date(2026, 1, 5), lag_months=0) == 2025


def test_period_labels() -> None:
    assert Period(years=(2025,), month=8).label == "08/2025"
    assert Period(years=(2024,)).label == "2024"
    assert Period.span(1996, 2025).label == "1996-2025"
    assert Period(years=(1985, 2005, 2024)).label == "1985-2024"
    period = Period.span(2001, 2003)
    assert (period.first, period.last, len(period.years)) == (2001, 2003, 3)
    assert Period(years=(2025,)).with_month(7) == Period(years=(2025,), month=7)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"years": ()}, "at least 1 item"),
        ({"years": (2020, 2010)}, "ascending and unique"),
        ({"years": (2020, 2020)}, "ascending and unique"),
        ({"years": (2020, 2021), "month": 5}, "exactly one year"),
        ({"years": (2020,), "month": 13}, "less than or equal to 12"),
    ],
)
def test_period_validation(fields: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Period.model_validate(fields)
