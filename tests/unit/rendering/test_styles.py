from __future__ import annotations

from collections.abc import Iterator

import pytest
from matplotlib import font_manager

from geosuite.rendering import styles
from geosuite.rendering.styles import IEF_TR, PaperSize, SheetStyle


@pytest.fixture(autouse=True)
def _fresh_font_lookup() -> Iterator[None]:
    styles.sans_serif_family.cache_clear()
    yield
    styles.sans_serif_family.cache_clear()


@pytest.mark.parametrize(
    ("paper", "size"),
    [
        (PaperSize.A4, (11.69, 8.27)),
        (PaperSize.A3, (16.54, 11.69)),
        (PaperSize.A2, (23.39, 16.54)),
        (PaperSize.A1, (33.11, 23.39)),
        (PaperSize.IEF_TR, (24.0, 17.0)),
    ],
)
def test_landscape_sizes_in_inches(paper: PaperSize, size: tuple[float, float]) -> None:
    width, height = paper.size_in
    assert (round(width, 2), round(height, 2)) == size
    assert width > height


def test_display_names() -> None:
    assert PaperSize.A3.display_name == "A3"
    assert PaperSize.IEF_TR.display_name == "IEF-TR (24 x 17 in)"


def test_type_grows_slower_than_the_page() -> None:
    assert PaperSize.A3.type_scale == pytest.approx(1.0)
    assert PaperSize.A4.type_scale == pytest.approx(2**-0.25, rel=1e-3)
    assert 1.0 < PaperSize.IEF_TR.type_scale < 17.0 / PaperSize.A3.size_in[1]


def test_scaled_style_multiplies_sizes_and_keeps_colors() -> None:
    double = IEF_TR.scaled(2.0)
    assert double.body_size == 2 * IEF_TR.body_size
    assert double.aoi_halo_width == 2 * IEF_TR.aoi_halo_width
    assert double.padding_pt == 2 * IEF_TR.padding_pt
    assert double.page_color == IEF_TR.page_color
    assert double.line_spacing == IEF_TR.line_spacing
    assert isinstance(double, SheetStyle)


def test_halo_is_wider_than_the_outline() -> None:
    assert IEF_TR.aoi_halo_width > IEF_TR.aoi_width


def test_arial_when_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(font_manager, "findfont", lambda *_args, **_kwargs: "arial.ttf")
    assert SheetStyle().family == "Arial"


def test_dejavu_when_arial_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_args: object, **_kwargs: object) -> str:
        raise ValueError("Failed to find font Arial")

    monkeypatch.setattr(font_manager, "findfont", missing)
    assert SheetStyle().family == "DejaVu Sans"
    assert SheetStyle().mono_family == "DejaVu Sans Mono"
