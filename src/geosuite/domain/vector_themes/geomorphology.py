"""Geomorphological units and landforms of the IBGE BDiA at 1:250,000."""

from __future__ import annotations

from typing import Final

from geosuite.domain.vector_themes.base import ClassRule, VectorTheme
from geosuite.domain.vector_themes.ibge import WATER, bdia_source, cren_layer

GEOMORPHOLOGY_UNITS: Final = cren_layer(
    "CREN:Geomorfologia_area_Brasil",
    ("leg_sup", "nm_unidade", "nm_regiao", "nm_dominio", "categoria"),
    page_size=250,
)
GEOMORPHOLOGY: Final = VectorTheme(
    key="geomorphology",
    title=("GEOMORFOLOGIA", "GEOMORPHOLOGY"),
    product=("Mapa geomorfológico", "Geomorphological map"),
    classes_heading=("UNIDADES GEOMORFOLÓGICAS", "GEOMORPHOLOGICAL UNITS"),
    data_label=("Geomorfologia", "Geomorphology"),
    source=bdia_source("Geomorfologia do Brasil (BDiA)", GEOMORPHOLOGY_UNITS),
    layer=GEOMORPHOLOGY_UNITS,
    classes=ClassRule(("leg_sup", "nm_unidade")),
    colors=(WATER,),
    secondary=ClassRule(("categoria",), missing="Corpo d'água ou sem modelado"),
    secondary_title=("Modelados do relevo", "Landforms"),
    notes=(
        (
            "Unidades geomorfológicas do mapeamento do BDiA/IBGE, escala 1:250.000; o "
            "segundo gráfico agrupa os mesmos polígonos pelo modelado (campo categoria).",
            "Geomorphological units of the IBGE BDiA mapping at 1:250,000; the second chart "
            "groups the same polygons by landform (categoria attribute).",
        ),
        (
            "A v1 lia este mesmo mapeamento 1:250.000 de um shapefile baixado e corrigido à "
            "mão; as diferenças vêm dessas correções e das revisões publicadas pelo IBGE.",
            "v1 read this same 1:250,000 mapping from a shapefile downloaded and corrected by "
            "hand; differences come from those corrections and from IBGE revisions.",
        ),
    ),
    file_suffix=("geomorfologia", "geomorphology"),
)
