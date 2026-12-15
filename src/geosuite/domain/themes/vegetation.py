"""Vegetation indices (NDVI and EVI) from Sentinel-2, with a monthly availability survey.

v1 computed NDVI from Landsat 9 top-of-atmosphere reflectance for a date
chosen by hand, after a separate script listed the scenes of the year. Here:

* the index comes from **surface reflectance** (Sentinel-2 level 2A, 10 m,
  the harmonized collection), clouds and shadows masked with Cloud Score+,
  and the **median** of the clear pixels of one month is mapped;
* the **availability survey** is part of the report: the scenes of every
  month of the year over the unit, and how many are under 20% clouds. When
  only a year is given, the month with the most clear scenes is used.

Statistics of states and regions are computed on coarser pixels (about
100 m, see :func:`geosuite.domain.layers.analysis_scale`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from geosuite.domain.layers import SENTINEL2_SR, IndexLayer, SpectralIndex
from geosuite.domain.periods import MONTHS, Period, last_complete_year, parse_month
from geosuite.domain.statistics import Binning, SceneCount, best_month
from geosuite.domain.themes.base import (
    ContinuousTheme,
    DataSource,
    ScenePlan,
    Text,
    ThemePlan,
    Variable,
    VariablePlan,
    ranges_legend,
)

FIRST_YEAR: Final = 2019
"""First complete year of Sentinel-2 surface reflectance over all of Brazil."""
CLOUD_PROPERTY: Final = "CLOUDY_PIXEL_PERCENTAGE"
MAX_CLOUD: Final = 20.0
INDEX_BINNING: Final = Binning(origin=-1.0, width=0.01, count=200)
PERIOD_HELP: Final = (
    "Month '2025-08', or a year '2025' to use its clearest month "
    "(default: the clearest month of the last complete year)."
)
SENTINEL2_SOURCE: Final = DataSource(
    publisher="ESA Copernicus",
    dataset="Harmonized Sentinel-2 MSI Level-2A surface reflectance",
    edition="S2_SR_HARMONIZED",
    uri=SENTINEL2_SR,
    license="Copernicus open licence",
    reference_url="https://sentinels.copernicus.eu/web/sentinel/user-guides/sentinel-2-msi",
)


@dataclass(frozen=True, kw_only=True)
class VegetationIndexTheme(ContinuousTheme):
    """A spectral index of Sentinel-2 in one month, with the scenes of its year.

    Attributes:
        index: ``"ndvi"`` or ``"evi"``.
        first_year: First year accepted.
        max_cloud: Scenes under this cloud percentage count as clear.
    """

    index: SpectralIndex
    first_year: int = FIRST_YEAR
    max_cloud: float = MAX_CLOUD

    def default_period(self, today: date) -> Period:
        """The last complete year; the month is chosen from its scenes."""
        return Period(years=(last_complete_year(today),))

    def parse_period(self, spec: str, today: date) -> Period:
        """A month (``2025-08``) up to the current one, or a year (``2025``).

        Raises:
            ValueError: If the text is not a month or year, or the month has not begun.
        """
        year, month = parse_month(spec, first=self.first_year, last=today.year, name="Sentinel-2")
        if month is not None and date(year, month, 1) > today:
            raise ValueError(f"{year}-{month:02d} has not begun yet")
        return Period(years=(year,), month=month)

    def scene_plan(self, period: Period | None) -> ScenePlan:
        """The scenes of the period's year."""
        year = period.last if period is not None else FIRST_YEAR
        return ScenePlan(SENTINEL2_SR, year, CLOUD_PROPERTY, self.max_cloud)

    def complete(self, period: Period | None, scenes: Sequence[SceneCount]) -> Period:
        """The period with its month: the given one, or the clearest of the year.

        Raises:
            ValueError: If no scene of the year is clear enough.
        """
        chosen = period or Period(years=(FIRST_YEAR,))
        if chosen.month is not None:
            return chosen
        month = best_month(scenes)
        if month is None:
            raise ValueError(
                f"No Sentinel-2 scene under {self.max_cloud:g}% clouds over the unit in "
                f"{chosen.last}; choose a month with --period"
            )
        return chosen.with_month(month)

    def plan(self, period: Period | None) -> ThemePlan:
        """The median index of the clear pixels of the month.

        Raises:
            ValueError: If the period has no month (call :meth:`complete` first).
        """
        if period is None or period.month is None:
            raise ValueError(
                "A vegetation index is mapped for one month: complete the period first"
            )
        start = date(period.last, period.month, 1)
        end = (
            date(period.last + 1, 1, 1)
            if period.month == MONTHS
            else date(period.last, period.month + 1, 1)
        )
        layer = IndexLayer(index=self.index, start=start, end=end)
        return ThemePlan.continuous(VariablePlan(self.variable, layer), self.breaks)


