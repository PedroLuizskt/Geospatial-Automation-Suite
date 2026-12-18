"""Soil orders of the IBGE BDiA pedology at 1:250,000 (``CREN:PD_ORDEM``).

v1 read the soils from the 1:5,000,000 map; the notes of the report say so,
because the change of scale is what moves the area of each order.
"""

from __future__ import annotations

from typing import Final

from geosuite.domain.vector_themes.base import ClassRule, ColorRule, VectorTheme
from geosuite.domain.vector_themes.ibge import WATER, bdia_source, cren_layer

SOIL_ORDERS: Final = cren_layer("CREN:PD_ORDEM", ("legenda",), page_size=100)
"""SiBCS orders of the 1:250,000 pedology; its polygons are large, hence small pages."""
SOIL_COLORS: Final[tuple[ColorRule, ...]] = (
    ColorRule(r"^argissolo", "#f4a582"),
    ColorRule(r"^cambissolo", "#c8a165"),
    ColorRule(r"^chernossolo", "#6b4f3a"),
    ColorRule(r"^espodossolo", "#b9b0d6"),
    ColorRule(r"^gleissolo", "#7fa9c9"),
    ColorRule(r"^latossolo", "#d6604d"),
    ColorRule(r"^luvissolo", "#e3b505"),
    ColorRule(r"^neossolo", "#ede3b4"),
    ColorRule(r"^nitossolo", "#8c2d04"),
    ColorRule(r"^organossolo", "#4d4d4d"),
    ColorRule(r"^planossolo", "#a6bddb"),
    ColorRule(r"^plintossolo", "#d9a3c6"),
    ColorRule(r"^vertissolo", "#8073ac"),
    ColorRule(r"afloramento|duna|urbana", "#bdbdbd"),
    WATER,
)
SOILS: Final = VectorTheme(
    key="soils",
    title=("SOLOS", "SOILS"),
    product=("Mapa de solos", "Soil map"),
    classes_heading=("ORDENS DE SOLO (SiBCS)", "SOIL ORDERS (SiBCS)"),
    data_label=("Solos", "Soils"),
    source=bdia_source("Pedologia, tipos de solos do Brasil (BDiA)", SOIL_ORDERS),
    layer=SOIL_ORDERS,
    classes=ClassRule(("legenda",)),
    colors=SOIL_COLORS,
    notes=(
        (
            "Ordens do Sistema Brasileiro de Classificação de Solos (SiBCS) no mapeamento de "
            "pedologia do BDiA/IBGE, escala 1:250.000 (camada PD_ORDEM); subordens e "
            "inclusões não aparecem.",
            "Orders of the Brazilian Soil Classification System (SiBCS) in the IBGE BDiA "
            "pedology mapping at 1:250,000 (PD_ORDEM layer); suborders and inclusions are "
            "not shown.",
        ),
        (
            "A v1 usava o mapa de solos 1:5.000.000. Na escala 1:250.000 os polígonos são "
            "cerca de 20 vezes menores em dimensão linear, por isso as áreas por ordem mudam, "
            "sobretudo em municípios pequenos.",
            "v1 used the 1:5,000,000 soil map. At 1:250,000 polygons are about 20 times "
            "smaller in linear size, so the area of each order changes, above all in small "
            "municipalities.",
        ),
    ),
    file_suffix=("solos", "soils"),
)
