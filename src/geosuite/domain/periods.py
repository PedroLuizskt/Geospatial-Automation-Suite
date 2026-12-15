"""Periods of a report: the years (and month) a theme covers, as typed and by default.

Every time-dependent report reads a period from the command line: a list of
years for annual maps (``"1985,2000,2025"``, ``"2015-2025"``, ``"1985-2025:5"``),
a range of years for a climate normal (``"1996-2025"``) or a month for a
satellite composite (``"2025-08"``). The parsing rules are shared, so the same
text means the same years in every report.

Example:
    >>> parse_year_spec("1985,2010-2020:5", first=1985, last=2025, default=(1985, 2025))
    (1985, 2010, 2015, 2020)
    >>> Period(years=(2025,), month=8).label
    '08/2025'
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from typing import Final, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

DECADE: Final = 10
MONTHS: Final = 12
DATA_LAG_MONTHS: Final = 2
"""Months after the end of a year before its data is considered complete."""
YEAR_SPEC_HELP: Final = "2020, 2015-2025, 1985-2025:10, all, default or last"

_RANGE: Final = re.compile(r"^(\d{4})\s*-\s*(\d{4})(?:\s*:\s*(\d+))?$")
_MONTH: Final = re.compile(r"^(\d{4})\s*-\s*(\d{1,2})$")


def decade_years(first: int, last: int) -> tuple[int, ...]:
    """One year per decade from ``first``, always ending with ``last``.

    Example:
        >>> decade_years(1985, 2024)
        (1985, 1995, 2005, 2015, 2024)
    """
    years = list(range(first, last + 1, DECADE))
    if years[-1] != last:
        years.append(last)
    return tuple(years)


def parse_year_spec(
    spec: str, *, first: int, last: int, default: Sequence[int], name: str = "The data"
) -> tuple[int, ...]:
    """Read a list of years such as ``"1985,2000,2025"``, ``"2015-2025"`` or ``"1985-2025:5"``.

    ``all`` selects every year from ``first`` to ``last``, ``default`` the
    ``default`` years and ``last`` the latest. Items can be mixed
    (``"1985,2010-2025:5"``); the result is sorted and without repeats.

    Args:
        spec: What the user typed.
        first: First available year.
        last: Last available year.
        default: Years selected by ``default``.
        name: What holds the years, for error messages (``"MapBiomas Coleção 11"``).

    Raises:
        ValueError: If an item cannot be read or falls outside ``first``-``last``.
    """
    years: set[int] = set()
    for raw in spec.split(","):
        item = raw.strip().lower()
        if not item:
            continue
        if item == "all":
            years.update(range(first, last + 1))
        elif item == "default":
            years.update(default)
        elif item == "last":
            years.add(last)
        elif item.isdigit():
            years.add(int(item))
        elif match := _RANGE.fullmatch(item):
            start, end = int(match[1]), int(match[2])
            step = int(match[3]) if match[3] else 1
            if start > end or step < 1:
                raise ValueError(f"Invalid year range {raw.strip()!r}: use start-end[:step]")
            years.update(range(start, end + 1, step))
        else:
            raise ValueError(f"Invalid year {raw.strip()!r}: use {YEAR_SPEC_HELP}")
    if not years:
        raise ValueError("No year given")
    outside = sorted(year for year in years if not first <= year <= last)
    if outside:
        raise ValueError(
            f"{name} maps {first}-{last}; not available: {', '.join(map(str, outside))}"
        )
    return tuple(sorted(years))


def parse_year_range(
    spec: str, *, first: int, last: int, name: str = "The data"
) -> tuple[int, int]:
    """Read a closed range of years, ``"1996-2025"`` (or one year, ``"2020"``).

    Raises:
        ValueError: If the text is not a range or falls outside ``first``-``last``.
    """
    item = spec.strip()
    if item.isdigit():
        start = end = int(item)
    elif (match := _RANGE.fullmatch(item)) and match[3] is None:
        start, end = int(match[1]), int(match[2])
    else:
        raise ValueError(f"Invalid period {spec.strip()!r}: use a range of years such as 1996-2025")
    if start > end:
        raise ValueError(f"Invalid period {spec.strip()!r}: the first year comes after the last")
    if start < first or end > last:
        raise ValueError(f"{name} covers {first}-{last}; {start}-{end} is outside it")
    return start, end


def parse_month(
    spec: str, *, first: int, last: int, name: str = "The data"
) -> tuple[int, int | None]:
    """Read a month, ``"2025-08"``, or a year whose month is chosen later, ``"2025"``.

    Returns:
        ``(year, month)``, with ``month`` ``None`` for a bare year.

    Raises:
        ValueError: If the text is not a year or a month, or the year is outside ``first``-``last``.
    """
    item = spec.strip()
    month: int | None = None
    if item.isdigit() and len(item) == len("2025"):
        year = int(item)
    elif match := _MONTH.fullmatch(item):
        year, month = int(match[1]), int(match[2])
        if not 1 <= month <= MONTHS:
            raise ValueError(f"Invalid month {spec.strip()!r}: months go from 01 to 12")
    else:
        raise ValueError(f"Invalid period {spec.strip()!r}: use a month (2025-08) or a year (2025)")
    if not first <= year <= last:
        raise ValueError(f"{name} covers {first}-{last}; {year} is outside it")
    return year, month


def last_complete_year(today: date, *, lag_months: int = DATA_LAG_MONTHS) -> int:
    """Latest calendar year whose data is published in full, ``lag_months`` after it ends.

    Example:
        >>> last_complete_year(date(2026, 12, 9)), last_complete_year(date(2027, 1, 15))
        (2025, 2025)
    """
    return today.year - 1 if today.month > lag_months else today.year - 2


class Period(BaseModel):
    """Years (and, for a monthly composite, the month) covered by a report.

    Attributes:
        years: Years, ascending and unique: the annual maps of a series, every
            year of a climate normal, or the one year of a monthly composite.
        month: Month of a monthly composite (1-12), ``None`` otherwise.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    years: tuple[int, ...] = Field(min_length=1)
    month: int | None = Field(default=None, ge=1, le=MONTHS)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if list(self.years) != sorted(set(self.years)):
            raise ValueError("years must be ascending and unique")
        if self.month is not None and len(self.years) != 1:
            raise ValueError("a monthly period has exactly one year")
        return self

    @classmethod
    def span(cls, first: int, last: int) -> Period:
        """Every year from ``first`` to ``last``."""
        return cls(years=tuple(range(first, last + 1)))

    @property
    def first(self) -> int:
        """First year."""
        return self.years[0]

    @property
    def last(self) -> int:
        """Last year."""
        return self.years[-1]

    @property
    def label(self) -> str:
        """``08/2025`` for a month, ``2024`` for one year, ``1996-2025`` otherwise."""
        if self.month is not None:
            return f"{self.month:02d}/{self.first}"
        if self.first == self.last:
            return str(self.first)
        return f"{self.first}-{self.last}"

    def with_month(self, month: int) -> Period:
        """The same year with ``month`` chosen."""
        return Period(years=(self.last,), month=month)
