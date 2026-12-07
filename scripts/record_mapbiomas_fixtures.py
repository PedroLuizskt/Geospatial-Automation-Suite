"""Record the official MapBiomas Collection 11 numbers that the parity tests compare with.

MapBiomas publishes, for every collection, the legend of the classes and the
area of each class in every year for every state and municipality. This
script turns those files into small fixtures under ``tests/fixtures/mapbiomas``:

* ``legend_c11.csv``: the official legend (``id,name_pt,name_en,color``),
  compared with the legend embedded in :mod:`geosuite.domain.mapbiomas`;
* ``official_areas.csv``: the area (ha) of each class in the report's default
  years (one per decade and the last) for the parity units, Juiz de Fora/MG
  and Minas Gerais, summed over biomes;
* ``geosuite_areas.csv`` (with ``--ee``): the same areas measured by
  ``geosuite`` on Earth Engine, for the default years of the report;
* ``manifest.json``: sources, SHA-256 of each downloaded file and the layout
  detected in each spreadsheet.

The legend and the state table are downloaded. The municipal table is shared
on Google Drive, which serves large files only through a browser: download it
by hand and pass it with ``--municipal-xlsx``. Spreadsheet layouts change
between collections, so the columns are found from the headers and the values:
one column per year (``1985``, ``1985.0``, ``area_1985``) or one row per year
(a year column and an area column), the class as a code or a name, and the
geocode or state that selects the unit. The detected layout is printed; when
no sheet fits, the first rows of every sheet are printed instead.

Usage:
    python scripts/record_mapbiomas_fixtures.py --municipal-xlsx ~/Downloads/<file>.xlsx
    python scripts/record_mapbiomas_fixtures.py --municipal-xlsx <file>.xlsx --ee

The exit code is 1 when a file is missing, a download fails or a parity unit
is not found.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import itertools
import json
import re
import sys
import tempfile
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx
from openpyxl import load_workbook

from geosuite import __version__
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.config import load_settings
from geosuite.domain.datasets import ClassLegend
from geosuite.domain.mapbiomas import LEGEND_C11, LULC_C11
from geosuite.domain.territory import UF, Municipality, State
from geosuite.exceptions import GeoSuiteError
from geosuite.workflows.land_cover import open_land_cover_service

FIXTURES_DIR: Final = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "mapbiomas"
UPLOADS: Final = "https://brasil.mapbiomas.org/wp-content/uploads/sites/3/2026/08"
LEGEND_URL: Final = f"{UPLOADS}/legend_code_mapbiomas_brazil_collection_11.csv"
STATES_URL: Final = f"{UPLOADS}/MAPBIOMAS_BRAZIL-COL.11-BIOME_STATE.xlsx"
MUNICIPAL_URL: Final = "https://drive.google.com/uc?id=1otOqymHuixvkRGVl65zTTNyfaHo46Gqk"

LEGEND_FILE: Final = "legend_c11.csv"
OFFICIAL_FILE: Final = "official_areas.csv"
GEOSUITE_FILE: Final = "geosuite_areas.csv"
MANIFEST_FILE: Final = "manifest.json"
AREA_COLUMNS: Final = ("unit", "code", "class_id", "year", "area_ha")

PARITY_YEARS: Final = LULC_C11.default_years()
"""Years kept in the fixtures: the ones a default report measures."""
JUIZ_DE_FORA: Final = "3136702"
MINAS_GERAIS: Final = "31"
STATE_KEYS: Final = frozenset({"mg", "minas gerais", "31"})
"""How Minas Gerais may be written in a state column (after :func:`normalize`)."""

FIRST_YEAR: Final = 1985
LAST_YEAR: Final = 2030
MIN_YEAR_COLUMNS: Final = 5
HEADER_SEARCH_ROWS: Final = 50
SAMPLE_ROWS: Final = 3000
CLASS_HEADERS: Final = ("class", "classe", "level", "nivel")
GEOCODE_HEADERS: Final = ("geocod", "geocode", "cod_ibge", "cd_mun", "ibge")
STATE_HEADERS: Final = ("state", "estado", "uf")
YEAR_HEADERS: Final = frozenset({"year", "ano", "ano base"})
AREA_HEADERS: Final = frozenset({"area", "area_ha", "area ha", "area (ha)", "ha", "value", "valor"})
SKIPPED_SHEETS: Final = ("transi", "legend", "legenda")
MAX_CONTEXT_VALUES: Final = 8
PREVIEW_ROWS: Final = 4
PREVIEW_CELLS: Final = 14
PREVIEW_WIDTH: Final = 18
_NUMBERING: Final = re.compile(r"^[\d.\s-]+")
_GEOCODE: Final = re.compile(r"^\d{7}$")
_YEAR_TOKEN: Final = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------
def normalize(value: object) -> str:
    """Lowercase text without accents, numbering (``3.1.``) or extra spaces.

    Example:
        >>> normalize(" 3.1. Formação  Florestal ")
        'formacao florestal'
    """
    text = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode()
    text = _NUMBERING.sub("", text.strip()) if not text.strip().isdigit() else text.strip()
    return " ".join(text.lower().split())


def as_int(value: object) -> int | None:
    """An integer written as int, float (``1985.0``) or digits; ``None`` otherwise."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _in_series(year: int | None) -> int | None:
    return year if year is not None and FIRST_YEAR <= year <= LAST_YEAR else None


