"""MapBiomas Brasil land use and land cover, Collection 11 (1985-2025, 30 m).

The legend reproduces the publisher's ``legend_code_mapbiomas_brazil_collection_11.csv``
(codes, Portuguese and English names, colors, as published on 13/08/2026,
typos included); ``tests/unit/domain/test_mapbiomas.py`` compares it with the
recorded copy of that file. Level-1 groups follow the Collection 11 legend
hierarchy: Forest, Herbaceous or Shrubby Vegetation, Farming, Non Vegetated
Area and Water. Forest and Herbaceous or Shrubby Vegetation are the native
vegetation of the MapBiomas reports.

Pixel value 0 means "not mapped" (outside Brazil or no valid observation).
"""

from __future__ import annotations

from typing import Final

from geosuite.domain.datasets import ClassificationDataset, ClassLegend, legend_from_rows

FOREST: Final = 1
HERBACEOUS: Final = 10
FARMING: Final = 14
NON_VEGETATED: Final = 22
WATER: Final = 26
NATIVE_VEGETATION_GROUPS: Final = frozenset({FOREST, HERBACEOUS})
NOT_MAPPED: Final = 0

_GROUPS: Final[dict[int, tuple[str, str, str]]] = {
    FOREST: ("Floresta", "Forest", "#1f8d49"),
    HERBACEOUS: (
        "Vegetação Herbácea e Arbustiva",
        "Herbaceous or Shrubby Vegetation",
        "#d6bc74",
    ),
    FARMING: ("Agropecuária", "Farming", "#ffefc3"),
    NON_VEGETATED: ("Área não Vegetada", "Non vegetated area", "#d4271e"),
    WATER: ("Corpo D'água", "Water", "#2532e4"),
}

_CLASSES_C11: Final[dict[int, tuple[str, str, str, int]]] = {
    3: ("Formação Florestal", "Forest Formation", "#1f8d49", FOREST),
    6: ("Floresta Alagável", "Floodable Forest", "#007785", FOREST),
    4: ("Formação Savânica", "Savanna Formation", "#7dc975", FOREST),
    7: ("Savana Alagada (beta)", "Flooded Savanna (beta)", "#228c70", FOREST),
    5: ("Mangue", "Mangrove", "#04381d", FOREST),
    49: ("Restinga Arbórea", "Wooded Sandbank Vegetation", "#02d659", FOREST),
    12: ("Formação Campestre", "Grassland Formation", "#d6bc74", HERBACEOUS),
    77: (
        "Formação Herbáceo Arbustiva",
        "Herbaceous and Shrub Formation",
        "#86b074",
        HERBACEOUS,
    ),
    11: ("Campo Alagado e Área Pantanosa", "Wetland", "#519799", HERBACEOUS),
    84: ("Marismas (beta)", "Salt Marsh (beta)", "#81dbbf", HERBACEOUS),
    50: (
        "Restinga Herbácea ou Arbustiva",
        "Herbaceous Sandbank Vegetation",
        "#ffaa5f",
        HERBACEOUS,
    ),
    32: ("Apicum", "Hypersaline Tidal Flat", "#fc8114", HERBACEOUS),
    29: ("Afloramento Rochoso", "Rocky Outrcrop", "#ad5100", HERBACEOUS),
    15: ("Pastagem", "Pasture", "#edde8e", FARMING),
    39: ("Soja", "Soybean", "#f5b3c8", FARMING),
    20: ("Cana", "Sugar cane", "#db7093", FARMING),
    40: ("Arroz", "Rice", "#c71585", FARMING),
    62: ("Algodão (beta)", "Cotton (beta)", "#ff69b4", FARMING),
    41: ("Outras Lavouras Temporárias", "Other Temporary Crops", "#f54ca9", FARMING),
    46: ("Café", "Coffe", "#d68fe2", FARMING),
    47: ("Citrus", "Citrus", "#9932cc", FARMING),
    35: ("Dendê", "Palm Oil", "#9065d0", FARMING),
    48: ("Outras Lavouras Perenes", "Other Perennial Crops", "#e6ccff", FARMING),
    9: ("Silvicultura", "Forest Plantation", "#7a5900", FARMING),
    21: ("Mosaico de usos", "Mosaic of Uses", "#ffefc3", FARMING),
    23: ("Praia, Duna e Areal", "Beach, Dune and Sand Spot", "#ffa07a", NON_VEGETATED),
    24: ("Área Urbanizada", "Urban Area", "#d4271e", NON_VEGETATED),
    30: ("Mineração", "Mining", "#9c0027", NON_VEGETATED),
    75: ("Usina Fotovoltaica", "Photovoltaic Power Plant", "#757272", NON_VEGETATED),
    91: ("Parque eólico (beta)", "Wind farm (beta)", "#403d3e", NON_VEGETATED),
    25: ("Outras Área não Vegetadas", "Other non Vegetated Areas", "#db4d4f", NON_VEGETATED),
    33: ("Rio, Lago e Oceano", "River, Lake and Ocean", "#2532e4", WATER),
    31: ("Aquicultura", "Aquaculture", "#091077", WATER),
}

LEGEND_C11: Final[ClassLegend] = legend_from_rows(
    "Cobertura e uso da terra - MapBiomas Brasil Coleção 11", _CLASSES_C11, _GROUPS
)

LULC_C11: Final = ClassificationDataset(
    key="mapbiomas-brazil-lulc-c11",
    publisher="MapBiomas",
    title="Cobertura e uso da terra (30 m)",
    edition="Coleção 11",
    asset_id=(
        "projects/mapbiomas-public/assets/brazil/lulc/collection11/"
        "mapbiomas_brazil_collection11_coverage_v3"
    ),
    band_template="classification_{year}",
    first_year=1985,
    last_year=2025,
    scale_m=30.0,
    legend=LEGEND_C11,
    license="CC BY 4.0",
    reference_url=(
        "https://brasil.mapbiomas.org/iniciativas-e-produtos/cobertura-e-uso-da-terra/"
        "cobertura-30m/cobertura/"
    ),
)
"""Collection 11 (August 2026): one image, bands ``classification_1985`` to ``_2025``."""
