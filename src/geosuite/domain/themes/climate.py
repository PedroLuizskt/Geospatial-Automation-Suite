"""Climate: mean annual precipitation (CHIRPS v3) and daytime land surface temperature (MODIS).

Both themes reduce an image collection over a period of whole years on Earth
Engine (:class:`~geosuite.domain.layers.CompositeLayer`):

* **precipitation** adds the pentads of CHIRPS v3 (0.05°, 1981 onwards) of
  each year; the map shows the mean of the yearly totals of the period, and
  the summary the monthly climatology and the total of each year. v1 read
  regional rasters of undocumented origin;
* **land surface temperature** averages the 8-day composites of MOD11A2 v6.1
  (1 km, Terra's daytime overpass, 2001-2022), in °C. Terra crossed the
  equator around 10:30 until 2022; its orbit then drifted toward 9:00 (late
  2025), which cools daytime temperatures for reasons unrelated to climate,
  so the theme stops in 2022. v1 read a local raster of 2015-2024.

The default period is the last 30 complete years for rainfall (a climate
normal) and the ten years up to 2022 for surface temperature;
``--period 1991-2020`` chooses another.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final

from geosuite.domain.layers import CompositeLayer, Grouping, Statistic
from geosuite.domain.periods import Period, last_complete_year, parse_year_range
from geosuite.domain.statistics import Binning
from geosuite.domain.themes.base import (
    MONTH_NAMES,
    ContinuousTheme,
    DataSource,
    SeriesPlan,
    Text,
    ThemePlan,
    Variable,
    VariablePlan,
    ranges_legend,
)

CHIRPS_V3: Final = "UCSB-CHC/CHIRPS/V3/PENTAD"
MOD11A2: Final = "MODIS/061/MOD11A2"
PERIOD_HELP: Final = (
    "Range of whole years, e.g. '1991-2020' (default: the last {years} complete years)."
)
TERRA_LAST_YEAR: Final = 2022
"""Last year before Terra's overpass drifted from about 10:30 toward 9:00."""


@dataclass(frozen=True, kw_only=True)
class ClimateTheme(ContinuousTheme):
    """A variable of an image collection reduced over whole years.

    Attributes:
        collection_id: Image collection.
        band: Band read from each image.
        statistic: ``"total"`` (sum of the images of a year) or ``"mean"``.
        multiply: Scale factor of the values.
        add: Offset of the values (means only).
        native_scale_m: Pixel size of the collection.
        images_per_year: About how many images a year has.
        first_year: First complete year of the collection.
        last_year: Last year fit for the theme (``None``: up to the last complete year).
        default_length: Years of the default period.
        monthly: Unit and decimals of the monthly values.
        annual_title: Title of the series of years.
        monthly_title: Title of the monthly climatology.
    """

    collection_id: str
    band: str
    statistic: Statistic
    multiply: float = 1.0
    add: float = 0.0
    native_scale_m: float
    images_per_year: int
    first_year: int
    last_year: int | None = None
    default_length: int
    monthly: Variable
    annual_title: Text
    monthly_title: Text

    def _name(self) -> str:
        return f"{self.source.publisher} {self.source.dataset}"

    def _last(self, today: date) -> int:
        """The last complete year, or :attr:`last_year` if earlier."""
        last = last_complete_year(today)
        return last if self.last_year is None else min(last, self.last_year)

    def default_period(self, today: date) -> Period:
        """The last :attr:`default_length` years up to :meth:`_last`."""
        last = self._last(today)
        return Period.span(max(self.first_year, last - self.default_length + 1), last)

    def parse_period(self, spec: str, today: date) -> Period:
        """A range of whole years, ``"1991-2020"``, up to :meth:`_last`."""
        first, last = parse_year_range(
            spec, first=self.first_year, last=self._last(today), name=self._name()
        )
        return Period.span(first, last)

    def _composite(self, period: Period, grouping: Grouping) -> CompositeLayer:
        return CompositeLayer(
            collection_id=self.collection_id,
            band=self.band,
            first_year=period.first,
            last_year=period.last,
            statistic=self.statistic,
            grouping=grouping,
            multiply=self.multiply,
            add=self.add,
            native_scale_m=self.native_scale_m,
            images_per_year=self.images_per_year,
        )

    def plan(self, period: Period | None) -> ThemePlan:
        """The mean of the period mapped; the monthly climatology and each year as series."""
        chosen = period or Period(years=(self.first_year,))
        monthly = SeriesPlan(
            key="monthly",
            title=self.monthly_title,
            variable=self.monthly,
            layer=self._composite(chosen, "month"),
            labels=MONTH_NAMES,
        )
        annual = SeriesPlan(
            key="annual",
            title=self.annual_title,
            variable=self.variable,
            layer=self._composite(chosen, "year"),
            labels=tuple((str(year), str(year)) for year in chosen.years),
        )
        return ThemePlan.continuous(
            VariablePlan(self.variable, self._composite(chosen, "period")),
            self.breaks,
            series=(monthly, annual),
        )