def as_year(value: object) -> int | None:
    """A year of the MapBiomas series (1985-2030) in a data cell."""
    return _in_series(as_int(value))


def header_year(value: object) -> int | None:
    """The year a header cell names: ``1985``, ``1985.0``, ``"1985"`` or ``"area_1985"``.

    A header naming two years (``"1985-2025"``, a transition period) names none.

    Example:
        >>> [header_year(cell) for cell in (1985, 1985.0, "area_2025", "1985-2025", "class")]
        [1985, 1985, 2025, None, None]
    """
    number = as_int(value)
    if number is not None:
        return _in_series(number)
    if isinstance(value, float | str):
        found = _YEAR_TOKEN.findall(str(value))
        return _in_series(int(found[0])) if len(found) == 1 else None
    return None


def as_area(value: object) -> float:
    """An area cell as a float; empty cells are 0."""
    if value is None or value == "":
        return 0.0
    if isinstance(value, int | float):
        return float(value)
    return float(str(value).replace(",", "."))


def _is_number(value: object) -> bool:
    try:
        as_area(value)
    except ValueError:
        return False
    return True


class ClassMatcher:
    """Find the pixel class of a cell: its code, or its Portuguese or English name."""

    def __init__(self, legend: ClassLegend) -> None:
        """Index the pixel classes of ``legend`` by id and by normalized name."""
        self.ids = {item.id for item in legend.classes}
        self.names = {normalize(item.name_pt): item.id for item in legend.classes} | {
            normalize(item.name_en): item.id for item in legend.classes
        }

    def __call__(self, value: object) -> int | None:
        """The class id of ``value``, ``None`` when it is not a pixel class."""
        number = as_int(value)
        if number is not None:
            return number if number in self.ids else None
        if value is None:
            return None
        return self.names.get(normalize(value))


# ---------------------------------------------------------------------------
# Legend
# ---------------------------------------------------------------------------
def _pick(header: Sequence[str], needles: Sequence[str], taken: set[int]) -> int:
    for needle in needles:
        for index, name in enumerate(header):
            if index not in taken and needle in name:
                taken.add(index)
                return index
    raise GeoSuiteError(f"Legend column not found ({' or '.join(needles)}) in {list(header)}")


