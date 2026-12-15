from __future__ import annotations

from datetime import date

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import CompositeLayer
from geosuite.domain.periods import Period
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.climate import (
    CHIRPS_V3,
    MOD11A2,
    PRECIPITATION,
    SURFACE_TEMPERATURE,
    TERRA_LAST_YEAR,
)
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44.0, -21.0, -43.9, -20.9))
AREA = AOI_.area_ha() * 10_000
TODAY = date(2026, 12, 9)


def test_default_periods_end_with_the_last_complete_year() -> None:
    assert PRECIPITATION.default_period(TODAY) == Period.span(1996, 2025)
    assert SURFACE_TEMPERATURE.default_period(date(2003, 6, 1)) == Period.span(2001, 2002)


def test_surface_temperature_stops_before_terra_drifted() -> None:
    assert TERRA_LAST_YEAR == 2022
    assert SURFACE_TEMPERATURE.default_period(TODAY) == Period.span(2013, 2022)
    assert SURFACE_TEMPERATURE.parse_period("2003-2022", TODAY) == Period.span(2003, 2022)
    with pytest.raises(ValueError, match="covers 2001-2022; 2016-2025 is outside it"):
        SURFACE_TEMPERATURE.parse_period("2016-2025", TODAY)
    assert any("2022" in note[1] and "9:00" in note[1] for note in SURFACE_TEMPERATURE.notes)
    assert SURFACE_TEMPERATURE.period_help is not None
    assert "up to 2022" in SURFACE_TEMPERATURE.period_help


def test_periods_are_ranges_of_whole_years() -> None:
    assert PRECIPITATION.parse_period("1991-2020", TODAY) == Period.span(1991, 2020)
    with pytest.raises(ValueError, match="covers 1981-2025"):
        PRECIPITATION.parse_period("1991-2026", TODAY)
    with pytest.raises(ValueError, match="covers 2001-2022"):
        SURFACE_TEMPERATURE.parse_period("2000", TODAY)


def test_precipitation_plan() -> None:
    plan = PRECIPITATION.plan(Period.span(2001, 2003))
    assert plan.main is not None
    main = plan.main.layer
    assert isinstance(main, CompositeLayer)
    assert (main.collection_id, main.statistic, main.grouping) == (CHIRPS_V3, "total", "period")
    monthly, annual = plan.series
    assert monthly.layer.bands[0] == "m01"
    assert monthly.labels[0] == ("jan", "Jan")
    assert annual.layer.bands == ("y2001", "y2002", "y2003")
    assert PRECIPITATION.plan(None).series[1].layer.bands == ("y1981",)


def test_temperature_is_converted_to_celsius() -> None:
    plan = SURFACE_TEMPERATURE.plan(Period.span(2016, 2025))
    assert plan.main is not None
    layer = plan.main.layer
    assert isinstance(layer, CompositeLayer)
    assert (layer.collection_id, layer.band, layer.statistic) == (MOD11A2, "LST_Day_1km", "mean")
    assert (layer.multiply, layer.add) == (0.02, -273.15)


def test_precipitation_report_numbers() -> None:
    fake = FakeEarthEngineGateway(
        surfaces={
            f"{CHIRPS_V3}:precipitation:total": [(1_450.0, 0.6 * AREA), (1_620.0, 0.4 * AREA)],
        }
    )
    result = ThemeAnalysis(fake, PRECIPITATION).run(AOI_, Period.span(2016, 2025))
    rain = result.statistic("precipitation")
    assert rain is not None
    assert rain.mean == pytest.approx(0.6 * 1_455 + 0.4 * 1_625)
    assert [row.class_id for row in result.classes.rows] == [5, 6]
    monthly = result.series_of("monthly")
    annual = result.series_of("annual")
    assert monthly is not None
    assert annual is not None
    assert len(monthly.points) == 12
    assert [point.label_pt for point in annual.points][-1] == "2025"
