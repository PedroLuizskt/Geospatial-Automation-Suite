from __future__ import annotations

from datetime import date

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import AssetLayer
from geosuite.domain.periods import Period
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.soil import CARBON_ASSET, SOIL_CARBON, SOIL_TEXTURE, TEXTURE_ASSET
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44.0, -21.0, -43.99, -20.99))
AREA = AOI_.area_ha() * 10_000
TODAY = date(2026, 12, 9)


def test_texture_reads_the_0_30_cm_group() -> None:
    plan = SOIL_TEXTURE.plan(None)
    assert plan.classes == AssetLayer(asset_id=TEXTURE_ASSET, pick="000_030", native_scale_m=30.0)
    assert plan.main is None
    assert SOIL_TEXTURE.legend.name(6, "pt") == "Média"
    assert SOIL_TEXTURE.legend.color(5) == "#fffe73"
    fake = FakeEarthEngineGateway(
        surfaces={f"{TEXTURE_ASSET}#000_030": [(3, 0.7 * AREA), (6, 0.3 * AREA)]}
    )
    result = ThemeAnalysis(fake, SOIL_TEXTURE).run(AOI_)
    dominant = result.dominant()
    assert dominant is not None
    assert dominant.label == "Clayey"


def test_carbon_periods() -> None:
    assert SOIL_CARBON.default_period(TODAY) == Period(years=(1985, 1995, 2005, 2015, 2024))
    assert SOIL_CARBON.parse_period("2000-2024:12", TODAY) == Period(years=(2000, 2012, 2024))
    with pytest.raises(ValueError, match="MapBiomas Coleção 3 beta maps 1985-2024"):
        SOIL_CARBON.parse_period("2025", TODAY)


def test_carbon_maps_the_last_year_and_follows_every_year() -> None:
    plan = SOIL_CARBON.plan(Period(years=(2000, 2024)))
    assert plan.main is not None
    assert plan.main.exact
    assert plan.main.layer.bands == ("carbon_2024",)
    assert plan.series[0].layer.bands == ("carbon_2000", "carbon_2024")
    assert plan.series[0].labels == (("2000", "2000"), ("2024", "2024"))
    default = SOIL_CARBON.plan(None)
    assert default.series[0].layer.bands[-1] == "carbon_2024"


def test_carbon_stock_totals_and_series() -> None:
    fake = FakeEarthEngineGateway(
        surfaces={
            f"{CARBON_ASSET}/carbon_2024": [(40.0, 0.5 * AREA), (60.0, 0.5 * AREA)],
            f"{CARBON_ASSET}/carbon_2000": [(55.0, AREA)],
        }
    )
    result = ThemeAnalysis(fake, SOIL_CARBON).run(AOI_, Period(years=(2000, 2024)))
    carbon = result.statistic("soil_carbon")
    assert carbon is not None
    assert carbon.mean == pytest.approx(50.0)
    assert carbon.total == pytest.approx(50.0 * AREA / 10_000)
    assert [row.class_id for row in result.classes.rows] == [5, 7]
    stock = result.series_of("stock")
    assert stock is not None
    assert [point.mean for point in stock.points] == [pytest.approx(55.0), pytest.approx(50.0)]
    assert stock.total_unit_pt == "t"