def parse_legend(data: bytes) -> list[dict[str, str]]:
    """Read the official legend CSV (comma or semicolon) as ``id,name_pt,name_en,color`` rows.

    Raises:
        GeoSuiteError: If a column cannot be identified.
    """
    text = data.decode("utf-8-sig")
    dialect = csv.Sniffer().sniff(text.splitlines()[0], delimiters=",;")
    rows = list(csv.reader(io.StringIO(text), dialect))
    header = [normalize(name).replace(" ", "_") for name in rows[0]]
    taken: set[int] = set()
    color = _pick(header, ("hex", "color", "cor"), taken)
    identifier = _pick(header, ("class_id", "id", "code", "codigo", "valor"), taken)
    portuguese = _pick(header, ("pt", "portug", "descricao", "nome"), taken)
    english = _pick(header, ("_en", "en_", "english", "ingles", "description", "name"), taken)
    legend = [
        {
            "id": str(as_int(row[identifier])),
            "name_pt": row[portuguese].strip(),
            "name_en": row[english].strip(),
            "color": row[color].strip().lower(),
        }
        for row in rows[1:]
        if row and as_int(row[identifier]) is not None
    ]
    return sorted(legend, key=lambda item: int(item["id"]))


def legend_differences(published: Iterable[dict[str, str]], legend: ClassLegend) -> list[str]:
    """Differences between the published rows and the embedded legend, one line each."""
    rows = {int(row["id"]): row for row in published}
    found = [f"{item.id}: missing" for item in legend.classes if item.id not in rows]
    for item in legend.classes:
        row = rows.get(item.id)
        for name in ("name_pt", "name_en", "color"):
            if row is not None and getattr(item, name).casefold() != row[name].casefold():
                found.append(f"{item.id}: {name} {getattr(item, name)!r} != {row[name]!r}")
    return found


# ---------------------------------------------------------------------------
# Spreadsheets
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SheetLayout:
    """Where the data is in one sheet of a statistics workbook.

    Wide sheets have one column per year (``years``); long sheets have one row
    per year, with the year in ``year_column`` and the area in ``area_column``.

    Attributes:
        sheet: Sheet name.
        header_row: Index (0-based) of the header row.
        years: Column of each year (wide sheets).
        year_column: Column of the year (long sheets).
        area_column: Column of the area in hectares (long sheets).
        class_columns: Columns that hold a class code or name, best first; each
            row takes its class from the first of them that names a pixel class.
        geocode_column: Column with 7-digit municipal codes, if any.
        state_column: Column naming the state, if any.
        headers: Header text of every column.
    """

    sheet: str
    header_row: int
    years: dict[int, int]
    year_column: int | None
    area_column: int | None
    class_columns: tuple[int, ...]
    geocode_column: int | None
    state_column: int | None
    headers: tuple[str, ...]

    def used_columns(self) -> set[int]:
        """Columns the layout reads."""
        named = (self.year_column, self.area_column, self.geocode_column, self.state_column)
        return {*self.years.values(), *self.class_columns, *(c for c in named if c is not None)}

    def describe(self) -> str:
        """One line for the console and the manifest."""

        def name(column: int | None) -> str:
            return "-" if column is None else f"{self.headers[column]!r} (column {column + 1})"

        if self.years:
            values = f"years {min(self.years)}-{max(self.years)} ({len(self.years)})"
        else:
            values = f"long format, year {name(self.year_column)}, area {name(self.area_column)}"
        classes = ", ".join(name(column) for column in self.class_columns)
        return (
            f"sheet {self.sheet!r}, header row {self.header_row + 1}, {values}, "
            f"class {classes}, geocode {name(self.geocode_column)}, "
            f"state {name(self.state_column)}"
        )


@dataclass(frozen=True, slots=True)
class Header:
    """The header row of a sheet and the columns that hold years or areas."""

    row: int
    years: dict[int, int] = field(default_factory=dict)
    year_column: int | None = None
    area_column: int | None = None


def find_header(rows: Sequence[Sequence[object]]) -> Header | None:
    """The first row that names at least five years, or a year column and an area column."""
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        years = {year: column for column, cell in enumerate(row) if (year := header_year(cell))}
        if len(years) >= MIN_YEAR_COLUMNS:
            return Header(index, years=years)
        names = [normalize(cell) if cell is not None else "" for cell in row]
        year_column = next((c for c, text in enumerate(names) if text in YEAR_HEADERS), None)
        area_column = next((c for c, text in enumerate(names) if text in AREA_HEADERS), None)
        if year_column is not None and area_column is not None:
            return Header(index, year_column=year_column, area_column=area_column)
    return None


