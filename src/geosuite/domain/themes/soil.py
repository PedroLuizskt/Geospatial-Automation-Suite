"""Soil: textural group and organic carbon stock, from MapBiomas Solo Collection 3 (beta).

MapBiomas Solo maps soil properties of Brazil at 30 m from field samples of
the SoilData repository and random forests trained on Earth Engine.
Collection 3 (December 2025) publishes:

* the **textural group** of the Brazilian soil classification (SiBCS: sandy,
  medium, clayey, very clayey, silty and coarse fragments) for six depth
  intervals; the reports use 0-30 cm;
* the **organic carbon stock** of the 0-30 cm layer, one map a year from 1985
  to 2024, in tonnes per hectare (v1 used Collection 2.1).

The textural group is stored as one image per depth (or one band per depth,
depending on the release); the recipe names the depth with ``pick`` and the
Earth Engine adapter finds it either way.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final

from geosuite.domain.layers import AssetLayer
from geosuite.domain.periods import Period, decade_years, parse_year_spec
from geosuite.domain.statistics import Binning
from geosuite.domain.themes.base import (
    CategoricalTheme,
    ContinuousTheme,
    DataSource,
    SeriesPlan,
    ThemePlan,
    Variable,
    VariablePlan,
    flat_legend,
    ranges_legend,
)

SOIL_ROOT: Final = (
    "projects/mapbiomas-public/assets/brazil/soil/collection3/mapbiomas_brazil_collection3_soil_"
)
SOIL_REFERENCE: Final = "https://brasil.mapbiomas.org/en/dados-mapbiomas-solo/"
TEXTURE_ASSET: Final = f"{SOIL_ROOT}textural_group_v1"
TEXTURE_DEPTH: Final = "000_030"
CARBON_ASSET: Final = f"{SOIL_ROOT}carbon_v1"
CARBON_FIRST_YEAR: Final = 1985
CARBON_LAST_YEAR: Final = 2024
CARBON_BAND: Final = "carbon_{year}"

TEXTURE_GROUPS: Final = flat_legend(
    "Grupamento textural (0-30 cm) - MapBiomas Solo Coleção 3",
    {
        1: ("Fragmentos grossos", "Coarse fragments", "#707070"),
        2: ("Muito argilosa", "Very clayey", "#a83800"),
        3: ("Argilosa", "Clayey", "#aa8686"),
        4: ("Siltosa", "Silty", "#b5d6ae"),
        5: ("Arenosa", "Sandy", "#fffe73"),
        6: ("Média", "Medium (loamy)", "#d7c5a5"),
    },
)
"""Pixel values and colors of the MapBiomas Platform legend of the textural group."""

SOIL_TEXTURE: Final = CategoricalTheme(
    key="soil-texture",
    title=("TEXTURA DO SOLO", "SOIL TEXTURE"),
    product=("Mapa de grupamento textural do solo (0-30 cm)", "Soil textural group map (0-30 cm)"),
    classes_heading=("GRUPAMENTO TEXTURAL (0-30 cm)", "TEXTURAL GROUP (0-30 cm)"),
    data_label=("Solo", "Soil"),
    source=DataSource(
        publisher="MapBiomas",
        dataset="Solo - grupamento textural (30 m)",
        edition="Coleção 3 beta",
        uri=TEXTURE_ASSET,
        license="CC BY 4.0",
        reference_url=SOIL_REFERENCE,
    ),
    legend=TEXTURE_GROUPS,
    notes=(
        (
            "Grupamento textural da camada de 0 a 30 cm (SiBCS, Santos et al., 2018), derivado "
            "dos teores de areia, silte e argila do MapBiomas Solo Coleção 3 (beta, 30 m).",
            "Textural group of the 0-30 cm layer (Brazilian soil classification, Santos et al., "
            "2018), from the sand, silt and clay maps of MapBiomas Soil Collection 3 (beta, 30 m).",
        ),
        (
            "Áreas sem solo mapeado (água, áreas urbanas e afloramentos) ficam sem classe.",
            "Areas without mapped soil (water, urban areas and rock outcrops) have no class.",
        ),
    ),
    file_suffix=("textura_solo", "soil_texture"),
    layer=AssetLayer(asset_id=TEXTURE_ASSET, pick=TEXTURE_DEPTH, native_scale_m=30.0),
)
"""Textural group of the 0-30 cm layer."""

CARBON_BREAKS: Final = (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0)
CARBON_COLORS: Final = (
    "#ffffe5",
    "#fff7bc",
    "#fee391",
    "#fec44f",
    "#fe9929",
    "#ec7014",
    "#cc4c02",
    "#993404",
    "#662506",
)
"""Intervals and colors of the MapBiomas Solo Collection 3 legend."""
CARBON_VARIABLE: Final = Variable(
    key="soil_carbon",
    name=("Estoque de carbono orgânico do solo", "Soil organic carbon stock"),
    unit="t/ha",
    decimals=1,
    binning=Binning(origin=0.0, width=1.0, count=400),
    total_unit=("t", "t"),
)
"""Stock in t/ha (integers on Earth Engine), in bins of 1 t/ha up to 400 t/ha."""


@dataclass(frozen=True, kw_only=True)
class SoilCarbonTheme(ContinuousTheme):
    """Organic carbon stock: the map of the last year of the period, the series of every year.

    Attributes:
        asset_id: Image with one band per year.
        band_template: Band name with a ``{year}`` placeholder.
        first_year: First mapped year.
        last_year: Last mapped year.
    """

    asset_id: str
    band_template: str
    first_year: int
    last_year: int

    def _years(self) -> tuple[int, ...]:
        return decade_years(self.first_year, self.last_year)

    def default_period(self, today: date) -> Period:
        """One year per decade, ending with the last mapped year."""
        del today
        return Period(years=self._years())

    def parse_period(self, spec: str, today: date) -> Period:
        """Years as for land cover: ``1985,2000,2024``, ``1985-2024:5``, ``all``, ``last``..."""
        del today
        years = parse_year_spec(
            spec,
            first=self.first_year,
            last=self.last_year,
            default=self._years(),
            name=f"{self.source.publisher} {self.source.edition}",
        )
        return Period(years=years)

    def _layer(self, years: tuple[int, ...]) -> AssetLayer:
        bands = tuple(self.band_template.format(year=year) for year in years)
        return AssetLayer(asset_id=self.asset_id, select=bands, native_scale_m=30.0)

    def plan(self, period: Period | None) -> ThemePlan:
        """The last year mapped and totalled; every year of the period as a series."""
        chosen = period or Period(years=self._years())
        series = SeriesPlan(
            key="stock",
            title=("Estoque médio por ano (t/ha)", "Mean stock per year (t/ha)"),
            variable=self.variable,
            layer=self._layer(chosen.years),
            labels=tuple((str(year), str(year)) for year in chosen.years),
        )
        return ThemePlan.continuous(
            VariablePlan(self.variable, self._layer((chosen.last,)), exact=True),
            self.breaks,
            series=(series,),
        )


SOIL_CARBON: Final = SoilCarbonTheme(
    key="soil-carbon",
    title=("CARBONO ORGÂNICO DO SOLO", "SOIL ORGANIC CARBON"),
    product=(
        "Mapa de estoque de carbono orgânico do solo (0-30 cm)",
        "Soil organic carbon stock map (0-30 cm)",
    ),
    classes_heading=("ESTOQUE DE CARBONO (0-30 cm)", "CARBON STOCK (0-30 cm)"),
    data_label=("Carbono do solo", "Soil carbon"),
    source=DataSource(
        publisher="MapBiomas",
        dataset="Solo - estoque de carbono orgânico 0-30 cm (30 m)",
        edition="Coleção 3 beta",
        uri=CARBON_ASSET,
        license="CC BY 4.0",
        reference_url=SOIL_REFERENCE,
    ),
    legend=ranges_legend(
        "Estoque de carbono orgânico do solo - MapBiomas Solo Coleção 3",
        CARBON_BREAKS,
        CARBON_COLORS,
        unit="t/ha",
        decimals=0,
    ),
    notes=(
        (
            "Estoque de carbono orgânico do solo na camada de 0 a 30 cm, em t/ha, dos mapas "
            "anuais do MapBiomas Solo Coleção 3 (beta, 1985-2024, 30 m).",
            "Soil organic carbon stock of the 0-30 cm layer, in t/ha, from the annual maps of "
            "MapBiomas Soil Collection 3 (beta, 1985-2024, 30 m).",
        ),
        (
            "O mapa mostra o último ano do período; o estoque total soma t/ha x área real de "
            "cada pixel, e as médias são ponderadas pela área.",
            "The map shows the last year of the period; the total stock adds t/ha x the true "
            "area of each pixel, and means are weighted by area.",
        ),
    ),
    file_suffix=("carbono_solo", "soil_carbon"),
    summary_charts=("classes", "series:stock"),
    period_help=(
        "Years of the series, the map shows the last: '1985,2005,2024', '1985-2024:5', "
        "'all', 'last' or 'default' (one per decade and 2024)."
    ),
    variable=CARBON_VARIABLE,
    breaks=CARBON_BREAKS,
    asset_id=CARBON_ASSET,
    band_template=CARBON_BAND,
    first_year=CARBON_FIRST_YEAR,
    last_year=CARBON_LAST_YEAR,
)
"""Organic carbon stock of the 0-30 cm layer, 1985-2024."""