PRECIPITATION_BREAKS: Final = (
    800.0,
    1000.0,
    1200.0,
    1400.0,
    1600.0,
    1800.0,
    2000.0,
    2200.0,
    2400.0,
)
PRECIPITATION_COLORS: Final = (
    "#d73027",
    "#f46d43",
    "#fdae61",
    "#fee090",
    "#ffffbf",
    "#e0f3f8",
    "#abd9e9",
    "#74add1",
    "#4575b4",
    "#313695",
)
"""The classes and colors of the v1 precipitation maps (dry red to wet blue)."""

PRECIPITATION: Final = ClimateTheme(
    key="precipitation",
    title=("PRECIPITAÇÃO MÉDIA ANUAL", "MEAN ANNUAL PRECIPITATION"),
    product=("Mapa de precipitação média anual", "Mean annual precipitation map"),
    classes_heading=("PRECIPITAÇÃO MÉDIA ANUAL", "MEAN ANNUAL PRECIPITATION"),
    data_label=("Precipitação", "Precipitation"),
    source=DataSource(
        publisher="UCSB Climate Hazards Center",
        dataset="CHIRPS Pentad",
        edition="v3.0",
        uri=CHIRPS_V3,
        license="Public domain",
        reference_url="https://doi.org/10.15780/G2JQ0P",
    ),
    legend=ranges_legend(
        "Precipitação média anual (mm)",
        PRECIPITATION_BREAKS,
        PRECIPITATION_COLORS,
        unit="mm",
        decimals=0,
    ),
    notes=(
        (
            "Total de cada ano = soma das pêntadas do CHIRPS v3; o mapa e as estatísticas "
            "mostram a média dos totais anuais do período.",
            "Each year's total = sum of the CHIRPS v3 pentads; the map and the statistics show "
            "the mean of the yearly totals of the period.",
        ),
        (
            "Climatologia mensal = média, entre os anos do período, do total de cada mês.",
            "Monthly climatology = mean, over the years of the period, of each month's total.",
        ),
        (
            "Grade de 0,05° (cerca de 5,5 km): unidades pequenas têm poucos pixels.",
            "0.05° grid (about 5.5 km): small units have few pixels.",
        ),
    ),
    file_suffix=("precipitacao", "precipitation"),
    summary_charts=("series:monthly", "series:annual"),
    period_help=PERIOD_HELP.format(years=30),
    variable=Variable(
        key="precipitation",
        name=("Precipitação média anual", "Mean annual precipitation"),
        unit="mm",
        decimals=0,
        binning=Binning(origin=0.0, width=10.0, count=600),
    ),
    breaks=PRECIPITATION_BREAKS,
    collection_id=CHIRPS_V3,
    band="precipitation",
    statistic="total",
    native_scale_m=5566.0,
    images_per_year=72,
    first_year=1981,
    default_length=30,
    monthly=Variable(
        key="monthly_precipitation",
        name=("Precipitação mensal", "Monthly precipitation"),
        unit="mm",
        decimals=0,
        binning=Binning(origin=0.0, width=5.0, count=400),
    ),
    annual_title=("Precipitação total de cada ano (mm)", "Total precipitation of each year (mm)"),
    monthly_title=("Precipitação média mensal (mm)", "Mean monthly precipitation (mm)"),
)
"""Mean annual precipitation, CHIRPS v3."""