def _column(row: Sequence[object], column: int) -> object:
    return row[column] if column < len(row) else None


def _scores(
    sample: Sequence[Sequence[object]], candidates: Iterable[int], accept: Callable[[object], bool]
) -> list[tuple[int, int]]:
    """``(column, hits)`` of the candidates with any hit, most hits first."""
    scores = [
        (column, sum(1 for row in sample if accept(_column(row, column)))) for column in candidates
    ]
    return sorted((item for item in scores if item[1]), key=lambda item: (-item[1], item[0]))


def _is_geocode(value: object) -> bool:
    return _GEOCODE.fullmatch(str(as_int(value))) is not None


def detect_layout(
    sheet: str, rows: Sequence[Sequence[object]], matcher: ClassMatcher
) -> SheetLayout | None:
    """Find the year, class, geocode and state columns of a sheet; ``None`` without years.

    Args:
        sheet: Sheet name.
        rows: The first rows of the sheet (header and a sample of data).
        matcher: Recognizes class codes and names.

    Raises:
        GeoSuiteError: If the sheet has years but no class column.
    """
    header = find_header(rows)
    if header is None:
        return None
    texts = tuple(normalize(cell) if cell is not None else "" for cell in rows[header.row])
    sample = rows[header.row + 1 :]
    taken = {*header.years.values(), header.year_column, header.area_column}
    others = [column for column in range(len(texts)) if column not in taken]

    def named(*needles: str) -> list[int]:
        return [column for column in others if any(needle in texts[column] for needle in needles)]

    classes = _scores(
        sample, named(*CLASS_HEADERS) or others, lambda value: matcher(value) is not None
    )
    if not classes:
        raise GeoSuiteError(f"No class column found in sheet {sheet!r}: {list(texts)}")
    geocodes = _scores(sample, named(*GEOCODE_HEADERS) or others, _is_geocode)
    states = _scores(sample, named(*STATE_HEADERS) or others, lambda v: normalize(v) in UF_KEYS)
    return SheetLayout(
        sheet=sheet,
        header_row=header.row,
        years=header.years,
        year_column=header.year_column,
        area_column=header.area_column,
        class_columns=tuple(column for column, _ in classes),
        geocode_column=geocodes[0][0] if geocodes else None,
        state_column=states[0][0] if states else None,
        headers=texts,
    )


UF_KEYS: Final = frozenset(
    key
    for uf in UF
    for key in (normalize(uf.value), normalize(uf.ibge_code), normalize(uf.state_name))
)
"""Every way a state column may name a state: acronym, IBGE code or name."""


def sheet_rows(path: Path, sheet: str) -> Generator[tuple[object, ...], None, None]:
    """Rows of one sheet as values, streamed (large workbooks never load whole).

    Some writers record a wrong sheet size (``A1``), which makes the read-only
    reader stop at the first cell; the recorded size is discarded first.
    """
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        worksheet = workbook[sheet]
        reset = getattr(worksheet, "reset_dimensions", None)
        if callable(reset):
            reset()
        yield from worksheet.iter_rows(values_only=True)
    finally:
        workbook.close()


def sheet_names(path: Path) -> list[str]:
    """Names of the sheets of a workbook."""
    workbook = load_workbook(path, read_only=True)
    try:
        return list(workbook.sheetnames)
    finally:
        workbook.close()


def _short(value: object) -> str:
    text = "" if value is None else str(value).replace("\n", " ")
    return text if len(text) <= PREVIEW_WIDTH else f"{text[: PREVIEW_WIDTH - 3]}..."


def preview(path: Path) -> list[str]:
    """The first non-empty rows of every sheet, for diagnosing an unknown layout."""
    lines: list[str] = []
    for name in sheet_names(path):
        with closing(sheet_rows(path, name)) as rows:
            head = list(itertools.islice(rows, HEADER_SEARCH_ROWS))
        filled = [row for row in head if any(cell not in (None, "") for cell in row)]
        lines.append(
            f"sheet {name!r}: {len(filled)} non-empty row(s) in the first {HEADER_SEARCH_ROWS}"
        )
        lines += [
            "  | " + " | ".join(_short(cell) for cell in row[:PREVIEW_CELLS])
            for row in filled[:PREVIEW_ROWS]
        ]
    return lines


