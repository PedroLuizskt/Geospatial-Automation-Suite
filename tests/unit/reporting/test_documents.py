from __future__ import annotations

import json
import re
import stat
from pathlib import Path

import pytest
from matplotlib.figure import Figure
from PIL import Image
from pydantic import BaseModel

from geosuite.exceptions import ExportError
from geosuite.reporting.documents import pdf_metadata, write_json, write_pdf, write_png

PAGE = re.compile(rb"/Type\s*/Page[^s]")


def page(width: float = 4.0, height: float = 3.0, text: str = "page") -> Figure:
    figure = Figure(figsize=(width, height), facecolor="#e9ecef")
    figure.text(0.5, 0.5, text)
    return figure


def leftovers(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if path.name.startswith("."))


class Summary(BaseModel):
    name: str
    area_ha: float


def test_metadata_leaves_out_empty_entries() -> None:
    assert pdf_metadata("Mapa", author=None, subject="", creator="geosuite 2.0") == {
        "Title": "Mapa",
        "Creator": "geosuite 2.0",
    }
    full = pdf_metadata("Mapa", author="Pedro", subject="Juiz de Fora/MG", creator="geosuite")
    assert full["Author"] == "Pedro"
    assert full["Subject"] == "Juiz de Fora/MG"


def test_pdf_has_one_page_per_figure_and_metadata(tmp_path: Path) -> None:
    path = write_pdf(
        [page(), page(8.0, 6.0, "second")],
        tmp_path / "out" / "report.pdf",
        metadata={"Title": "Location map", "Author": "Pedro"},
    )
    data = path.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(PAGE.findall(data)) == 2
    assert b"Location map" in data
    assert re.search(rb"/MediaBox \[ ?0 0 288 216 ?\]", data)  # 4 x 3 in, exactly
    assert re.search(rb"/MediaBox \[ ?0 0 576 432 ?\]", data)
    assert leftovers(path.parent) == []


def test_pdf_embeds_truetype_fonts(tmp_path: Path) -> None:
    data = write_pdf([page()], tmp_path / "fonts.pdf").read_bytes()
    assert b"/Subtype /CIDFontType2" in data  # TrueType outlines, editable text
    assert b"/Subtype /Type3" not in data


def test_files_get_the_usual_permissions(tmp_path: Path) -> None:
    reference = tmp_path / "reference.txt"
    reference.write_text("x", encoding="utf-8")
    written = write_json({"a": 1}, tmp_path / "data.json")
    assert stat.S_IMODE(written.stat().st_mode) == stat.S_IMODE(reference.stat().st_mode)


def test_pdf_replaces_an_existing_file(tmp_path: Path) -> None:
    path = tmp_path / "report.pdf"
    path.write_bytes(b"old")
    write_pdf([page()], path)
    assert path.read_bytes().startswith(b"%PDF")


def test_pdf_needs_a_page(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="no page"):
        write_pdf([], tmp_path / "empty.pdf")


def test_pdf_rejects_unknown_metadata(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="Unknown PDF metadata keys"):
        write_pdf([page()], tmp_path / "x.pdf", metadata={"Colour": "red"})


def test_png_has_the_paper_size_times_dpi(tmp_path: Path) -> None:
    path = write_png(page(4.0, 3.0), tmp_path / "map.png", dpi=50)
    with Image.open(path) as image:
        assert image.size == (200, 150)


def test_failed_save_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    figure = page()

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("renderer crashed")

    monkeypatch.setattr(figure, "savefig", broken)
    with pytest.raises(ExportError, match=r"Could not write .*map\.png: RuntimeError"):
        write_png(figure, tmp_path / "map.png")
    assert list(tmp_path.iterdir()) == []


def test_unwritable_folder(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a folder", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"):
        write_png(page(), blocker / "map.png")


def test_json_from_a_model_keeps_accents(tmp_path: Path) -> None:
    path = write_json(Summary(name="Amazônia Legal", area_ha=1.5), tmp_path / "summary.json")
    text = path.read_text(encoding="utf-8")
    assert "Amazônia Legal" in text
    assert text.endswith("}\n")
    assert json.loads(text) == {"name": "Amazônia Legal", "area_ha": 1.5}


def test_json_from_a_mapping(tmp_path: Path) -> None:
    path = write_json({"b": [1, 2], "a": None}, tmp_path / "data.json")
    assert json.loads(path.read_text(encoding="utf-8")) == {"b": [1, 2], "a": None}


def test_json_that_cannot_be_serialized(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match=r"Could not serialize data\.json"):
        write_json({"when": object()}, tmp_path / "data.json")
    assert list(tmp_path.iterdir()) == []
