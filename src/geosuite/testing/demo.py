"""A plausible world for every theme of the catalog, for examples, previews and tests.

:func:`demo_gateway` returns a :class:`~geosuite.testing.FakeEarthEngineGateway`
whose surfaces (see :func:`~geosuite.testing.surface_name`) describe a hilly
unit of the Atlantic Forest: slopes from flat valleys to steep hills, clayey
soils, about 1,500 mm of rain a year with a dry winter, forests in patches and
a few people near trees. Every report of ``geosuite`` runs on it without
credentials or network.

Example:
    >>> from shapely.geometry import box
    >>> from geosuite.domain.catalog import get_theme
    >>> fake = demo_gateway(1.0e8)
    >>> layer = get_theme("forest-type").plan(None).classes
    >>> sorted(fake.value_areas(layer, box(-44, -21, -43, -20)))
    [1, 2, 3]
"""

from __future__ import annotations

from typing import Final

from geosuite.domain.themes.climate import CHIRPS_V3, MOD11A2
from geosuite.domain.themes.forest import FOREST_ASSET, TPP_ASSET, TPP_BANDS
from geosuite.domain.themes.soil import CARBON_ASSET, TEXTURE_ASSET, TEXTURE_DEPTH
from geosuite.domain.themes.terrain import NASADEM
from geosuite.testing import FakeEarthEngineGateway, Patches

__all__ = ["DEMO_SCENES", "demo_gateway", "demo_surfaces"]

RAIN_BY_MONTH: Final = (
    280.0,
    190.0,
    170.0,
    80.0,
    45.0,
    20.0,
    15.0,
    20.0,
    60.0,
    120.0,
    210.0,
    290.0,
)
"""Mean monthly rain (mm) of a place with a dry winter."""
HEAT_BY_MONTH: Final = (31.0, 31.5, 30.5, 28.5, 26.0, 24.5, 24.5, 27.0, 30.0, 31.0, 30.5, 30.5)
DEMO_SCENES: Final = {
    1: (14, 2),
    2: (12, 3),
    3: (13, 4),
    4: (12, 7),
    5: (13, 10),
    6: (12, 11),
    7: (13, 12),
    8: (12, 11),
    9: (13, 8),
    10: (12, 5),
    11: (12, 3),
    12: (13, 2),
}
"""Sentinel-2 scenes per month (all, clear): cloudy summers, clear winters."""
YEARS: Final = range(1981, 2031)


def _spread(area: float, pairs: tuple[tuple[float, float], ...]) -> Patches:
    """``(value, share)`` pairs as patches of ``area``."""
    return [(value, share * area) for value, share in pairs]


def demo_surfaces(area_m2: float) -> dict[str, Patches]:
    """Surfaces of every catalog theme over a unit of ``area_m2``."""
    surfaces: dict[str, Patches] = {
        f"slope:{NASADEM.asset_id}": _spread(
            area_m2,
            ((1.5, 0.12), (5.0, 0.18), (14.0, 0.33), (31.0, 0.27), (58.0, 0.08), (82.0, 0.02)),
        ),
        NASADEM.asset_id: _spread(
            area_m2, ((680.0, 0.2), (820.0, 0.45), (960.0, 0.3), (1_120.0, 0.05))
        ),
        f"{TEXTURE_ASSET}#{TEXTURE_DEPTH}": _spread(
            area_m2, ((3.0, 0.52), (2.0, 0.21), (6.0, 0.22), (5.0, 0.03), (1.0, 0.01))
        ),
        CARBON_ASSET: _spread(
            area_m2, ((28.0, 0.15), (41.0, 0.45), (53.0, 0.3), (66.0, 0.08), (84.0, 0.01))
        ),
        f"{CHIRPS_V3}:precipitation:total": _spread(
            area_m2, ((1_390.0, 0.25), (1_520.0, 0.5), (1_640.0, 0.24))
        ),
        f"{MOD11A2}:LST_Day_1km:mean": _spread(area_m2, ((25.6, 0.3), (28.4, 0.55), (31.2, 0.14))),
        "ndvi": _spread(
            area_m2, ((0.12, 0.05), (0.35, 0.2), (0.55, 0.35), (0.71, 0.3), (0.84, 0.1))
        ),
        "evi": _spread(
            area_m2, ((0.08, 0.05), (0.18, 0.25), (0.28, 0.35), (0.38, 0.25), (0.47, 0.1))
        ),
        FOREST_ASSET: _spread(area_m2, ((1.0, 0.06), (2.0, 0.09), (3.0, 0.16))),
        TPP_ASSET: _spread(area_m2, ((0.0, 0.6), (0.6, 0.25), (3.0, 0.1), (12.0, 0.04))),
    }
    for month, (rain, heat) in enumerate(zip(RAIN_BY_MONTH, HEAT_BY_MONTH, strict=True), start=1):
        surfaces[f"{CHIRPS_V3}:precipitation:total/m{month:02d}"] = [(rain, area_m2)]
        surfaces[f"{MOD11A2}:LST_Day_1km:mean/m{month:02d}"] = [(heat, area_m2)]
    for year in YEARS:
        wobble = ((year * 37) % 11 - 5) / 5
        surfaces[f"{CHIRPS_V3}:precipitation:total/y{year}"] = [(1_500.0 + 180.0 * wobble, area_m2)]
        surfaces[f"{MOD11A2}:LST_Day_1km:mean/y{year}"] = [
            (28.0 + 0.04 * (year - 2000) + 0.5 * wobble, area_m2)
        ]
        loss = 0.06 * (year - 1985)
        surfaces[f"{CARBON_ASSET}/carbon_{year}"] = [
            (value - loss, area) for value, area in surfaces[CARBON_ASSET]
        ]
    for position, band in enumerate(TPP_BANDS[1:], start=1):
        surfaces[f"{TPP_ASSET}/{band}"] = [(0.0, 0.7 * area_m2), (1.4 / position, 0.3 * area_m2)]
    return surfaces


def demo_gateway(area_m2: float) -> FakeEarthEngineGateway:
    """A fake gateway holding :func:`demo_surfaces` and :data:`DEMO_SCENES`."""
    return FakeEarthEngineGateway(surfaces=demo_surfaces(area_m2), scenes=DEMO_SCENES)
