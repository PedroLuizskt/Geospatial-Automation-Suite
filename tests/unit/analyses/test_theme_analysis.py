from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from shapely.geometry import box

from geosuite.analyses.themes import ThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import AssetLayer, CompositeLayer, IndexLayer
from geosuite.domain.periods import Period
from geosuite.domain.statistics import Binning, SceneCount, best_month
from geosuite.domain.territory import CustomArea
from geosuite.domain.themes.base import (
    CategoricalTheme,
    ContinuousTheme,
    DataSource,
    ScenePlan,
    SeriesPlan,
    ThemePlan,
    TotalsPlan,
    Variable,
    VariablePlan,
    flat_legend,
    ranges_legend,
)
from geosuite.exceptions import EarthEngineError
from geosuite.testing import FakeEarthEngineGateway

AOI_ = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44.0, -21.0, -43.99, -20.99))
HA = 10_000.0
UNIT_AREA = AOI_.area_ha() * HA  # m²
COMMON: dict[str, Any] = {
    "title": ("TESTE", "TEST"),
    "product": ("Mapa", "Map"),
    "classes_heading": ("CLASSES", "CLASSES"),
    "data_label": ("Dado", "Data"),
    "source": DataSource("Pub", "Data", "v1", "projects/pub/data"),
    "file_suffix": ("teste", "test"),
}
DENSITY = Variable(
    key="density",
    name=("Densidade", "Density"),
    unit="/ha",
    decimals=1,
    binning=Binning(origin=0.0, width=1.0, count=100),
    total_unit=("pessoas", "people"),
)
HEIGHT = Variable(
    key="height",
    name=("Altura", "Height"),
    unit="m",
    decimals=0,
    binning=Binning(origin=0.0, width=10.0, count=100),
)
PEOPLE = AssetLayer(asset_id="people", select=("p1", "p2"), native_scale_m=100.0)
DENSE = AssetLayer(asset_id="people", select=("p1",), native_scale_m=100.0)
DEM = AssetLayer(asset_id="dem", native_scale_m=30.0)


@dataclass(frozen=True, kw_only=True)
class PeopleTheme(ContinuousTheme):
    def plan(self, period: Period | None) -> ThemePlan:
        del period
        return ThemePlan.continuous(
            VariablePlan(self.variable, DENSE, exact=True),
            self.breaks,
            extras=(VariablePlan(HEIGHT, DEM),),
            series=(
                SeriesPlan(
                    key="bands",
                    title=("Por banda", "By band"),
                    variable=self.variable,
                    layer=PEOPLE,
                    labels=(("um", "one"), ("dois", "two")),
                ),
                SeriesPlan(
                    key="heights",
                    title=("Alturas", "Heights"),
                    variable=HEIGHT,
                    layer=DEM,
                    labels=(("dem", "dem"),),
                ),
            ),
            totals=TotalsPlan(
                layer=PEOPLE, names=(("Um", "One"), ("Dois", "Two")), unit=("pessoas", "people")
            ),
        )


PEOPLE_THEME = PeopleTheme(
    key="people",
    legend=ranges_legend(
        "People", (5.0, 20.0), ["#aaaaaa", "#bbbbbb", "#cccccc"], unit="/ha", decimals=0
    ),
    variable=DENSITY,
    breaks=(5.0, 20.0),
    **COMMON,
)


def surfaces(scale: float = 1.0) -> dict[str, list[tuple[float, float]]]:
    """A unit covered by densities 2 (60%), 10 (30%) and 30 (10%) people/ha."""
    share = UNIT_AREA * scale
    return {
        "people/p1": [(2.0, 0.6 * share), (10.0, 0.3 * share), (30.0, 0.1 * share)],
        "people/p2": [(1.0, share)],
        "dem": [(500.0, 0.5 * share), (900.0, 0.5 * share)],
    }


