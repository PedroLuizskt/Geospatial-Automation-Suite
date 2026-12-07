from __future__ import annotations

from pathlib import Path

import numpy as np
import pikepdf
from matplotlib.figure import Figure
from pikepdf import Name

from geosuite.reporting.documents import (
    MIN_PHOTO_PIXELS,
    CompactedPdf,
    compact_pdf,
    write_pdf,
)

RNG = np.random.default_rng(42)
PHOTO = RNG.integers(0, 255, size=(1000, 1100, 3), dtype=np.uint8)  # 1.1 megapixels, opaque
OVERLAY = np.zeros((40, 40, 4), dtype=np.uint8)
OVERLAY[:20, :, :] = (214, 39, 30, 255)  # half transparent: keeps an /SMask


def map_page(*, overlay: bool = True) -> Figure:
    """A page like a land cover map: a photo basemap and a transparent class layer."""
    figure = Figure(figsize=(4.0, 4.0))
    ax = figure.add_axes((0.0, 0.0, 1.0, 1.0))
    ax.imshow(PHOTO, interpolation="none")
    if overlay:
        ax.imshow(OVERLAY, interpolation="none", extent=(0, 1100, 1000, 0))
    return figure


def kinds(path: Path) -> list[tuple[object, bool]]:
    """``(filter, has transparency)`` of every distinct image the pages use."""
    with pikepdf.open(path) as pdf:
        found = {
            image.objgen: (image.get(Name.Filter), Name.SMask in image)
            for page in pdf.pages
            for image in page.obj.Resources.XObject.values()
            if image.get(Name.Subtype) == Name.Image
        }
    return list(found.values())


def test_repeated_photos_are_stored_once_as_jpeg(tmp_path: Path) -> None:
    pages = [map_page(), map_page(), map_page()]
    plain = write_pdf(pages, tmp_path / "plain.pdf", compact=False)
    compact = write_pdf(pages, tmp_path / "compact.pdf")
    before, after = kinds(plain), kinds(compact)
    assert before.count((Name.FlateDecode, False)) == 3  # one photo per page
    assert after.count((Name.DCTDecode, False)) == 1  # one photo, as JPEG
    assert after.count((Name.FlateDecode, True)) == 1  # the overlay, shared and lossless
    assert compact.stat().st_size < plain.stat().st_size / 3


def test_compact_pdf_reports_what_it_did(tmp_path: Path) -> None:
    path = write_pdf([map_page(), map_page(overlay=False)], tmp_path / "x.pdf", compact=False)
    result = compact_pdf(path)
    assert result.shared == 1
    assert result.photos == 1
    assert result.size_after < result.size_before
    assert result.size_after == path.stat().st_size
    assert compact_pdf(path).photos == 0  # already JPEG: nothing left to do


def test_text_and_metadata_survive(tmp_path: Path) -> None:
    figure = map_page()
    figure.text(0.5, 0.5, "Juiz de Fora/MG")
    path = write_pdf([figure], tmp_path / "text.pdf", metadata={"Title": "Uso do solo"})
    with pikepdf.open(path) as pdf:
        assert str(pdf.docinfo[Name.Title]) == "Uso do solo"
        fonts = pdf.pages[0].obj.Resources.Font
        assert any(font.get(Name.Subtype) == Name.Type0 for font in fonts.values())


def test_small_opaque_images_stay_lossless(tmp_path: Path) -> None:
    figure = Figure(figsize=(2.0, 2.0))
    small = RNG.integers(0, 255, size=(100, 100, 3), dtype=np.uint8)
    figure.add_axes((0, 0, 1, 1)).imshow(small, interpolation="none")
    path = write_pdf([figure], tmp_path / "small.pdf")
    assert MIN_PHOTO_PIXELS > 100 * 100
    assert kinds(path) == [(Name.FlateDecode, False)]


def test_pages_without_images_or_with_other_objects_are_left_alone(tmp_path: Path) -> None:
    pdf = pikepdf.new()
    box = pikepdf.Array([0, 0, 100, 100])
    form = pdf.make_stream(b"0 0 m 10 10 l S", Type=Name.XObject, Subtype=Name.Form, BBox=box)
    for resources in (
        None,
        pikepdf.Dictionary(),
        pikepdf.Dictionary(XObject=pikepdf.Dictionary(Fm0=form, Bad=pikepdf.Dictionary())),
    ):
        page = pikepdf.Dictionary(Type=Name.Page, MediaBox=box)
        if resources is not None:
            page.Resources = resources
        pdf.pages.append(pikepdf.Page(page))
    path = tmp_path / "plain.pdf"
    pdf.save(path)
    result = compact_pdf(path)
    assert (result.shared, result.photos) == (0, 0)
    with pikepdf.open(path) as reopened:
        assert len(reopened.pages) == 3


def test_describe() -> None:
    assert CompactedPdf(2_500_000, 500_000, 0, 1).describe() == (
        "2.5 MB -> 0.5 MB (0 repeated image(s) shared, 1 photo(s) as JPEG)"
    )
