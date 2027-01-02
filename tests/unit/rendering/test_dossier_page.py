from __future__ import annotations

import logging

import pytest
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.text import Text

from geosuite.rendering.dossier import (
    MAX_SCALE,
    MIN_SCALE,
    ZEBRA_COLOR,
    ContentsRow,
    contents_layout,
    render_contents,
)
from geosuite.rendering.labels import Language
from geosuite.rendering.layout import MapSheet, SidePanel
from geosuite.rendering.panels import TitlePanel
from geosuite.rendering.styles import PaperSize

ROWS = (
    ContentsRow("Localização", "2", "IBGE, Malha municipal", "1.435,7 km² e 289,4 km de perímetro"),
    ContentsRow("Declividade", "3-4", "NASA NASADEM_HGT v001", "predomina Ondulado (33,0%)"),
    ContentsRow("Vegetação", "—", "IBGE BDiA", "não gerado: HTTP 503", missing=True),
    ContentsRow("Hidrografia", "5-6", "ANA BHO 2017 5k", "1.234,5 km de rede"),
)


def texts(figure: Figure) -> list[Text]:
    return list(figure.axes[0].texts)


def words(figure: Figure) -> list[str]:
    return [item.get_text() for item in texts(figure)]


def test_the_contents_list_every_section_with_its_pages() -> None:
    sheet = MapSheet(PaperSize.A4)
    title = SidePanel(TitlePanel("DOSSIÊ TERRITORIAL", ("Juiz de Fora/MG",)), grow=1.0)
    figure, layout = render_contents(ROWS, sheet, [title])
    assert layout.complete
    assert layout.shown == layout.total == 4
    assert layout.scale == MAX_SCALE  # few rows: the text grows
    assert layout == contents_layout(ROWS, sheet)
    found = words(figure)
    assert found[:2] == ["SUMÁRIO", "Páginas do PDF, contadas a partir deste sumário."]
    assert found[2:6] == ["PÁGS.", "TEMA", "FONTE", "DESTAQUE"]
    assert found[6:9] == ["2", "Localização", "IBGE, Malha municipal"]
    assert "DOSSIÊ TERRITORIAL" in found
    assert "O sumário continua no JSON do dossiê." not in found
    styles = {item.get_text(): item for item in texts(figure)}
    assert styles["Declividade"].get_fontweight() == "bold"
    assert styles["Vegetação"].get_fontstyle() == "italic"
    assert styles["Vegetação"].get_fontweight() == "normal"
    assert styles["não gerado: HTTP 503"].get_fontstyle() == "italic"
    zebra = to_rgba(ZEBRA_COLOR)
    rectangles = [item for item in figure.axes[0].patches if isinstance(item, Rectangle)]
    bands = [item for item in rectangles if item.get_facecolor() == zebra]
    assert len(bands) == 2  # every second row


def test_long_contents_shrink_then_stop_with_a_note(caplog: pytest.LogCaptureFixture) -> None:
    sheet = MapSheet(PaperSize.A4, lang=Language.EN)
    rows = [
        ContentsRow(f"Theme {index}", str(index), "Source", "A long fact " * 6)
        for index in range(60)
    ]
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        figure, layout = render_contents(rows, sheet, [])
    assert not layout.complete
    assert layout.scale == MIN_SCALE
    assert 0 < layout.shown < 60
    found = words(figure)
    assert found[:2] == ["CONTENTS", "Pages of the PDF, counted from these contents."]
    assert found[-1] == "The contents go on in the JSON of the dossier."
    assert f"Theme {layout.shown - 1}" in found
    assert f"Theme {layout.shown}" not in found
    assert f"list {layout.shown} of 60 sections" in caplog.text


def test_a_table_that_just_does_not_fit_shrinks_and_fits() -> None:
    sheet = MapSheet(PaperSize.A4)
    rows = [ContentsRow(f"Tema {index}", str(index), "Fonte", "Fato") for index in range(30)]
    layout = contents_layout(rows, sheet)
    assert layout.complete
    assert MIN_SCALE < layout.scale < MAX_SCALE
