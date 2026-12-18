"""Vegetation types (2017) and biome limits of the IBGE BDiA at 1:250,000."""

from __future__ import annotations

from typing import Final

from geosuite.domain.vector_themes.base import ClassRule, ColorRule, VectorTheme
from geosuite.domain.vector_themes.ibge import LEGEND_ORDER, WATER, bdia_source, cren_layer

# -- vegetation -----------------------------------------------------------------

VEGETATION_TYPES: Final = cren_layer(
    "CREN:vegetacao_area_brasil", ("legenda", "leg_sup", "nm_pretet"), page_size=250
)
VEGETATION_COLORS: Final[tuple[ColorRule, ...]] = (
    WATER,
    ColorRule(r"^ap\b", "#f2e394"),
    ColorRule(r"^ag\b", "#f0b65e"),
    ColorRule(r"^ac[a-z]*\b", "#e8933a"),
    ColorRule(r"^ai\b", "#d6b98c"),
    ColorRule(r"^iu\b", "#d7301f"),
    ColorRule(r"^re?\b", "#8c6bb1"),
    ColorRule(r"^vs[a-z]*\b", "#b5d98c"),
    ColorRule(r"^ar\b", "#a9a9a9"),
    ColorRule(r"contato", "#9fd27a"),
    ColorRule(r"^d[a-z]*\b", "#00441b"),
    ColorRule(r"^a[a-z]*\b", "#1b7837"),
    ColorRule(r"^m[a-z]*\b", "#2d6a4f"),
    ColorRule(r"^f[a-z]*\b", "#41ab5d"),
    ColorRule(r"^c[a-z]*\b", "#a1d76a"),
    ColorRule(r"^l[a-z]*\b", "#66c2a4"),
    ColorRule(r"^s[a-z]*\b", "#d9ef8b"),
    ColorRule(r"^t[a-z]*\b", "#e6d98c"),
    ColorRule(r"^e[a-z]*\b", "#f4e8b8"),
    ColorRule(r"^p[a-z]*\b", "#7fcdbb"),
    ColorRule(r"^r[a-z]*\b", "#9e9ac8"),
)
"""Anthropic uses first (pasture, farming, urban, forestry), then the IBGE formation codes."""
VEGETATION: Final = VectorTheme(
    key="vegetation",
    title=("VEGETAÇÃO", "VEGETATION"),
    product=("Mapa de vegetação", "Vegetation map"),
    classes_heading=("TIPOS DE VEGETAÇÃO E USOS", "VEGETATION TYPES AND USES"),
    data_label=("Vegetação", "Vegetation"),
    source=bdia_source("Tipos de vegetação do Brasil (BDiA)", VEGETATION_TYPES, "1:250.000, 2017"),
    layer=VEGETATION_TYPES,
    classes=ClassRule(("legenda", "leg_sup"), strip=LEGEND_ORDER),
    colors=VEGETATION_COLORS,
    secondary=ClassRule(("nm_pretet",), missing="Corpo d'água ou sem informação"),
    secondary_title=("Vegetação pretérita", "Original vegetation"),
    notes=(
        (
            "Mapeamento de vegetação do BDiA/IBGE, escala 1:250.000 (Tipos de Vegetação do "
            "Brasil, 2017): cada polígono recebe a classe dominante, vegetação natural, área "
            "antrópica ou água; as classes secundárias da legenda composta não aparecem.",
            "IBGE BDiA vegetation mapping at 1:250,000 (Vegetation Types of Brazil, 2017): "
            "each polygon takes its dominant class, natural vegetation, human use or water; "
            "the secondary classes of the composite legend are not shown.",
        ),
        (
            "Vegetação pretérita: a formação que existia antes da ocupação, segundo o IBGE "
            "(campo nm_pretet).",
            "Original vegetation: the formation that existed before human occupation, "
            "according to IBGE (nm_pretet attribute).",
        ),
        (
            "A v1 lia este mesmo mapeamento 1:250.000 de um shapefile baixado e corrigido à "
            "mão; as diferenças vêm dessas correções e da edição de 2017.",
            "v1 read this same 1:250,000 mapping from a shapefile downloaded and corrected by "
            "hand; differences come from those corrections and from the 2017 edition.",
        ),
    ),
    file_suffix=("vegetacao", "vegetation"),
)

# -- biomes ---------------------------------------------------------------------

BIOME_LIMITS: Final = cren_layer("CREN:lm_bioma_250", ("bioma",), page_size=10, whole=True)
"""Six polygons of the whole country: read once and reused for every unit."""
BIOME_COLORS: Final[tuple[ColorRule, ...]] = (
    ColorRule(r"amazonia", "#1a7a3c"),
    ColorRule(r"mata atlantica", "#5cb85c"),
    ColorRule(r"cerrado", "#d8c25a"),
    ColorRule(r"caatinga", "#e6a159"),
    ColorRule(r"pampa", "#b8e186"),
    ColorRule(r"pantanal", "#4eb3d3"),
)
BIOMES: Final = VectorTheme(
    key="biomes",
    title=("BIOMAS", "BIOMES"),
    product=("Mapa de biomas", "Biome map"),
    classes_heading=("BIOMAS", "BIOMES"),
    data_label=("Biomas", "Biomes"),
    source=bdia_source("Biomas do Brasil (BDiA)", BIOME_LIMITS),
    layer=BIOME_LIMITS,
    classes=ClassRule(("bioma",)),
    colors=BIOME_COLORS,
    notes=(
        (
            "Limites dos biomas do IBGE na escala 1:250.000 (camada lm_bioma_250 do BDiA), "
            "lidos uma vez para o país inteiro e recortados pela unidade.",
            "IBGE biome limits at 1:250,000 (lm_bioma_250 layer of the BDiA), read once for "
            "the whole country and clipped to the unit.",
        ),
        (
            "A v1 lia os biomas de um shapefile do IBGE baixado à mão.",
            "v1 read the biomes from an IBGE shapefile downloaded by hand.",
        ),
    ),
    file_suffix=("biomas", "biomes"),
)
