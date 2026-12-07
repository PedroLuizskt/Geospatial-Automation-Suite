"""Unit tests for ``scripts/record_mapbiomas_fixtures.py`` on synthetic workbooks (no network)."""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import re
import sys
import zipfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from openpyxl import Workbook
from shapely.geometry import box

from geosuite.analyses.land_cover import LandCoverAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.mapbiomas import LEGEND_C11
from geosuite.domain.territory import UF, Municipality, State
from geosuite.exceptions import GeoSuiteError
from geosuite.testing import FakeEarthEngineGateway

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "record_mapbiomas_fixtures.py"
YEARS = [1985, 1995, 2005, 2015, 2025, 2024]  # 2024 is not a parity year


@pytest.fixture(scope="module")
def recorder() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("record_mapbiomas_fixtures", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def legend_csv(delimiter: str = ",") -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=delimiter, lineterminator="\n")
    writer.writerow(["class_id", "class_name_pt_br", "class_name_en", "hex_code"])
    writer.writerows(
        [item.id, item.name_pt, item.name_en, item.color.upper()]
        for item in LEGEND_C11.classes
        if item.id != 33  # make one class go missing
    )
    writer.writerow([27, "Não observado", "Not Observed", "#ffffff"])
    return buffer.getvalue().encode("utf-8")


def workbook(path: Path, sheets: dict[str, Sequence[Sequence[object]]]) -> Path:
    book = Workbook()
    default = book.active
    assert default is not None
    book.remove(default)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(list(row))
    book.save(path)
    return path


def state_book(path: Path) -> Path:
    """BIOME_STATE layout: a numeric class column, MG split over two biomes."""
    header = ["biome", "state", "class", "class_level_1", *YEARS]
    rows: list[list[object]] = [
        ["Mata Atlântica", "MG", 3, "1. Floresta", *(100.0 for _ in YEARS)],
        ["Cerrado", "MG", 3, "1. Floresta", *(50.0 for _ in YEARS)],
        ["Cerrado", "MG", 15, "3. Agropecuária", *(200.0 + i for i, _ in enumerate(YEARS))],
        ["Cerrado", "MG", 27, "Não observado", *(1.0 for _ in YEARS)],
        ["Cerrado", "SP", 3, "1. Floresta", *(999.0 for _ in YEARS)],
        ["Cerrado", "GO", 15, "3. Agropecuária", *(None for _ in YEARS)],
    ]
    notes = [["MapBiomas Collection 11"], ["areas in hectares"]]
    return workbook(path, {"README": [["about"], ["text"]], "COVERAGE_11": [*notes, header, *rows]})


def municipal_book(path: Path) -> Path:
    """Names only, numbered, with the finest level sometimes blank."""
    header = ["municipality", "geocode", "level_2", "level_4", *(str(y) for y in YEARS)]
    rows: list[list[object]] = [
        ["Juiz de Fora", 3136702, "1.1. Formação Florestal", None, *("10,5" for _ in YEARS)],
        ["Juiz de Fora", 3136702, "3.2. Agricultura", "3.2.1.1. Soja", *(2 for _ in YEARS)],
        ["Juiz de Fora", 3136702, "3.1. Pasture", "", *(20 for _ in YEARS)],
        ["Juiz de Fora", 3136702, "Agricultura", None, *(5 for _ in YEARS)],
        ["Belo Horizonte", 3106200, "1.1. Formação Florestal", None, *(70 for _ in YEARS)],
    ]
    return workbook(path, {"TRANSITION": [["x"]], "COBERTURA": [header, *rows]})


def test_normalize_and_numbers(recorder: ModuleType) -> None:
    assert recorder.normalize("3.2.1.1. Soja") == "soja"
    assert recorder.normalize(" Área  Urbanizada") == "area urbanizada"
    assert recorder.normalize(31) == "31"
    assert recorder.as_int(1985.0) == 1985
    assert recorder.as_int(" 15 ") == 15
    assert recorder.as_int(1.5) is None
    assert recorder.as_int(True) is None
    assert recorder.as_int(None) is None
    assert recorder.as_year("1984") is None
    assert recorder.as_year(2025) == 2025
    assert recorder.as_area(None) == 0.0
    assert recorder.as_area("") == 0.0
    assert recorder.as_area("10,5") == 10.5
    assert recorder.as_area(3) == 3.0