TEMPERATURE_BREAKS: Final = (18.0, 21.0, 24.0, 27.0, 30.0, 33.0, 36.0, 39.0)
TEMPERATURE_COLORS: Final = (
    "#313695",
    "#4575b4",
    "#74add1",
    "#abd9e9",
    "#fee090",
    "#fdae61",
    "#f46d43",
    "#d73027",
    "#a50026",
)

SURFACE_TEMPERATURE: Final = ClimateTheme(
    key="surface-temperature",
    title=("TEMPERATURA DE SUPERFÍCIE", "LAND SURFACE TEMPERATURE"),
    product=(
        "Mapa de temperatura média diurna da superfície",
        "Mean daytime land surface temperature map",
    ),
    classes_heading=("TEMPERATURA MÉDIA DIURNA (°C)", "MEAN DAYTIME TEMPERATURE (°C)"),
    data_label=("Temperatura de superfície", "Surface temperature"),
    source=DataSource(
        publisher="NASA LP DAAC",
        dataset="MOD11A2 Terra Land Surface Temperature/Emissivity 8-Day 1 km",
        edition="v6.1",
        uri=MOD11A2,
        license="Public domain",
        reference_url="https://doi.org/10.5067/MODIS/MOD11A2.061",
    ),
    legend=ranges_legend(
        "Temperatura média diurna da superfície (°C)",
        TEMPERATURE_BREAKS,
        TEMPERATURE_COLORS,
        unit="°C",
        decimals=0,
    ),
    notes=(
        (
            "Média dos compostos de 8 dias do MOD11A2 v6.1 (LST_Day_1km, passagem diurna do "
            "satélite Terra), em °C (valor x 0,02 - 273,15).",
            "Mean of the MOD11A2 v6.1 8-day composites (LST_Day_1km, Terra's daytime overpass), "
            "in °C (value x 0.02 - 273.15).",
        ),
        (
            "O Terra cruzava o equador por volta das 10h30 até 2022; depois sua órbita derivou "
            "e a passagem chegou perto das 9h no fim de 2025, o que esfria a temperatura diurna "
            "sem relação com o clima. Por isso o período vai no máximo até 2022.",
            "Terra crossed the equator around 10:30 until 2022; its orbit then drifted and the "
            "overpass reached about 9:00 by late 2025, which cools daytime temperatures for "
            "reasons unrelated to climate. The period therefore ends in 2022 at the latest.",
        ),
        (
            "Temperatura da superfície terrestre, não do ar: em dias de sol ela pode superar "
            "a do ar em vários graus.",
            "Land surface (skin) temperature, not air temperature: on sunny days it can exceed "
            "the air temperature by several degrees.",
        ),
        (
            "Pixels encobertos por nuvens ficam fora da média do respectivo composto.",
            "Cloud-covered pixels are left out of the mean of their composite.",
        ),
    ),
    file_suffix=("temperatura_superficie", "surface_temperature"),
    summary_charts=("series:monthly", "series:annual"),
    period_help=(
        f"Range of whole years up to {TERRA_LAST_YEAR}, e.g. '2001-2010' (default: the ten "
        f"years up to {TERRA_LAST_YEAR}; Terra's overpass drifted afterwards)."
    ),
    variable=Variable(
        key="surface_temperature",
        name=("Temperatura média diurna da superfície", "Mean daytime land surface temperature"),
        unit="°C",
        decimals=1,
        binning=Binning(origin=-10.0, width=0.1, count=800),
    ),
    breaks=TEMPERATURE_BREAKS,
    collection_id=MOD11A2,
    band="LST_Day_1km",
    statistic="mean",
    multiply=0.02,
    add=-273.15,
    native_scale_m=1000.0,
    images_per_year=46,
    first_year=2001,
    last_year=TERRA_LAST_YEAR,
    default_length=10,
    monthly=Variable(
        key="monthly_surface_temperature",
        name=("Temperatura mensal", "Monthly temperature"),
        unit="°C",
        decimals=1,
        binning=Binning(origin=-10.0, width=0.1, count=800),
    ),
    annual_title=("Temperatura média de cada ano (°C)", "Mean temperature of each year (°C)"),
    monthly_title=("Temperatura média mensal (°C)", "Mean monthly temperature (°C)"),
)
"""Mean daytime land surface temperature, MODIS Terra."""
