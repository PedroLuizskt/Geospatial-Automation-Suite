"""Every raster theme on the real Earth Engine, over a small sample of Juiz de Fora.

Run with ``pytest tests/earthengine --run-ee -v``; it
needs ``GEOSUITE_EE_PROJECT`` (or a service account key) and takes a minute or
two. Each theme is measured over a box of about 4 x 4 km and its classes are
fetched for a small map grid, so a wrong asset ID, band name or unit shows up
here, theme by theme, before any full report is drawn.

The cache is a temporary folder: every request reaches Earth Engine.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Final

import pytest
from shapely.geometry import box

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.earthengine.client import EarthEngineClient
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.analyses.themes import ThemeAnalysis
from geosuite.config import load_settings
from geosuite.core.raster import PixelGrid
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import THEMES
from geosuite.domain.territory import CustomArea

pytestmark = pytest.mark.ee

SAMPLE: Final = AOI(
    unit=CustomArea(name="Juiz de Fora (amostra)"),
    geometry=box(-43.40, -21.78, -43.36, -21.74),
)
PLAUSIBLE: Final[dict[str, tuple[str, float, float]]] = {
    "slope": ("slope", 0.0, 100.0),
    "soil-carbon": ("soil_carbon", 5.0, 200.0),
    "precipitation": ("precipitation", 800.0, 3_000.0),
    "surface-temperature": ("surface_temperature", 10.0, 45.0),
    "ndvi": ("ndvi", -0.2, 1.0),
    "evi": ("evi", -0.2, 1.0),
    "tree-proximate-people": ("tree_proximate_people", 0.0, 200.0),
}
"""Theme -> (variable, lowest and highest plausible mean over the sample)."""


@pytest.fixture(scope="module")
def gateway(tmp_path_factory: pytest.TempPathFactory) -> EarthEngineClient:
    folder: Path = tmp_path_factory.mktemp("ee-cache")
    settings = load_settings(cache_dir=folder)
    if not settings.ee_project and settings.ee_service_account_key is None:
        pytest.skip("set GEOSUITE_EE_PROJECT to run the live Earth Engine tests")
    session = EarthEngineSession(
        settings.ee_project, service_account_key=settings.ee_service_account_key
    )
    return EarthEngineClient.on(session, DiskCache(folder, ttl=None))


@pytest.mark.parametrize("key", list(THEMES))
def test_theme_on_earth_engine(gateway: EarthEngineClient, key: str) -> None:
    theme = THEMES[key]
    result = ThemeAnalysis(gateway, theme).run(SAMPLE, theme.default_period(date.today()))
    found = [row.class_id for row in result.classes.rows]
    assert all(class_id in theme.legend for class_id in found), f"{key}: classes {found}"
    if theme.covers_unit:
        assert result.mapped_share > 0.9, f"{key}: only {result.mapped_share:.1%} has a value"
    if key in PLAUSIBLE:
        variable, low, high = PLAUSIBLE[key]
        summary = result.statistic(variable)
        assert summary is not None, f"{key}: no {variable} values"
        assert low <= summary.mean <= high, f"{key}: mean {variable} {summary.mean}"
    for series in result.series:
        assert len(series.means()) == len(series.points), f"{key}: gaps in {series.key}"
    metric = SAMPLE.metric_crs()
    xmin, ymin, xmax, ymax = SAMPLE.to_crs(metric).geometry.bounds
    grid = PixelGrid.covering(metric, (xmin, xmax, ymin, ymax), (48, 48))
    classes = theme.plan(result.period).classes
    pixels = gateway.layer_pixels(classes, SAMPLE.geometry, grid, label=key)
    assert pixels.shape == (48, 48)
    if theme.covers_unit:
        assert pixels.any(), f"{key}: the map grid came back empty"