def test_class_matcher(recorder: ModuleType) -> None:
    match = recorder.ClassMatcher(LEGEND_C11)
    assert match(3) == 3
    assert match("15") == 15
    assert match(1) is None  # a level-1 group, not a pixel class
    assert match("4.1. Área Urbanizada") == 24
    assert match("Urban Area") == 24
    assert match("Agricultura") is None
    assert match(None) is None


@pytest.mark.parametrize("delimiter", [",", ";"])
def test_parse_legend_and_differences(recorder: ModuleType, delimiter: str) -> None:
    rows = recorder.parse_legend(legend_csv(delimiter))
    assert rows[0] == {
        "id": "3",
        "name_pt": "Formação Florestal",
        "name_en": "Forest Formation",
        "color": "#1f8d49",
    }
    assert [row["id"] for row in rows][-3:] == ["62", "75", "77", "84", "91"][-3:]
    assert recorder.legend_differences(rows, LEGEND_C11) == ["33: missing"]
    changed = [dict(row, name_en="Forest") if row["id"] == "3" else row for row in rows]
    assert "3: name_en 'Forest Formation' != 'Forest'" in recorder.legend_differences(
        changed, LEGEND_C11
    )


def test_parse_legend_needs_every_column(recorder: ModuleType) -> None:
    with pytest.raises(GeoSuiteError, match="Legend column not found"):
        recorder.parse_legend(b"id,name\n3,Forest\n")


def test_detect_state_layout(recorder: ModuleType, tmp_path: Path) -> None:
    path = state_book(tmp_path / "states.xlsx")
    matcher = recorder.ClassMatcher(LEGEND_C11)
    layout = recorder.choose_layout(path, matcher)
    assert layout.sheet == "COVERAGE_11"
    assert layout.header_row == 2
    assert layout.years == {year: 4 + index for index, year in enumerate(YEARS)}
    assert layout.class_columns[0] == 2
    assert layout.state_column == 1
    assert layout.geocode_column is None
    assert "sheet 'COVERAGE_11', header row 3, years 1985-2025 (6)" in layout.describe()
    found = recorder.unit_areas(layout, recorder.sheet_rows(path, layout.sheet), matcher)
    assert found.areas[(3, 1985)] == 150.0
    assert found.areas[(15, 2025)] == 204.0
    assert found.rows == 4
    assert found.skipped == {"27"}  # the level-1 names match no pixel class, so it is not used
    assert found.context["biome"] == ("Cerrado", "Mata Atlântica")
    with pytest.raises(GeoSuiteError, match="has no geocode column"):
        recorder.unit_areas(layout, [], matcher, geocode="3136702")


def test_detect_municipal_layout(recorder: ModuleType, tmp_path: Path) -> None:
    path = municipal_book(tmp_path / "municipalities.xlsx")
    matcher = recorder.ClassMatcher(LEGEND_C11)
    layout = recorder.choose_layout(path, matcher)
    assert layout.sheet == "COBERTURA"
    assert layout.geocode_column == 1
    assert layout.state_column is None
    assert set(layout.class_columns) == {2, 3}
    rows = recorder.sheet_rows(path, layout.sheet)
    found = recorder.unit_areas(layout, rows, matcher, geocode="3136702")
    assert found.areas == {
        **{(3, year): 10.5 for year in YEARS},
        **{(39, year): 2.0 for year in YEARS},
        **{(15, year): 20.0 for year in YEARS},
    }
    assert found.skipped == {"Agricultura / None"}
    assert found.context["municipality"] == ("Juiz de Fora",)
    with pytest.raises(GeoSuiteError, match="has no state column"):
        recorder.unit_areas(layout, [], matcher)


