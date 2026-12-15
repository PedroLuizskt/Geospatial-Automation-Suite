from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import pytest

from geosuite.domain.layers import AssetLayer, ClassifiedLayer
from geosuite.domain.periods import Period
from geosuite.domain.statistics import Binning, SceneCount
from geosuite.domain.themes.base import (
    MONTH_NAMES,
    CategoricalTheme,
    ContinuousTheme,
    DataSource,
    SeriesPlan,
    ThemePlan,
    TotalsPlan,
    Variable,
    VariablePlan,
    flat_legend,
    format_value,
    range_names,
    ranges_legend,
    text,
)

SOURCE = DataSource(
    publisher="Pub",
    dataset="Data",
    edition="v1",
    uri="projects/pub/data",
    license="CC BY 4.0",
    reference_url="https://example.org",
)
HEIGHT = Variable(
    key="height",
    name=("Altura", "Height"),
    unit="m",
    decimals=0,
    binning=Binning(origin=0.0, width=10.0, count=100),
)
DEM = AssetLayer(asset_id="dem", native_scale_m=30.0)
COMMON: dict[str, Any] = {
    "title": ("ALTURA", "HEIGHT"),
    "product": ("Mapa de altura", "Height map"),
    "classes_heading": ("CLASSES", "CLASSES"),
    "data_label": ("Relevo", "Terrain"),
    "source": SOURCE,
    "file_suffix": ("altura", "height"),
}


def test_variable_units() -> None:
    assert HEIGHT.unit_in("en") == "m"
    people = Variable(
        key="p",
        name=("Pessoas", "People"),
        unit="pessoas/ha",
        unit_en="people/ha",
        decimals=1,
        binning=HEIGHT.binning,
    )
    assert (people.unit_in("pt"), people.unit_in("en")) == ("pessoas/ha", "people/ha")


def test_text_and_numbers() -> None:
    assert text(("sim", "yes"), "pt") == "sim"
    assert text(("sim", "yes"), "en") == "yes"
    assert format_value(1234.5, 1, "pt") == "1.234,5"
    assert format_value(1234.5, 1, "en") == "1,234.5"
    assert len(MONTH_NAMES) == 12


def test_range_names() -> None:
    assert range_names((0.2, 0.4), "", 2) == [
        ("< 0,20", "< 0.20"),
        ("0,20 a 0,40", "0.20 to 0.40"),
        ("≥ 0,40", "≥ 0.40"),
    ]


def test_ranges_legend_numbers_classes_from_one() -> None:
    legend = ranges_legend(
        "Rain", (800, 1000), ["#aaaaaa", "#bbbbbb", "#cccccc"], unit="mm", decimals=0
    )
    assert [item.id for item in legend.classes] == [1, 2, 3]
    assert legend.name(2, "pt") == "800 a 1.000 mm"
    assert legend.group_of(3) is not None
    named = ranges_legend(
        "Slope",
        (3,),
        ["#1a9641", "#d7191c"],
        unit="%",
        decimals=0,
        names=[("Plano", "Flat"), ("Íngreme", "Steep")],
    )
    assert named.name(1, "en") == "Flat"
    with pytest.raises(ValueError, match="3 classes need as many colors"):
        ranges_legend("Bad", (1, 2), ["#000000"], unit="", decimals=0)


def test_flat_legend_groups_every_class_alone() -> None:
    legend = flat_legend(
        "Soil", {1: ("Areia", "Sand", "#fffe73"), 2: ("Argila", "Clay", "#a83800")}
    )
    group = legend.group_of(2)
    assert group is not None
    assert group.id == 2


def test_data_source_provenance() -> None:
    accessed = datetime(2026, 12, 9, tzinfo=UTC)
    provenance = SOURCE.provenance(accessed)
    assert (provenance.source, provenance.version, provenance.uri) == (
        "Pub",
        "v1",
        "projects/pub/data",
    )
    assert provenance.accessed_at == accessed


def test_series_and_totals_need_one_label_per_band() -> None:
    soil = AssetLayer(asset_id="soil", select=("a", "b"), native_scale_m=30.0)
    with pytest.raises(ValueError, match="one label per band"):
        SeriesPlan(key="s", title=("S", "S"), variable=HEIGHT, layer=soil, labels=(("a", "a"),))
    with pytest.raises(ValueError, match="one name per band"):
        TotalsPlan(layer=soil, names=(("a", "a"),), unit=("p", "p"))


def test_continuous_plans_check_their_breaks() -> None:
    plan = ThemePlan.continuous(VariablePlan(HEIGHT, DEM), (100.0, 500.0))
    assert isinstance(plan.classes, ClassifiedLayer)
    assert plan.classes.breaks == (100.0, 500.0)
    assert plan.breaks == (100.0, 500.0)
    with pytest.raises(ValueError, match="not an inner edge"):
        ThemePlan.continuous(VariablePlan(HEIGHT, DEM), (105.0,))
    assert ThemePlan.categorical(DEM) == ThemePlan(classes=DEM)


def test_categorical_theme_defaults() -> None:
    theme = CategoricalTheme(
        key="soil",
        legend=flat_legend("Soil", {1: ("Areia", "Sand", "#fffe73")}),
        layer=DEM,
        **COMMON,
    )
    today = date(2026, 12, 9)
    assert theme.default_period(today) is None
    assert theme.scene_plan(None) is None
    assert theme.plan(None) == ThemePlan(classes=DEM)
    assert theme.complete(None, [SceneCount(month=1, scenes=1, clear=1)]) is None
    assert theme.describe_period(None) is None
    assert theme.describe_period(Period(years=(2020,))) == "2020"
    with pytest.raises(ValueError, match="The soil report has no period"):
        theme.parse_period("2020", today)


@dataclass(frozen=True, kw_only=True)
class HeightTheme(ContinuousTheme):
    def plan(self, period: Period | None) -> ThemePlan:
        del period
        return ThemePlan.continuous(VariablePlan(self.variable, DEM), self.breaks)


def test_continuous_themes_check_breaks_and_legend() -> None:
    legend = ranges_legend(
        "Height", (100, 500), ["#aaaaaa", "#bbbbbb", "#cccccc"], unit="m", decimals=0
    )
    theme = HeightTheme(
        key="height", legend=legend, variable=HEIGHT, breaks=(100.0, 500.0), **COMMON
    )
    assert theme.plan(None).breaks == (100.0, 500.0)
    with pytest.raises(ValueError, match="not an inner edge"):
        HeightTheme(key="height", legend=legend, variable=HEIGHT, breaks=(100.0, 505.0), **COMMON)
    shifted = flat_legend(
        "Bad", {2: ("a", "a", "#aaaaaa"), 3: ("b", "b", "#bbbbbb"), 4: ("c", "c", "#cccccc")}
    )
    with pytest.raises(ValueError, match=r"must number its classes \[1, 2, 3\]"):
        HeightTheme(key="height", legend=shifted, variable=HEIGHT, breaks=(100.0, 500.0), **COMMON)
