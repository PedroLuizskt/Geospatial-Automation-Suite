"""Paper sizes and the visual style of map sheets.

:data:`IEF_TR` reproduces the look of the v1 maps, which followed the layout of
the IEF-MG terms of reference: grey page, framed light panels, dark map
background, white area-of-interest outline with a black halo.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache
from typing import Final

from matplotlib import font_manager

MM_PER_INCH: Final = 25.4
REFERENCE_HEIGHT_IN: Final = 297.0 / 25.4
"""Page height the default sizes were drawn for (A3 landscape)."""


class PaperSize(StrEnum):
    """Landscape page formats; the value is the CLI name."""

    A4 = "a4"
    A3 = "a3"
    A2 = "a2"
    A1 = "a1"
    IEF_TR = "ief-tr"

    @property
    def size_in(self) -> tuple[float, float]:
        """``(width, height)`` in inches, landscape."""
        if self is PaperSize.IEF_TR:
            return (24.0, 17.0)
        width_mm, height_mm = _ISO_LANDSCAPE_MM[self]
        return (width_mm / MM_PER_INCH, height_mm / MM_PER_INCH)

    @property
    def type_scale(self) -> float:
        """Factor applied to font sizes and line widths: 1 on A3, ~0.84 on A4, ~1.21 on IEF-TR.

        Sizes grow with the square root of the page height, so text on a large
        sheet is bigger without growing as fast as the page.
        """
        return float((self.size_in[1] / REFERENCE_HEIGHT_IN) ** 0.5)

    @property
    def display_name(self) -> str:
        """Name printed in the stamp, e.g. ``"A3"`` or ``"IEF-TR (24 x 17 in)"``."""
        return "IEF-TR (24 x 17 in)" if self is PaperSize.IEF_TR else self.value.upper()


_ISO_LANDSCAPE_MM: Final[dict[PaperSize, tuple[float, float]]] = {
    PaperSize.A4: (297.0, 210.0),
    PaperSize.A3: (420.0, 297.0),
    PaperSize.A2: (594.0, 420.0),
    PaperSize.A1: (841.0, 594.0),
}


@lru_cache(maxsize=1)
def sans_serif_family() -> str:
    """Return Arial when installed (Windows, macOS), else DejaVu Sans (bundled with matplotlib)."""
    try:
        font_manager.findfont(
            font_manager.FontProperties(family="Arial"), fallback_to_default=False
        )
    except ValueError:
        return "DejaVu Sans"
    return "Arial"


@dataclass(frozen=True, slots=True)
class SheetStyle:
    """Colors (hex), line widths (points) and font sizes (points) of a map sheet."""

    page_color: str = "#e9ecef"
    panel_color: str = "#f8f9fa"
    panel_edge_color: str = "#000000"
    panel_edge_width: float = 1.6
    map_background: str = "#2b2b2b"
    frame_width: float = 1.6
    aoi_color: str = "#ffffff"
    aoi_width: float = 2.4
    aoi_halo_color: str = "#000000"
    aoi_halo_width: float = 4.2
    graticule_color: str = "#ffffff"
    graticule_alpha: float = 0.45
    context_fill: str = "#d9d9d9"
    context_edge: str = "#7f7f7f"
    highlight_fill: str = "#d4271e"
    highlight_edge: str = "#7f0000"
    context_line_color: str = "#f2c14e"
    context_line_width: float = 0.9
    rule_color: str = "#000000"
    muted_text: str = "#555555"
    text_color: str = "#212529"
    title_size: float = 13.0
    subtitle_size: float = 10.5
    heading_size: float = 9.5
    body_size: float = 7.6
    small_size: float = 6.5
    tick_size: float = 7.5
    line_spacing: float = 1.4
    padding_pt: float = 9.0

    def scaled(self, factor: float) -> SheetStyle:
        """Return a copy with font sizes, line widths and padding multiplied by ``factor``."""
        return replace(
            self,
            panel_edge_width=self.panel_edge_width * factor,
            frame_width=self.frame_width * factor,
            aoi_width=self.aoi_width * factor,
            aoi_halo_width=self.aoi_halo_width * factor,
            context_line_width=self.context_line_width * factor,
            title_size=self.title_size * factor,
            subtitle_size=self.subtitle_size * factor,
            heading_size=self.heading_size * factor,
            body_size=self.body_size * factor,
            small_size=self.small_size * factor,
            tick_size=self.tick_size * factor,
            padding_pt=self.padding_pt * factor,
        )

    @property
    def family(self) -> str:
        """Sans-serif family for titles, legend and tick labels."""
        return sans_serif_family()

    @property
    def mono_family(self) -> str:
        """Monospaced family for aligned tables (bundled with matplotlib)."""
        return "DejaVu Sans Mono"


IEF_TR: Final = SheetStyle()
"""The default style, after the v1 maps."""