def test_sheets_without_years_or_classes(recorder: ModuleType, tmp_path: Path) -> None:
    matcher = recorder.ClassMatcher(LEGEND_C11)
    empty = workbook(tmp_path / "empty.xlsx", {"notes": [["nothing", "here"]]})
    with pytest.raises(GeoSuiteError, match="No sheet with years"):
        recorder.choose_layout(empty, matcher)
    no_class = workbook(tmp_path / "x.xlsx", {"data": [["state", *YEARS], ["MG", *YEARS]]})
    with pytest.raises(GeoSuiteError, match="No class column"):
        recorder.choose_layout(no_class, matcher)
    path = state_book(tmp_path / "states.xlsx")
    with pytest.raises(GeoSuiteError, match="No sheet"):
        recorder.choose_layout(path, matcher, sheet="README")


def test_header_year(recorder: ModuleType) -> None:
    cells = (1985, 1985.0, "2025", "1985.0", "area_2025", "y1990", "1985-2025", "class", None)
    assert [recorder.header_year(cell) for cell in cells] == [
        1985,
        1985,
        2025,
        1985,
        2025,
        1990,
        None,
        None,
        None,
    ]
    assert recorder.header_year(1900) is None
    assert recorder.header_year("area_1900") is None


def test_long_format(recorder: ModuleType, tmp_path: Path) -> None:
    rows: list[list[object]] = [["state", "biome", "class", "year", "area_ha"]]
    for year in YEARS:
        rows.append(["MG", "Cerrado", 3, year, 10.0])
        rows.append(["MG", "Mata Atlântica", 3, year, 5.0])
        rows.append(["SP", "Cerrado", 3, year, 99.0])
    rows.append(["MG", "Cerrado", 3, "total", 1_000.0])  # not a year: ignored
    path = workbook(tmp_path / "long.xlsx", {"COVERAGE": rows})
    matcher = recorder.ClassMatcher(LEGEND_C11)
    layout = recorder.choose_layout(path, matcher)
    assert (layout.years, layout.year_column, layout.area_column) == ({}, 3, 4)
    assert "long format, year 'year' (column 4), area 'area_ha' (column 5)" in layout.describe()
    found = recorder.unit_areas(layout, recorder.sheet_rows(path, layout.sheet), matcher)
    assert found.areas == {(3, year): 15.0 for year in YEARS}
    assert found.rows == 2 * len(YEARS) + 1


def test_year_headers_with_text(recorder: ModuleType, tmp_path: Path) -> None:
    header = ["state", "class", *(f"area_{year}" for year in YEARS)]
    path = workbook(tmp_path / "x.xlsx", {"COVERAGE": [header, ["MG", 15, *YEARS]]})
    matcher = recorder.ClassMatcher(LEGEND_C11)
    layout = recorder.choose_layout(path, matcher)
    found = recorder.unit_areas(layout, recorder.sheet_rows(path, layout.sheet), matcher)
    assert found.areas[(15, 2025)] == 2025.0


def test_transition_sheets_are_skipped_unless_named(recorder: ModuleType, tmp_path: Path) -> None:
    data = [["state", "class", *YEARS], ["MG", 3, *YEARS]]
    path = workbook(tmp_path / "x.xlsx", {"TRANSITION_11": data, "DATA": data})
    matcher = recorder.ClassMatcher(LEGEND_C11)
    assert recorder.choose_layout(path, matcher).sheet == "DATA"
    assert recorder.choose_layout(path, matcher, sheet="TRANSITION_11").sheet == "TRANSITION_11"


def with_wrong_dimension(path: Path) -> Path:
    """Rewrite every sheet so it claims to hold one cell, as some writers do."""
    target = path.with_name(f"bad_{path.name}")
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as copy:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename.startswith("xl/worksheets/"):
                data = re.sub(rb'<dimension ref="[^"]+"\s*/>', b'<dimension ref="A1"/>', data)
            copy.writestr(item, data)
    return target


def test_a_wrong_sheet_dimension_is_ignored(recorder: ModuleType, tmp_path: Path) -> None:
    path = with_wrong_dimension(state_book(tmp_path / "states.xlsx"))
    rows = list(recorder.sheet_rows(path, "COVERAGE_11"))
    assert len(rows) == 9
    assert recorder.choose_layout(path, recorder.ClassMatcher(LEGEND_C11)).header_row == 2


