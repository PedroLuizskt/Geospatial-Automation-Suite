"""Areas measured by ``geosuite`` against the official MapBiomas Collection 11 statistics.

Both sides are recorded by ``scripts/record_mapbiomas_fixtures.py`` under
``tests/fixtures/mapbiomas``: ``official_areas.csv`` from the publisher's
tables and ``geosuite_areas.csv`` from ``geosuite`` on Earth Engine. The
offline tests compare the two files; the live test (``--run-ee``) measures
Juiz de Fora again and compares it with the official table.

The two sides cannot match to the hectare. MapBiomas sums pixels inside its
own territory layer, while ``geosuite`` reads the current IBGE boundary and
weights the pixels cut by it; a few hectares move between neighbouring
classes along the edge. A class matches when it is within
:data:`RELATIVE_TOLERANCE` of the official area or within
:data:`AREA_SHARE_TOLERANCE` of the unit's mapped area (for small classes),
and the mapped total within :data:`TOTAL_TOLERANCE`.
"""

from __future__ import annotations

import csv
import math
from collections import defaultdict
from pathlib import Path
from typing import Final

import pytest

from geosuite.config import load_settings
from geosuite.workflows.land_cover import open_land_cover_service

FIXTURES: Final = Path(__file__).resolve().parents[1] / "fixtures" / "mapbiomas"
OFFICIAL: Final = FIXTURES / "official_areas.csv"
MEASURED: Final = FIXTURES / "geosuite_areas.csv"
RELATIVE_TOLERANCE: Final = 0.03
AREA_SHARE_TOLERANCE: Final = 0.001
TOTAL_TOLERANCE: Final = 0.01
RECORD_HINT: Final = "record it with scripts/record_mapbiomas_fixtures.py"

type Key = tuple[str, str, int]
"""``(unit, code, year)``."""
type Areas = dict[Key, dict[int, float]]


def load_areas(path: Path) -> Areas:
    """``(unit, code, year) -> class -> ha`` from a fixture file."""
    areas: defaultdict[Key, dict[int, float]] = defaultdict(dict)
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            key = (row["unit"], row["code"], int(row["year"]))
            areas[key][int(row["class_id"])] = float(row["area_ha"])
    return dict(areas)


def compare(official: dict[int, float], measured: dict[int, float]) -> list[str]:
    """Classes (and the total) outside the tolerance, one line each; empty when they match.

    Example:
        >>> compare({3: 1000.0, 15: 2.0}, {3: 1005.0, 15: 2.5})
        []
        >>> for line in compare({3: 1000.0}, {3: 900.0}):
        ...     print(line)
        class 3: 900.0 ha vs 1000.0 ha official (-10.0%)
        total: 900.0 ha vs 1000.0 ha official
    """
    total = math.fsum(official.values())
    problems = []
    for class_id in sorted(set(official) | set(measured)):
        expected, found = official.get(class_id, 0.0), measured.get(class_id, 0.0)
        allowed = max(RELATIVE_TOLERANCE * expected, AREA_SHARE_TOLERANCE * total)
        if abs(found - expected) > allowed:
            change = f" ({(found - expected) / expected:+.1%})" if expected else ""
            problems.append(
                f"class {class_id}: {found:.1f} ha vs {expected:.1f} ha official{change}"
            )
    measured_total = math.fsum(measured.values())
    if abs(measured_total - total) > TOTAL_TOLERANCE * total:
        problems.append(f"total: {measured_total:.1f} ha vs {total:.1f} ha official")
    return problems


def test_compare_tolerates_edge_effects() -> None:
    official = {3: 50_000.0, 15: 80_000.0, 24: 9_000.0, 39: 20.0}
    measured = {3: 51_200.0, 15: 79_100.0, 24: 9_150.0, 39: 140.0, 33: 30.0}
    assert compare(official, measured) == []


def test_compare_reports_each_class_and_the_total() -> None:
    official = {3: 50_000.0, 15: 80_000.0}
    problems = compare(official, {3: 40_000.0, 15: 80_000.0, 24: 500.0})
    assert problems == [
        "class 3: 40000.0 ha vs 50000.0 ha official (-20.0%)",
        "class 24: 500.0 ha vs 0.0 ha official",
        "total: 120500.0 ha vs 130000.0 ha official",
    ]


def test_load_areas(tmp_path: Path) -> None:
    path = tmp_path / "areas.csv"
    path.write_text(
        "unit,code,class_id,year,area_ha\nstate,31,3,2025,1.5\nstate,31,15,2025,2.0\n",
        encoding="utf-8",
    )
    assert load_areas(path) == {("state", "31", 2025): {3: 1.5, 15: 2.0}}


def _recorded() -> list[Key]:
    if not (OFFICIAL.is_file() and MEASURED.is_file()):
        return []
    return sorted(load_areas(MEASURED))


@pytest.mark.skipif(not OFFICIAL.is_file(), reason=f"no {OFFICIAL.name}: {RECORD_HINT}")
@pytest.mark.skipif(not MEASURED.is_file(), reason=f"no {MEASURED.name}: {RECORD_HINT} --ee")
@pytest.mark.parametrize("key", _recorded(), ids=lambda key: f"{key[0]}-{key[1]}-{key[2]}")
def test_recorded_areas_match_the_official_statistics(key: Key) -> None:
    official = load_areas(OFFICIAL)
    assert key in official, f"{key} is not in {OFFICIAL.name}"
    problems = compare(official[key], load_areas(MEASURED)[key])
    assert not problems, "\n".join(problems)


def test_parity_covers_a_municipality_and_a_state() -> None:
    if not MEASURED.is_file():
        pytest.skip(f"no {MEASURED.name}: {RECORD_HINT} --ee")
    units = {unit for unit, _, _ in load_areas(MEASURED)}
    assert units == {"municipality", "state"}


@pytest.mark.ee
@pytest.mark.skipif(not OFFICIAL.is_file(), reason=f"no {OFFICIAL.name}: {RECORD_HINT}")
def test_juiz_de_fora_live() -> None:
    official = load_areas(OFFICIAL)[("municipality", "3136702", 2025)]
    with open_land_cover_service(load_settings()) as service:
        unit = service.aois.municipality("3136702")
        result = service.analyse(service.aois.boundary(unit), [2025], transitions=False)
    measured = {row.class_id: row.area_ha for row in result.table(2025).rows}
    problems = compare(official, measured)
    assert not problems, "\n".join(problems)
