from __future__ import annotations

from pathlib import Path

import pytest

from geosuite.exceptions import ExportError
from geosuite.reporting.documents import write_csv


def test_csv_is_utf8_with_plain_numbers(tmp_path: Path) -> None:
    path = write_csv(
        ["class_id", "class_name", "area_ha_2025"],
        [[3, "Formação Florestal", 1234.567891], [99, "", 0.0]],
        tmp_path / "areas" / "jf.csv",
    )
    assert path == tmp_path / "areas" / "jf.csv"
    assert path.read_bytes().decode("utf-8") == (
        "class_id,class_name,area_ha_2025\n3,Formação Florestal,1234.5679\n99,,0.0000\n"
    )


def test_csv_quotes_text_with_commas(tmp_path: Path) -> None:
    path = write_csv(["name"], [["Rio, Lago e Oceano"]], tmp_path / "x.csv")
    assert path.read_text(encoding="utf-8") == 'name\n"Rio, Lago e Oceano"\n'


def test_csv_in_an_unwritable_place(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"):
        write_csv(["a"], [[1]], blocker / "x.csv")