def test_preview_shows_the_first_rows(recorder: ModuleType, tmp_path: Path) -> None:
    long_text = "a header much longer than the preview width"
    path = workbook(tmp_path / "x.xlsx", {"S1": [[None], ["id", long_text], [1, 2]]})
    assert recorder.preview(path) == [
        "sheet 'S1': 2 non-empty row(s) in the first 50",
        "  | id | a header much l...",  # cut at 18 characters
        "  | 1 | 2",
    ]


def test_area_lines_skip_empty_classes(recorder: ModuleType, tmp_path: Path) -> None:
    lines = recorder.area_lines("state", "31", {(15, 1986): 2.0, (3, 1986): 1.0, (9, 1985): 0.0})
    assert lines == [["state", "31", 3, 1986, 1.0], ["state", "31", 15, 1986, 2.0]]
    recorder.write_areas(tmp_path / "a.csv", lines)
    assert (tmp_path / "a.csv").read_text(encoding="utf-8").splitlines() == [
        "unit,code,class_id,year,area_ha",
        "state,31,3,1986,1.0",
        "state,31,15,1986,2.0",
    ]


def mapbiomas_site(states: bytes) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".csv"):
            return httpx.Response(200, content=legend_csv())
        if request.url.path.endswith(".xlsx"):
            return httpx.Response(200, content=states)
        return httpx.Response(404)

    return httpx.MockTransport(respond)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_main_records_every_fixture(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    states = state_book(tmp_path / "states.xlsx").read_bytes()
    municipal = municipal_book(tmp_path / "municipal.xlsx")
    out = tmp_path / "fixtures"
    code = recorder.main(
        ["--out", str(out), "--municipal-xlsx", str(municipal)], transport=mapbiomas_site(states)
    )
    printed = capsys.readouterr().out
    assert code == 0, printed
    assert sorted(path.name for path in out.iterdir()) == [
        "legend_c11.csv",
        "manifest.json",
        "official_areas.csv",
    ]
    legend = read_csv(out / "legend_c11.csv")
    assert legend[0] == {
        "id": "3",
        "name_pt": "Formação Florestal",
        "name_en": "Forest Formation",
        "color": "#1f8d49",
    }
    areas = read_csv(out / "official_areas.csv")
    assert areas[0] == {
        "unit": "municipality",
        "code": "3136702",
        "class_id": "3",
        "year": "1985",
        "area_ha": "10.5",
    }
    assert {row["unit"] for row in areas} == {"municipality", "state"}
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest["sources"]) == {"legend_c11.csv", "states", "municipalities"}
    assert manifest["units"] == {"municipality": "3136702", "state": "31"}
    assert "[AVISO]   33: missing" in printed
    assert "[OK]    state 31: 354.0 ha mapped in 2025" in printed
    assert {row["year"] for row in areas} == {"1985", "1995", "2005", "2015", "2025"}
    assert "rows skipped (not a pixel class): ['27']" in printed
    assert "rows skipped (not a pixel class): ['Agricultura / None']" in printed