def test_continuous_theme_classes_come_from_the_histogram() -> None:
    fake = FakeEarthEngineGateway(surfaces=surfaces())
    result = ThemeAnalysis(fake, PEOPLE_THEME).run(AOI_)
    assert [row.class_id for row in result.classes.rows] == [1, 2, 3]
    assert result.area_ha(1) == pytest.approx(0.6 * UNIT_AREA / HA)
    assert result.classes.rows[1].label == "5 to 20 /ha"
    assert result.mapped_share == pytest.approx(1.0)
    assert result.warnings == ()
    assert result.analysis_scale_m == 100.0
    assert result.theme == "people"
    assert result.edition == "v1"
    assert [item.source for item in result.provenance] == ["Pub"]
    methods = [call.method for call in fake.calls]
    assert methods == ["value_areas", "band_integrals", "value_areas"] + ["band_integrals"] * 3


def test_statistics_series_and_totals() -> None:
    fake = FakeEarthEngineGateway(surfaces=surfaces())
    result = ThemeAnalysis(fake, PEOPLE_THEME).run(AOI_)
    density = result.statistic("density")
    assert density is not None
    assert density.mean == pytest.approx(0.6 * 2 + 0.3 * 10 + 0.1 * 30)  # exact
    assert density.total == pytest.approx(7.2 * UNIT_AREA / HA)
    height = result.statistic("height")
    assert height is not None
    assert height.total is None
    assert height.median == pytest.approx(500.0, abs=10)
    assert result.statistic("missing") is None
    assert result.histogram is not None
    assert result.histogram.binning == DENSITY.binning
    bands = result.series_of("bands")
    assert bands is not None
    assert [point.label_en for point in bands.points] == ["one", "two"]
    assert bands.points[1].mean == pytest.approx(1.0)
    assert bands.points[1].total == pytest.approx(UNIT_AREA / HA)
    assert bands.total_unit_en == "people"
    heights = result.series_of("heights")
    assert heights is not None
    assert heights.points[0].total is None
    assert heights.total_unit_pt is None
    assert heights.means() == [pytest.approx(700.0)]
    assert result.series_of("missing") is None
    assert [total.key for total in result.totals] == ["p1", "p2"]
    assert result.totals[1].value == pytest.approx(UNIT_AREA / HA)
    assert result.totals[0].unit_en == "people"


def test_gaps_open_tops_and_unknown_classes_are_reported(caplog: pytest.LogCaptureFixture) -> None:
    data = surfaces(0.5)
    data["people/p1"] = [*data["people/p1"], (500.0, 1.0)]  # beyond the last bin
    fake = FakeEarthEngineGateway(surfaces=data)
    result = ThemeAnalysis(fake, PEOPLE_THEME).run(AOI_)
    assert any("Only 50.0% of the unit" in item for item in result.warnings)
    assert any("density values reach the top of the bins" in item for item in result.warnings)
    assert "Gleba: Only 50.0%" in caplog.text


def test_an_empty_unit_has_no_statistics() -> None:
    result = ThemeAnalysis(FakeEarthEngineGateway(), PEOPLE_THEME).run(AOI_)
    assert result.classes.rows == ()
    assert result.statistics == ()
    assert result.warnings == ("No people data inside the unit",)
    assert result.dominant() is None


SOIL = AssetLayer(asset_id="soil", pick="000_030", native_scale_m=30.0)
SOIL_THEME = CategoricalTheme(
    key="soil",
    legend=flat_legend("Soil", {1: ("Areia", "Sand", "#fffe73"), 2: ("Argila", "Clay", "#a83800")}),
    layer=SOIL,
    covers_unit=False,
    **COMMON,
)


def test_categorical_theme_reads_the_class_values() -> None:
    fake = FakeEarthEngineGateway(
        surfaces={"soil#000_030": [(1, 0.2 * UNIT_AREA), (2, 0.3 * UNIT_AREA), (7, 1.0)]}
    )
    result = ThemeAnalysis(fake, SOIL_THEME).run(AOI_)
    assert result.classes.rows[1].label == "Clay"
    dominant = result.dominant()
    assert dominant is not None
    assert dominant.class_id == 2
    assert result.histogram is None
    assert result.statistics == ()
    # Half the unit has no class, which is expected for this theme; class 7 is not in the legend.
    assert result.warnings == ("Classes not in the v1 legend: 7",)
    assert [call.method for call in fake.calls] == ["value_areas"]
    assert ThemeAnalysis(fake, SOIL_THEME).theme is SOIL_THEME


INDEX = Variable(
    key="ndvi",
    name=("NDVI", "NDVI"),
    unit="",
    decimals=2,
    binning=Binning(origin=-1.0, width=0.01, count=200),
)


