from __future__ import annotations

from pathlib import Path
from typing import Any

import pikepdf
import pytest
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from geosuite.exceptions import ExportError
from geosuite.reporting.dossier import Bookmark, DossierPdf

FRONT = (8.0, 5.0)
BODY = (6.0, 4.0)


def page(size: tuple[float, float], text: str = "") -> Figure:
    figure = Figure(figsize=size)
    figure.text(0.5, 0.5, text)
    return figure


def outline_of(pdf: pikepdf.Pdf) -> list[tuple[str, int, list[tuple[str, int]]]]:
    def index(item: Any) -> int:
        return int(pdf.pages.index(pikepdf.Page(item.destination[0])))

    with pdf.open_outline() as outline:
        return [
            (item.title, index(item), [(child.title, index(child)) for child in item.children])
            for item in outline.root
        ]


def sizes(pdf: pikepdf.Pdf) -> list[tuple[float, float]]:
    return [
        (round(float(item.mediabox[2]) / 72, 2), round(float(item.mediabox[3]) / 72, 2))
        for item in pdf.pages
    ]


def write(target: Path, front: list[Figure], marks: list[Bookmark], *, body: int = 1) -> Path:
    with DossierPdf(target) as pdf:
        for _ in range(body):
            pdf.add(page(BODY))
        return pdf.finish(front, marks)


def fail_while_drawing(target: Path) -> None:
    with DossierPdf(target) as pdf:
        pdf.add(page(BODY))
        raise RuntimeError("drawing failed")


def test_front_pages_come_first_with_bookmarks_and_metadata(tmp_path: Path) -> None:
    target = tmp_path / "out" / "jf_dossie.pdf"
    metadata = {"Title": "Dossiê territorial - Juiz de Fora/MG", "Author": "Pedro Luiz"}
    with DossierPdf(target, metadata=metadata) as pdf:
        assert pdf.pages == 0
        assert pdf.add(page(BODY, "localização")) == 0
        assert pdf.add(page(BODY, "mapa")) == 1
        assert pdf.add(page(BODY, "resumo")) == 2
        assert pdf.pages == 3
        written = pdf.finish(
            [page(FRONT, "sumário")],
            [
                Bookmark("Sumário", 0, front=True),
                Bookmark("Localização", 0),
                Bookmark("Declividade", 1, children=(Bookmark("Mapa", 1), Bookmark("Resumo", 2))),
            ],
        )
    assert written == target
    assert sorted(path.name for path in target.parent.iterdir()) == ["jf_dossie.pdf"]
    with pikepdf.open(target) as document:
        assert sizes(document) == [FRONT, BODY, BODY, BODY]
        assert outline_of(document) == [
            ("Sumário", 0, []),
            ("Localização", 1, []),
            ("Declividade", 2, [("Mapa", 2), ("Resumo", 3)]),
        ]
        assert document.Root.PageMode == pikepdf.Name.UseOutlines
        assert str(document.docinfo["/Title"]) == "Dossiê territorial - Juiz de Fora/MG"
        assert str(document.docinfo["/Author"]) == "Pedro Luiz"


def test_text_is_embedded_as_truetype_on_every_page(tmp_path: Path) -> None:
    target = tmp_path / "fonts.pdf"
    with DossierPdf(target) as pdf:
        pdf.add(page(BODY, "corpo"))
        pdf.finish([page(FRONT, "sumário")], [])
    with pikepdf.open(target) as document:
        subtypes = {
            str(font.Subtype) for item in document.pages for font in item.Resources.Font.values()
        }
    assert subtypes == {"/Type0"}  # TrueType fonts, embedded as CID fonts (pdf.fonttype 42)


def test_a_body_without_front_pages_and_without_compaction(tmp_path: Path) -> None:
    target = tmp_path / "body.pdf"
    with DossierPdf(target, compact=False) as pdf:
        pdf.add(page(BODY))
        pdf.add(page(BODY))
        pdf.finish([], [Bookmark("Tudo", 1)])
    pdf.__exit__(None, None, None)  # closing again is harmless
    with pikepdf.open(target) as document:
        assert sizes(document) == [BODY, BODY]
        assert outline_of(document) == [("Tudo", 1, [])]


def test_front_pages_only(tmp_path: Path) -> None:
    target = tmp_path / "front.pdf"
    with DossierPdf(target) as pdf:
        pdf.finish([page(FRONT), page(FRONT)], [])
    with pikepdf.open(target) as document:
        assert sizes(document) == [FRONT, FRONT]
        assert outline_of(document) == []


def test_an_existing_file_is_replaced(tmp_path: Path) -> None:
    target = tmp_path / "d.pdf"
    target.write_bytes(b"old")
    with DossierPdf(target) as pdf:
        pdf.add(page(BODY))
        pdf.finish([], [])
    assert target.read_bytes().startswith(b"%PDF")


def test_nothing_to_write(tmp_path: Path) -> None:
    target = tmp_path / "empty.pdf"
    with pytest.raises(ExportError, match="no page was given"), DossierPdf(target) as pdf:
        pdf.finish([], [])
    assert list(tmp_path.iterdir()) == []


def test_a_bookmark_past_the_document_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "d.pdf"
    marks = [Bookmark("Tema", 0, children=(Bookmark("Resumo", 1),))]
    with pytest.raises(ExportError, match="'Resumo' points past the 2 page"):
        write(target, [page(FRONT)], marks)
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ExportError, match="'Capa' points past"):
        write(target, [], [Bookmark("Capa", -2, front=True)])


def test_the_dossier_is_used_once_inside_a_with_block(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="Unknown PDF metadata keys"):
        DossierPdf(tmp_path / "d.pdf", metadata={"Colour": "red"})
    outside = DossierPdf(tmp_path / "d.pdf")
    with pytest.raises(ExportError, match="not open: use DossierPdf in a with block"):
        outside.add(page(BODY))
    with DossierPdf(tmp_path / "d.pdf") as pdf:
        pdf.add(page(BODY))
        pdf.finish([], [])
        with pytest.raises(ExportError, match="already finished"):
            pdf.add(page(BODY))
        with pytest.raises(ExportError, match="already finished"):
            pdf.finish([], [])


def test_a_failure_inside_the_block_leaves_nothing(tmp_path: Path) -> None:
    target = tmp_path / "d.pdf"
    with pytest.raises(RuntimeError, match="drawing failed"):
        fail_while_drawing(target)
    assert list(tmp_path.iterdir()) == []


def test_write_failures_become_export_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("not a folder", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"), DossierPdf(blocked / "d.pdf"):
        pass

    def broken(*_args: object, **_kwargs: object) -> None:
        raise ValueError("no room on the page")

    with DossierPdf(tmp_path / "d.pdf") as pdf:
        with monkeypatch.context() as patch:
            patch.setattr(PdfPages, "savefig", broken)
            with pytest.raises(ExportError, match="ValueError: no room on the page"):
                pdf.add(page(BODY))
        pdf.add(page(BODY))
        (tmp_path / "d.pdf").mkdir()  # a folder where the PDF should go
        with pytest.raises(ExportError, match=r"Could not write .*d\.pdf"):
            pdf.finish([], [])