def _preference(name: str) -> int:
    lowered = name.lower()
    return 0 if "coverage" in lowered or "cobertura" in lowered else 1


def choose_layout(path: Path, matcher: ClassMatcher, sheet: str | None = None) -> SheetLayout:
    """Layout of the sheet with land cover areas: ``sheet``, else the first COVERAGE-like one.

    Transition and legend sheets are left out unless named with ``sheet``.

    Raises:
        GeoSuiteError: If no sheet has a column per year or a year column.
    """
    layouts = []
    for title in sheet_names(path):
        if sheet is not None and title != sheet:
            continue
        if sheet is None and any(word in title.lower() for word in SKIPPED_SHEETS):
            continue
        with closing(sheet_rows(path, title)) as rows:  # closes the workbook (Windows locks it)
            head = list(itertools.islice(rows, HEADER_SEARCH_ROWS + SAMPLE_ROWS))
        layout = detect_layout(title, head, matcher)
        if layout is not None:
            layouts.append(layout)
    if not layouts:
        raise GeoSuiteError(f"No sheet with years (as columns or as a column) in {path.name}")
    return min(layouts, key=lambda layout: _preference(layout.sheet))


@dataclass(frozen=True, slots=True)
class UnitAreas:
    """The areas of one unit read from a sheet, and what was seen on the way.

    Attributes:
        areas: Hectares per ``(class_id, year)``, summed over the unit's rows.
        rows: Rows of the unit that were read.
        skipped: Class cells of the unit's rows that name no pixel class.
        context: Other text columns of the unit's rows and their values (such
            as the biomes), to spot subtotal rows that would count twice.
    """

    areas: dict[tuple[int, int], float]
    rows: int
    skipped: frozenset[str]
    context: dict[str, tuple[str, ...]]


def unit_areas(
    layout: SheetLayout,
    rows: Iterable[Sequence[object]],
    matcher: ClassMatcher,
    *,
    geocode: str | None = None,
) -> UnitAreas:
    """Area per ``(class_id, year)`` of one unit, summed over its rows (biomes).

    Args:
        layout: Columns of the sheet.
        rows: Every row of the sheet, header included.
        matcher: Recognizes the class of a row.
        geocode: Keep the rows of this municipality; ``None`` keeps Minas Gerais.

    Raises:
        GeoSuiteError: If the sheet has no column to select the unit.
    """
    column = layout.geocode_column if geocode is not None else layout.state_column
    if column is None:
        kind = "geocode" if geocode is not None else "state"
        raise GeoSuiteError(f"Sheet {layout.sheet!r} has no {kind} column")
    areas: defaultdict[tuple[int, int], float] = defaultdict(float)
    skipped: set[str] = set()
    context: defaultdict[int, set[str]] = defaultdict(set)
    used = layout.used_columns()
    count = 0
    for row in itertools.islice(rows, layout.header_row + 1, None):
        value = _column(row, column)
        selected = (
            str(as_int(value)) == geocode if geocode is not None else normalize(value) in STATE_KEYS
        )
        if not selected:
            continue
        count += 1
        for index, cell in enumerate(row):
            if (
                index not in used
                and isinstance(cell, str)
                and cell.strip()
                and not _is_number(cell)
            ):
                context[index].add(cell.strip())
        cells = [_column(row, class_column) for class_column in layout.class_columns]
        class_id = next((found for cell in cells if (found := matcher(cell)) is not None), None)
        if class_id is None:
            skipped.add(" / ".join(str(cell) for cell in cells))
            continue
        if layout.year_column is not None and layout.area_column is not None:
            year = as_year(_column(row, layout.year_column))
            if year is not None:
                areas[(class_id, year)] += as_area(_column(row, layout.area_column))
            continue
        for year, year_column in layout.years.items():
            areas[(class_id, year)] += as_area(_column(row, year_column))
    return UnitAreas(
        areas=dict(areas),
        rows=count,
        skipped=frozenset(skipped),
        context={
            layout.headers[index] or f"column {index + 1}": tuple(sorted(values))
            for index, values in sorted(context.items())
            if len(values) <= MAX_CONTEXT_VALUES
        },
    )