def _notes(formula: Text) -> tuple[Text, ...]:
    return (
        (
            "Mediana dos pixels limpos do Sentinel-2 nível 2A (reflectância de superfície "
            "harmonizada, 10 m) no mês; nuvens e sombras removidas com o Cloud Score+ "
            "(cs_cdf ≥ 0,60).",
            "Median of the clear Sentinel-2 level 2A pixels (harmonized surface reflectance, "
            "10 m) in the month; clouds and shadows removed with Cloud Score+ (cs_cdf ≥ 0.60).",
        ),
        formula,
        (
            "Sem mês indicado, usa-se o mês com mais cenas abaixo de 20% de nuvens sobre a "
            "unidade; o gráfico mostra a disponibilidade de cada mês do ano.",
            "Without a month, the month with the most scenes under 20% clouds over the unit is "
            "used; the chart shows the availability of every month of the year.",
        ),
        (
            "Em Estados e regiões, as estatísticas usam pixels de até cerca de 100 m.",
            "For states and regions, statistics use pixels of up to about 100 m.",
        ),
    )


NDVI_BREAKS: Final = (0.2, 0.4, 0.6, 0.8)
NDVI_COLORS: Final = ("#a6611a", "#dfc27d", "#d9ef8b", "#66bd63", "#1a9850")

NDVI: Final = VegetationIndexTheme(
    key="ndvi",
    title=("ÍNDICE DE VEGETAÇÃO (NDVI)", "VEGETATION INDEX (NDVI)"),
    product=("Mapa de NDVI (Sentinel-2)", "NDVI map (Sentinel-2)"),
    classes_heading=("CLASSES DE NDVI", "NDVI CLASSES"),
    data_label=("Imagens", "Imagery"),
    source=SENTINEL2_SOURCE,
    legend=ranges_legend("NDVI (Sentinel-2)", NDVI_BREAKS, NDVI_COLORS, unit="", decimals=2),
    notes=_notes(("NDVI = (B8 - B4) / (B8 + B4).", "NDVI = (B8 - B4) / (B8 + B4).")),
    file_suffix=("ndvi", "ndvi"),
    summary_charts=("classes", "scenes"),
    period_help=PERIOD_HELP,
    variable=Variable(
        key="ndvi",
        name=("NDVI", "NDVI"),
        unit="",
        decimals=2,
        binning=INDEX_BINNING,
    ),
    breaks=NDVI_BREAKS,
    index="ndvi",
)
"""Normalized difference vegetation index, Sentinel-2."""

EVI_BREAKS: Final = (0.1, 0.2, 0.3, 0.4, 0.5)
EVI_COLORS: Final = ("#a6611a", "#dfc27d", "#f6e8c3", "#c2e699", "#66bd63", "#1a9850")

EVI: Final = VegetationIndexTheme(
    key="evi",
    title=("ÍNDICE DE VEGETAÇÃO REALÇADO (EVI)", "ENHANCED VEGETATION INDEX (EVI)"),
    product=("Mapa de EVI (Sentinel-2)", "EVI map (Sentinel-2)"),
    classes_heading=("CLASSES DE EVI", "EVI CLASSES"),
    data_label=("Imagens", "Imagery"),
    source=SENTINEL2_SOURCE,
    legend=ranges_legend("EVI (Sentinel-2)", EVI_BREAKS, EVI_COLORS, unit="", decimals=1),
    notes=_notes(
        (
            "EVI = 2,5 x (B8 - B4) / (B8 + 6 x B4 - 7,5 x B2 + 1), com reflectâncias de 0 a 1.",
            "EVI = 2.5 x (B8 - B4) / (B8 + 6 x B4 - 7.5 x B2 + 1), with reflectances from 0 to 1.",
        )
    ),
    file_suffix=("evi", "evi"),
    summary_charts=("classes", "scenes"),
    period_help=PERIOD_HELP,
    variable=Variable(
        key="evi",
        name=("EVI", "EVI"),
        unit="",
        decimals=2,
        binning=INDEX_BINNING,
    ),
    breaks=EVI_BREAKS,
    index="evi",
)
"""Enhanced vegetation index, Sentinel-2."""