def test_main_without_the_municipal_file(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legend = tmp_path / "legend.csv"
    legend.write_bytes(legend_csv())
    states = state_book(tmp_path / "states.xlsx")
    out = tmp_path / "fixtures"
    code = recorder.main(
        ["--out", str(out), "--legend-csv", str(legend), "--state-xlsx", str(states)],
        transport=httpx.MockTransport(lambda _request: httpx.Response(500)),
    )
    printed = capsys.readouterr().out
    assert code == 0, printed
    assert "no --municipal-xlsx" in printed
    assert {row["unit"] for row in read_csv(out / "official_areas.csv")} == {"state"}


def test_main_reports_failures(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = recorder.main(
        ["--out", str(tmp_path / "fixtures")],
        transport=httpx.MockTransport(lambda _request: httpx.Response(404)),
    )
    assert code == 1
    assert "[ERRO]" in capsys.readouterr().out
    assert not (tmp_path / "fixtures").exists()
    elsewhere = workbook(
        tmp_path / "sp.xlsx", {"COVERAGE": [["state", "class", *YEARS], ["SP", 3, *YEARS]]}
    )
    legend = tmp_path / "legend.csv"
    legend.write_bytes(legend_csv())
    code = recorder.main(
        ["--out", str(tmp_path / "f2"), "--legend-csv", str(legend), "--state-xlsx", str(elsewhere)]
    )
    assert code == 1
    assert "state 31 not found in sp.xlsx" in capsys.readouterr().out


def test_main_checks_the_files_first(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"unexpected request to {request.url}")

    code = recorder.main(
        ["--out", str(tmp_path / "f"), "--municipal-xlsx", str(tmp_path / "missing.xlsx")],
        transport=httpx.MockTransport(no_network),
    )
    assert code == 1
    assert "[ERRO]  file not found, --municipal-xlsx:" in capsys.readouterr().out


def test_main_shows_the_sheets_when_no_layout_fits(
    recorder: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legend = tmp_path / "legend.csv"
    legend.write_bytes(legend_csv())
    unknown = workbook(tmp_path / "unknown.xlsx", {"DADOS": [["uf", "classe", "total"]]})
    args = ["--out", str(tmp_path / "f"), "--legend-csv", str(legend)]
    code = recorder.main([*args, "--state-xlsx", str(unknown)])
    printed = capsys.readouterr().out
    assert code == 1
    assert "[INFO]  unknown.xlsx: first rows of every sheet" in printed
    assert "[INFO]      | uf | classe | total" in printed
    assert "[ERRO]  No sheet with years" in printed


def test_main_measures_with_geosuite(
    recorder: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[Sequence[int]] = []

    def measure(years: Sequence[int]) -> list[list[object]]:
        calls.append(years)
        return [["municipality", "3136702", 3, 2025, 1.5]]

    monkeypatch.setattr(recorder, "measure_with_geosuite", measure)
    legend = tmp_path / "legend.csv"
    legend.write_bytes(legend_csv())
    states = state_book(tmp_path / "states.xlsx")
    out = tmp_path / "fixtures"
    args = ["--out", str(out), "--legend-csv", str(legend), "--state-xlsx", str(states), "--ee"]
    assert recorder.main(args) == 0
    assert calls == [(1985, 1995, 2005, 2015, 2025)]
    assert read_csv(out / "geosuite_areas.csv") == [
        {
            "unit": "municipality",
            "code": "3136702",
            "class_id": "3",
            "year": "2025",
            "area_ha": "1.5",
        }
    ]
    capsys.readouterr()


@contextmanager
def fake_service(gateway: Any) -> Iterator[Any]:
    yield gateway


def test_measure_with_geosuite_uses_the_land_cover_service(
    recorder: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = land_cover_dataset()
    fake = FakeEarthEngineGateway({dataset.band(2025): {3: 2.0e4, 15: 1.0e4}})

    class Aois:
        def municipality(self, query: str, uf: object) -> Municipality:
            assert (query, uf) == ("3136702", None)
            return Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)

        def state(self, query: str) -> State:
            assert query == "31"
            return State(uf=UF.MG)

        def boundary(self, unit: Municipality | State) -> AOI:
            return AOI(unit=unit, geometry=box(-44, -22, -43.9, -21.9))

    class Service:
        aois = Aois()

        def analyse(self, aoi: AOI, years: Sequence[int], *, transitions: bool) -> Any:
            assert transitions is False
            return LandCoverAnalysis(fake, dataset).run(aoi, years, transitions=transitions)

    monkeypatch.setattr(
        recorder, "open_land_cover_service", lambda _settings: fake_service(Service())
    )
    lines = recorder.measure_with_geosuite([2025])
    assert lines == [
        ["municipality", "3136702", 3, 2025, 2.0],
        ["municipality", "3136702", 15, 2025, 1.0],
        ["state", "31", 3, 2025, 2.0],
        ["state", "31", 15, 2025, 1.0],
    ]
    assert "[OK]    geosuite Juiz de Fora/MG: 3.0 ha" in capsys.readouterr().out