@dataclass(frozen=True, kw_only=True)
class GreenTheme(ContinuousTheme):
    def scene_plan(self, period: Period | None) -> ScenePlan | None:
        assert period is not None
        return ScenePlan("S2", period.last, "CLOUDY", 20.0)

    def complete(self, period: Period | None, scenes: Sequence[SceneCount]) -> Period | None:
        assert period is not None
        if period.month is not None:
            return period
        month = best_month(scenes)
        if month is None:
            raise ValueError("No clear scene")
        return period.with_month(month)

    def plan(self, period: Period | None) -> ThemePlan:
        assert period is not None
        assert period.month is not None
        start = date(period.last, period.month, 1)
        layer = IndexLayer(index="ndvi", start=start, end=date(period.last, period.month + 1, 1))
        return ThemePlan.continuous(VariablePlan(self.variable, layer), self.breaks)


GREEN = GreenTheme(
    key="green",
    legend=ranges_legend("NDVI", (0.5,), ["#aaaaaa", "#bbbbbb"], unit="", decimals=2),
    variable=INDEX,
    breaks=(0.5,),
    **COMMON,
)


def test_the_clearest_month_is_chosen_from_the_scenes() -> None:
    fake = FakeEarthEngineGateway(
        surfaces={"ndvi": [(0.8, UNIT_AREA)]}, scenes={7: (12, 9), 8: (10, 9)}
    )
    result = ThemeAnalysis(fake, GREEN).run(AOI_, Period(years=(2025,)))
    assert result.period == Period(years=(2025,), month=8)
    assert result.scenes[7] == SceneCount(month=8, scenes=10, clear=9)
    assert fake.calls[0].method == "monthly_scenes"
    assert fake.calls[0].layer == "S2"
    assert result.area_ha(2) == pytest.approx(UNIT_AREA / HA)


def test_a_year_without_clear_scenes_is_an_error() -> None:
    fake = FakeEarthEngineGateway(scenes={1: (3, 0)})
    with pytest.raises(ValueError, match="No clear scene"):
        ThemeAnalysis(fake, GREEN).run(AOI_, Period(years=(2025,)))


def test_gateway_errors_propagate() -> None:
    fake = FakeEarthEngineGateway(error=EarthEngineError("down"))
    with pytest.raises(EarthEngineError, match="down"):
        ThemeAnalysis(fake, SOIL_THEME).run(AOI_)


def test_composite_series_keep_their_order() -> None:
    rain = CompositeLayer(
        collection_id="chirps",
        band="precipitation",
        first_year=2001,
        last_year=2002,
        statistic="total",
        grouping="year",
        native_scale_m=5566.0,
        images_per_year=72,
    )

    @dataclass(frozen=True, kw_only=True)
    class RainTheme(ContinuousTheme):
        def plan(self, period: Period | None) -> ThemePlan:
            del period
            source = rain.model_copy(update={"grouping": "period"})
            return ThemePlan.continuous(
                VariablePlan(self.variable, source),
                self.breaks,
                series=(
                    SeriesPlan(
                        key="annual",
                        title=("Anual", "Annual"),
                        variable=self.variable,
                        layer=rain,
                        labels=(("2001", "2001"), ("2002", "2002")),
                    ),
                ),
            )

    variable = Variable(
        key="rain",
        name=("Chuva", "Rain"),
        unit="mm",
        decimals=0,
        binning=Binning(origin=0.0, width=10.0, count=600),
    )
    theme = RainTheme(
        key="rain",
        legend=ranges_legend("Rain", (1000.0,), ["#aaaaaa", "#bbbbbb"], unit="mm", decimals=0),
        variable=variable,
        breaks=(1000.0,),
        **COMMON,
    )
    fake = FakeEarthEngineGateway(
        surfaces={
            "chirps:precipitation:total": [(1200.0, UNIT_AREA)],
            "chirps:precipitation:total/y2002": [(900.0, UNIT_AREA)],
        }
    )
    result = ThemeAnalysis(fake, theme).run(AOI_)
    annual = result.series_of("annual")
    assert annual is not None
    assert [point.mean for point in annual.points] == [pytest.approx(1200.0), pytest.approx(900.0)]
    assert result.analysis_scale_m == 5566.0
