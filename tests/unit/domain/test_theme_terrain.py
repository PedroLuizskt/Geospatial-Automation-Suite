from __future__ import annotations

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import ClassifiedLayer, SlopeLayer
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.terrain import EMBRAPA_BREAKS, NASADEM, SLOPE
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Serra"), geometry=box(-44.0, -21.0, -43.99, -20.99))


def test_six_embrapa_classes_in_percent() -> None:
    assert EMBRAPA_BREAKS == (3.0, 8.0, 20.0, 45.0, 75.0)
    assert [item.id for item in SLOPE.legend.classes] == [1, 2, 3, 4, 5, 6]
    assert SLOPE.legend.name(6, "pt") == "Escarpado (> 75%)"
    assert SLOPE.legend.name(1, "en") == "Flat (0-3%)"


def test_plan_reads_slope_and_elevation_from_nasadem() -> None:
    plan = SLOPE.plan(None)
    assert isinstance(plan.classes, ClassifiedLayer)
    assert plan.classes.source == SlopeLayer(dem=NASADEM)
    assert plan.main is not None
    assert plan.main.variable.unit == "%"
    assert [extra.variable.key for extra in plan.extras] == ["elevation"]
    assert plan.extras[0].layer == NASADEM
    assert SLOPE.default_period(None) is None  # type: ignore[arg-type]


def test_slope_report_numbers() -> None:
    area = AOI_.area_ha() * 10_000
    fake = FakeEarthEngineGateway(
        surfaces={
            "slope:NASA/NASADEM_HGT/001": [
                (1.0, 0.5 * area),
                (30.0, 0.4 * area),
                (90.0, 0.1 * area),
            ],
            "NASA/NASADEM_HGT/001": [(820.0, 0.7 * area), (1_310.0, 0.3 * area)],
        }
    )
    result = ThemeAnalysis(fake, SLOPE).run(AOI_)
    assert [row.class_id for row in result.classes.rows] == [1, 4, 6]
    assert result.mapped_share == pytest.approx(1.0)
    slope = result.statistic("slope")
    elevation = result.statistic("elevation")
    assert slope is not None
    assert elevation is not None
    assert slope.mean == pytest.approx(0.5 * 1.25 + 0.4 * 30.25 + 0.1 * 90.25)
    assert (elevation.minimum, elevation.maximum) == (820.0, 1_315.0)
    assert result.warnings == ()
