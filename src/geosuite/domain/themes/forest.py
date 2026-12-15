"""Forests: primary and secondary forests (NASA/ORNL, 2020) and tree-proximate people (FAO, 2019).

* **Forest types** come from the global 2020 forest classification made for
  IPCC Tier 1 biomass estimates (Hunka et al., 2024): primary forest, young
  secondary forest (up to 20 years) and old secondary forest. It is a
  conservative map: ambiguous pixels and planted forests have no class, so
  only forests are mapped and the rest of the unit stays empty.
* **Tree-proximate people** are the people (2019) living on farmland with at
  least 10% tree cover, or within 500 m or 1 km of it (FAO, *The State of
  the World's Forests 2022*), in people per hectare at 100 m. The report maps
  the 1 km density and totals the four variants over the unit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from geosuite.domain.layers import AssetLayer
from geosuite.domain.periods import Period
from geosuite.domain.statistics import Binning
from geosuite.domain.themes.base import (
    CategoricalTheme,
    ContinuousTheme,
    DataSource,
    Text,
    ThemePlan,
    TotalsPlan,
    Variable,
    VariablePlan,
    flat_legend,
    ranges_legend,
)

FOREST_ASSET: Final = "NASA/ORNL/global_forest_classification_2020/V1"
TPP_ASSET: Final = "FAO/SOFO/1/TPP"

FOREST_TYPES: Final = flat_legend(
    "Classificação florestal de 2020 (NASA/ORNL)",
    {
        1: ("Floresta primária", "Primary forest", "#00441b"),
        2: (
            "Floresta secundária jovem (até 20 anos)",
            "Young secondary forest (up to 20 years)",
            "#a1d99b",
        ),
        3: (
            "Floresta secundária antiga (mais de 20 anos)",
            "Old secondary forest (over 20 years)",
            "#41ab5d",
        ),
    },
)

FOREST_TYPE: Final = CategoricalTheme(
    key="forest-type",
    title=("TIPOLOGIA FLORESTAL (2020)", "FOREST TYPES (2020)"),
    product=(
        "Mapa de florestas primárias e secundárias (2020)",
        "Primary and secondary forest map (2020)",
    ),
    classes_heading=("TIPOS DE FLORESTA", "FOREST TYPES"),
    data_label=("Florestas", "Forests"),
    source=DataSource(
        publisher="NASA ORNL DAAC",
        dataset="Global 2020 Forest Classification for IPCC Tier 1",
        edition="V1",
        uri=FOREST_ASSET,
        license="Public domain",
        reference_url="https://doi.org/10.3334/ORNLDAAC/2345",
    ),
    legend=FOREST_TYPES,
    notes=(
        (
            "Classificação de 2020 em floresta primária, secundária jovem (até 20 anos) e "
            "secundária antiga, feita para estimativas Tier 1 de biomassa do IPCC "
            "(Hunka et al., 2024).",
            "2020 classification into primary, young secondary (up to 20 years) and old "
            "secondary forest, made for IPCC Tier 1 biomass estimates (Hunka et al., 2024).",
        ),
        (
            "Estimativa conservadora: pixels ambíguos e plantios florestais ficam sem classe, "
            "por isso a área de floresta é menor que em outros mapas.",
            "Conservative estimate: ambiguous pixels and planted forests have no class, so the "
            "forest area is smaller than in other maps.",
        ),
    ),
    file_suffix=("tipologia_florestal", "forest_types"),
    covers_unit=False,
    coverage_label=("Área de floresta", "Forest area"),
    layer=AssetLayer(
        asset_id=FOREST_ASSET, select=("classification",), mosaic=True, native_scale_m=30.0
    ),
)
"""Primary, young secondary and old secondary forests in 2020."""

TPP_BANDS: Final = ("TPP_1km", "TPP_500m", "TPP_1km_cropland", "TPP_500m_cropland")
TPP_NAMES: Final[tuple[Text, ...]] = (
    (
        "A até 1 km de terras agrícolas com árvores",
        "Within 1 km of farmland with trees",
    ),
    (
        "A até 500 m de terras agrícolas com árvores",
        "Within 500 m of farmland with trees",
    ),
    ("A até 1 km de lavouras com árvores", "Within 1 km of cropland with trees"),
    ("A até 500 m de lavouras com árvores", "Within 500 m of cropland with trees"),
)
TPP_BREAKS: Final = (0.05, 1.0, 5.0, 10.0, 25.0, 50.0)
TPP_CLASSES: Final[tuple[Text, ...]] = (
    ("Menos de 0,05 por ha", "Under 0.05 per ha"),
    ("0,05 a 1 por ha", "0.05 to 1 per ha"),
    ("1 a 5 por ha", "1 to 5 per ha"),
    ("5 a 10 por ha", "5 to 10 per ha"),
    ("10 a 25 por ha", "10 to 25 per ha"),
    ("25 a 50 por ha", "25 to 50 per ha"),
    ("50 ou mais por ha", "50 or more per ha"),
)
TPP_COLORS: Final = ("#fff5f0", "#fee0d2", "#fcbba1", "#fc9272", "#fb6a4a", "#de2d26", "#a50f15")


@dataclass(frozen=True, kw_only=True)
class TreeProximatePeopleTheme(ContinuousTheme):
    """Density of tree-proximate people mapped; the four variants totalled.

    Attributes:
        asset_id: Image collection (tiles mosaicked).
        bands: The variants, the mapped one first.
        names: Name of each variant.
    """

    asset_id: str
    bands: tuple[str, ...]
    names: tuple[Text, ...]

    def _layer(self, bands: tuple[str, ...]) -> AssetLayer:
        return AssetLayer(asset_id=self.asset_id, select=bands, mosaic=True, native_scale_m=100.0)

    def plan(self, period: Period | None) -> ThemePlan:
        """The first variant mapped (exact total); every variant totalled."""
        del period
        totals = TotalsPlan(
            layer=self._layer(self.bands), names=self.names, unit=("pessoas", "people")
        )
        return ThemePlan.continuous(
            VariablePlan(self.variable, self._layer(self.bands[:1]), exact=True),
            self.breaks,
            totals=totals,
        )


TREE_PROXIMATE_PEOPLE: Final = TreeProximatePeopleTheme(
    key="tree-proximate-people",
    title=("PESSOAS PRÓXIMAS A ÁRVORES (2019)", "TREE-PROXIMATE PEOPLE (2019)"),
    product=(
        "Mapa de pessoas próximas a árvores em terras agrícolas (2019)",
        "Map of people near trees on farmland (2019)",
    ),
    classes_heading=("PESSOAS POR HECTARE (ATÉ 1 km)", "PEOPLE PER HECTARE (WITHIN 1 km)"),
    data_label=("População", "Population"),
    source=DataSource(
        publisher="FAO",
        dataset="Tree Proximate People",
        edition="TPP 1.0",
        uri=TPP_ASSET,
        license="CC BY 4.0",
        reference_url="https://www.fao.org/documents/card/en/c/cb9360en",
    ),
    legend=ranges_legend(
        "Pessoas próximas a árvores por hectare (FAO)",
        TPP_BREAKS,
        TPP_COLORS,
        unit="",
        decimals=2,
        names=TPP_CLASSES,
    ),
    notes=(
        (
            "Pessoas (2019) que vivem em terras agrícolas com pelo menos 10% de cobertura "
            "arbórea ou a até 1 km (ou 500 m) delas, em pixels de 100 m (FAO, State of the "
            "World's Forests 2022).",
            "People (2019) living on farmland with at least 10% tree cover or within 1 km (or "
            "500 m) of it, in 100 m pixels (FAO, The State of the World's Forests 2022).",
        ),
        (
            "Totais = soma de pessoas/ha x área real de cada pixel.",
            "Totals = sum of people/ha x the true area of each pixel.",
        ),
    ),
    file_suffix=("pessoas_arvores", "tree_proximate_people"),
    covers_unit=False,
    coverage_label=("Área com dado", "Area with data"),
    summary_charts=("classes", "totals"),
    variable=Variable(
        key="tree_proximate_people",
        name=("Pessoas próximas a árvores (até 1 km)", "Tree-proximate people (within 1 km)"),
        unit="pessoas/ha",
        unit_en="people/ha",
        decimals=2,
        binning=Binning(origin=0.0, width=0.05, count=2000),
        total_unit=("pessoas", "people"),
    ),
    breaks=TPP_BREAKS,
    asset_id=TPP_ASSET,
    bands=TPP_BANDS,
    names=TPP_NAMES,
)
"""People near trees on farmland, 2019."""
