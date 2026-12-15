"""Terrain: slope in the six relief classes of EMBRAPA, from NASADEM.

The slope of every 30 m pixel of NASADEM (the reprocessed SRTM elevation
model, 1 arc-second) is computed on Earth Engine with ``ee.Terrain.slope`` and
expressed in percent, the unit of the relief classes of the Brazilian soil
survey (EMBRAPA, 1979; Santos et al., *Sistema Brasileiro de Classificação de
Solos*). v1 used five classes and cut them in degrees; the six classes below
are the standard ones, with "montanhoso" and "escarpado" kept apart.

Elevation is summarized beside slope (minimum, mean, maximum).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from geosuite.domain.layers import AssetLayer, SlopeLayer
from geosuite.domain.periods import Period
from geosuite.domain.statistics import Binning
from geosuite.domain.themes.base import (
    ContinuousTheme,
    DataSource,
    ThemePlan,
    Variable,
    VariablePlan,
    ranges_legend,
)

NASADEM: Final = AssetLayer(
    asset_id="NASA/NASADEM_HGT/001", select=("elevation",), native_scale_m=30.0
)
EMBRAPA_BREAKS: Final = (3.0, 8.0, 20.0, 45.0, 75.0)
"""Limits of the EMBRAPA relief classes, in percent of slope."""
EMBRAPA_CLASSES: Final = (
    ("Plano (0-3%)", "Flat (0-3%)"),
    ("Suave ondulado (3-8%)", "Gently undulating (3-8%)"),
    ("Ondulado (8-20%)", "Undulating (8-20%)"),
    ("Forte ondulado (20-45%)", "Strongly undulating (20-45%)"),
    ("Montanhoso (45-75%)", "Mountainous (45-75%)"),
    ("Escarpado (> 75%)", "Steep (> 75%)"),
)
EMBRAPA_COLORS: Final = ("#1a9850", "#91cf60", "#d9ef8b", "#fee08b", "#fc8d59", "#d73027")

SLOPE_VARIABLE: Final = Variable(
    key="slope",
    name=("Declividade", "Slope"),
    unit="%",
    decimals=1,
    binning=Binning(origin=0.0, width=0.5, count=400),
)
"""Slope in percent, in bins of 0.5% up to 200% (about 63°; steeper cliffs fall in the last bin)."""
ELEVATION_VARIABLE: Final = Variable(
    key="elevation",
    name=("Altitude", "Elevation"),
    unit="m",
    decimals=0,
    binning=Binning(origin=-100.0, width=5.0, count=820),
)
"""Elevation in meters, in bins of 5 m from -100 m to 4,000 m."""


@dataclass(frozen=True, kw_only=True)
class SlopeTheme(ContinuousTheme):
    """Slope classes of an elevation model, with its elevation summarized.

    Attributes:
        dem: Elevation model (one band, meters).
        elevation: How elevation is binned and printed.
    """

    dem: AssetLayer
    elevation: Variable

    def plan(self, period: Period | None) -> ThemePlan:
        """Slope cut into the relief classes; elevation beside it."""
        del period
        return ThemePlan.continuous(
            VariablePlan(self.variable, SlopeLayer(dem=self.dem)),
            self.breaks,
            extras=(VariablePlan(self.elevation, self.dem),),
        )


SLOPE: Final = SlopeTheme(
    key="slope",
    title=("DECLIVIDADE", "SLOPE"),
    product=(
        "Mapa de declividade (classes de relevo da EMBRAPA)",
        "Slope map (EMBRAPA relief classes)",
    ),
    classes_heading=("CLASSES DE RELEVO (EMBRAPA)", "RELIEF CLASSES (EMBRAPA)"),
    data_label=("Relevo", "Terrain"),
    source=DataSource(
        publisher="NASA",
        dataset="NASADEM Merged DEM Global 1 arc second",
        edition="NASADEM_HGT v001",
        uri=NASADEM.asset_id,
        license="Public domain",
        reference_url="https://doi.org/10.5067/MEaSUREs/NASADEM/NASADEM_HGT.001",
    ),
    legend=ranges_legend(
        "Classes de relevo - EMBRAPA (1979)",
        EMBRAPA_BREAKS,
        EMBRAPA_COLORS,
        unit="%",
        decimals=0,
        names=EMBRAPA_CLASSES,
    ),
    notes=(
        (
            "Declividade calculada no Google Earth Engine com ee.Terrain.slope sobre o NASADEM "
            "(grade de 1 segundo de arco, cerca de 30 m) e expressa em porcentagem "
            "(100 x tangente do ângulo).",
            "Slope computed in Google Earth Engine with ee.Terrain.slope on NASADEM "
            "(1 arc-second grid, about 30 m), in percent (100 x tangent of the angle).",
        ),
        (
            "Classes de relevo da EMBRAPA (1979): plano 0-3%, suave ondulado 3-8%, ondulado "
            "8-20%, forte ondulado 20-45%, montanhoso 45-75% e escarpado acima de 75%.",
            "EMBRAPA (1979) relief classes: flat 0-3%, gently undulating 3-8%, undulating "
            "8-20%, strongly undulating 20-45%, mountainous 45-75% and steep above 75%.",
        ),
    ),
    file_suffix=("declividade", "slope"),
    summary_charts=("classes", "distribution"),
    variable=SLOPE_VARIABLE,
    breaks=EMBRAPA_BREAKS,
    dem=NASADEM,
    elevation=ELEVATION_VARIABLE,
)
"""Slope in the six EMBRAPA relief classes, from NASADEM."""