def area_lines(unit: str, code: str, areas: dict[tuple[int, int], float]) -> list[list[object]]:
    """Fixture rows, sorted by year and class, without empty classes."""
    return [
        [unit, code, class_id, year, round(area, 4)]
        for (class_id, year), area in sorted(areas.items(), key=lambda item: item[0][::-1])
        if area > 0
    ]


def write_areas(path: Path, rows: Iterable[Sequence[object]]) -> None:
    """Write area rows as UTF-8 CSV with Unix line ends."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(AREA_COLUMNS)
    writer.writerows(rows)
    path.write_bytes(buffer.getvalue().encode("utf-8"))


def _total(areas: dict[tuple[int, int], float], year: int) -> float:
    return sum(area for (_, at), area in areas.items() if at == year)


# ---------------------------------------------------------------------------
# geosuite measurements
# ---------------------------------------------------------------------------
def measure_with_geosuite(years: Sequence[int]) -> list[list[object]]:
    """Areas of the parity units measured by ``geosuite`` on Earth Engine (cached)."""
    lines: list[list[object]] = []
    with open_land_cover_service(load_settings()) as service:
        units: list[tuple[str, str, Municipality | State]] = [
            ("municipality", JUIZ_DE_FORA, service.aois.municipality(JUIZ_DE_FORA, None)),
            ("state", MINAS_GERAIS, service.aois.state(MINAS_GERAIS)),
        ]
        for kind, code, unit in units:
            result = service.analyse(service.aois.boundary(unit), years, transitions=False)
            areas = {
                (row.class_id, year): row.area_ha
                for year in result.years
                for row in result.table(year).rows
            }
            lines += area_lines(kind, code, areas)
            print(f"[OK]    geosuite {unit.label}: {_total(areas, result.years[-1]):,.1f} ha")
    return lines


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=FIXTURES_DIR, help="fixture directory")
    parser.add_argument(
        "--municipal-xlsx", type=Path, help=f"municipal statistics downloaded from {MUNICIPAL_URL}"
    )
    parser.add_argument("--state-xlsx", type=Path, help="state statistics already downloaded")
    parser.add_argument("--legend-csv", type=Path, help="legend CSV already downloaded")
    parser.add_argument("--sheet", help="sheet to read (default: the COVERAGE-like sheet)")
    parser.add_argument(
        "--ee", action="store_true", help="also measure with geosuite (Earth Engine)"
    )
    return parser.parse_args(argv)


def _missing_files(args: argparse.Namespace) -> list[str]:
    given = {
        "--municipal-xlsx": args.municipal_xlsx,
        "--state-xlsx": args.state_xlsx,
        "--legend-csv": args.legend_csv,
    }
    return [f"{option}: {path}" for option, path in given.items() if path and not path.is_file()]


def _download(
    url: str, given: Path | None, folder: Path, transport: httpx.BaseTransport | None
) -> Path:
    """The file at ``given``, or ``url`` downloaded into ``folder``."""
    if given is not None:
        return given
    with HttpClient(timeout_s=120, retry=RetryPolicy(retries=2), transport=transport) as http:
        data = http.get_bytes(url)
    target = folder / url.rsplit("/", 1)[-1]
    target.write_bytes(data)
    print(f"[OK]    downloaded {url} ({len(data):,} bytes)")
    return target


def _official(
    path: Path, matcher: ClassMatcher, sheet: str | None, *, municipal: bool
) -> tuple[list[list[object]], str]:
    try:
        layout = choose_layout(path, matcher, sheet)
    except GeoSuiteError:
        print(f"[INFO]  {path.name}: first rows of every sheet")
        for line in preview(path):
            print(f"[INFO]    {line}")
        raise
    print(f"[INFO]  {path.name}: {layout.describe()}")
    unit, code = ("municipality", JUIZ_DE_FORA) if municipal else ("state", MINAS_GERAIS)
    found = unit_areas(
        layout, sheet_rows(path, layout.sheet), matcher, geocode=code if municipal else None
    )
    areas = {key: area for key, area in found.areas.items() if key[1] in PARITY_YEARS}
    if not areas:
        raise GeoSuiteError(f"{unit} {code} not found in {path.name}")
    print(f"[INFO]  {unit} {code}: {found.rows} row(s)")
    for column, values in found.context.items():
        print(f"[INFO]    {column}: {', '.join(values)}")
    if found.skipped:
        print(f"[AVISO] {path.name}: rows skipped (not a pixel class): {sorted(found.skipped)[:8]}")
    last = max(year for _, year in areas)
    print(f"[OK]    {unit} {code}: {_total(areas, last):,.1f} ha mapped in {last}")
    return area_lines(unit, code, areas), layout.describe()


def main(argv: Sequence[str] | None = None, transport: httpx.BaseTransport | None = None) -> int:
    """Record the fixtures; return the process exit code."""
    args = parse_args(argv)
    started = datetime.now(UTC)
    print(f"MapBiomas fixture recorder | geosuite {__version__} | {started:%Y-%m-%d %H:%M} UTC")
    missing = _missing_files(args)
    if missing:
        for line in missing:
            print(f"[ERRO]  file not found, {line}")
        return 1
    matcher = ClassMatcher(LEGEND_C11)
    sources: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            legend_path = _download(LEGEND_URL, args.legend_csv, Path(folder), transport)
            legend_bytes = legend_path.read_bytes()
            legend = parse_legend(legend_bytes)
            sources[LEGEND_FILE] = {"url": LEGEND_URL, "sha256": _sha256(legend_bytes)}
            differences = legend_differences(legend, LEGEND_C11)
            marker = "[OK]   " if not differences else "[AVISO]"
            print(f"{marker} legend: {len(legend)} rows, {len(differences)} difference(s)")
            for line in differences:
                print(f"[AVISO]   {line}")
            states_path = _download(STATES_URL, args.state_xlsx, Path(folder), transport)
            rows, layout = _official(states_path, matcher, args.sheet, municipal=False)
            sources["states"] = {
                "url": STATES_URL,
                "sha256": _sha256(states_path.read_bytes()),
                "layout": layout,
            }
        if args.municipal_xlsx is None:
            print(f"[AVISO] no --municipal-xlsx: download it from {MUNICIPAL_URL}")
        else:
            municipal, layout = _official(args.municipal_xlsx, matcher, args.sheet, municipal=True)
            rows = municipal + rows
            sources["municipalities"] = {
                "url": MUNICIPAL_URL,
                "sha256": _sha256(args.municipal_xlsx.read_bytes()),
                "layout": layout,
            }
        measured = measure_with_geosuite(PARITY_YEARS) if args.ee else None
    except (GeoSuiteError, OSError, ValueError) as exc:
        print(f"[ERRO]  {exc}")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / LEGEND_FILE).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, ["id", "name_pt", "name_en", "color"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(legend)
    write_areas(args.out / OFFICIAL_FILE, rows)
    written = [LEGEND_FILE, OFFICIAL_FILE]
    if measured is not None:
        write_areas(args.out / GEOSUITE_FILE, measured)
        written.append(GEOSUITE_FILE)
        sources[GEOSUITE_FILE] = {"asset": LULC_C11.asset_id, "years": PARITY_YEARS}
    manifest = {
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "recorded_with": "scripts/record_mapbiomas_fixtures.py",
        "geosuite": __version__,
        "edition": f"{LULC_C11.publisher} {LULC_C11.edition}",
        "units": {"municipality": JUIZ_DE_FORA, "state": MINAS_GERAIS},
        "sources": sources,
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    (args.out / MANIFEST_FILE).write_bytes(text.encode("utf-8"))
    for name in [*written, MANIFEST_FILE]:
        print(f"[OK]    wrote {args.out / name} ({(args.out / name).stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
