from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from geosuite.domain.statistics import (
    AreaHistogram,
    BandIntegral,
    Binning,
    SceneCount,
    VariableSummary,
    best_month,
    scene_counts,
)

UNIT = Binning(origin=0.0, width=1.0, count=10)


def histogram(areas: dict[int, float], binning: Binning = UNIT) -> AreaHistogram:
    return AreaHistogram(binning=binning, areas_m2=areas)


def test_binning_edges() -> None:
    binning = Binning(origin=-10.0, width=0.5, count=40)
    assert binning.top == 10.0
    assert (binning.lower(1), binning.upper(1), binning.center(1)) == (-10.0, -9.5, -9.75)
    assert binning.bin_of(-10.0) == 1
    assert binning.bin_of(-9.5) == 2
    assert binning.bin_of(-50.0) == 1
    assert binning.bin_of(10.0) == 40
    assert binning.edge_index(0.0) == 20
    assert binning.edge_index(0.25) is None


def test_breaks_must_be_inner_bin_edges() -> None:
    slope = Binning(origin=0.0, width=0.5, count=400)
    slope.check_breaks((3.0, 8.0, 20.0, 45.0, 75.0))
    for bad in ((3.2,), (0.0,), (200.0,), (250.0,)):
        with pytest.raises(ValueError, match="is not an inner edge"):
            slope.check_breaks(bad)


def test_float_breaks_on_decimal_bins_are_edges() -> None:
    Binning(origin=-1.0, width=0.01, count=200).check_breaks((0.2, 0.4, 0.6, 0.8))
    Binning(origin=-10.0, width=0.1, count=800).check_breaks((18.0, 21.0, 39.0))


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"origin": 0, "width": 0, "count": 1}, "greater than 0"),
        ({"origin": 0, "width": 1, "count": 0}, "greater than or equal to 1"),
        ({"origin": math.nan, "width": 1, "count": 1}, "finite number"),
    ],
)
def test_binning_validation(fields: dict[str, float], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Binning.model_validate(fields)


def test_histogram_statistics() -> None:
    data = histogram({1: 1.0, 2: 1.0, 3: 2.0, 4: 0.0})
    assert data.areas_m2 == {1: 1.0, 2: 1.0, 3: 2.0}  # empty bins dropped
    assert data.total_m2 == 4.0
    assert data.quantile(0.0) == 0.0
    assert data.quantile(0.25) == 1.0
    assert data.quantile(0.5) == 2.0
    assert data.quantile(1.0) == 3.0
    assert data.mean() == pytest.approx(1.75)
    assert data.std() == pytest.approx(math.sqrt(0.6875))
    assert (data.minimum(), data.maximum()) == (0.0, 3.0)
    assert not data.open_top
    assert histogram({10: 5.0}).open_top


def test_quantile_survives_rounding_at_the_top() -> None:
    # A running sum loses the tiny bins that math.fsum keeps in the total.
    data = histogram({1: 1.0, 2: 1e-16, 3: 1e-16})
    assert data.quantile(1.0) == 3.0


def test_empty_histogram_has_no_statistics() -> None:
    data = histogram({})
    assert data.is_empty
    for call in (data.mean, data.std, data.minimum, data.maximum, lambda: data.quantile(0.5)):
        with pytest.raises(ValueError, match="empty"):
            call()


def test_quantile_must_be_a_fraction() -> None:
    with pytest.raises(ValueError, match="outside 0-1"):
        histogram({1: 1.0}).quantile(1.5)


@pytest.mark.parametrize(
    ("areas", "message"),
    [({0: 1.0}, "outside 1..10"), ({11: 1.0}, "outside 1..10"), ({2: -1.0}, "non-negative")],
)
def test_histogram_validation(areas: dict[int, float], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        histogram(areas)


def test_class_areas_sum_whole_bins() -> None:
    data = histogram({1: 1.0, 2: 2.0, 3: 3.0, 7: 4.0, 10: 5.0})
    assert data.class_areas((2.0, 7.0)) == {1: 3.0, 2: 7.0, 3: 5.0}
    assert data.class_areas((9.0,)) == {1: 10.0, 2: 5.0}
    with pytest.raises(ValueError, match="inner edge"):
        data.class_areas((2.5,))


def test_merge_adds_areas() -> None:
    merged = histogram({1: 1.0, 2: 1.0}).merged(histogram({2: 2.0, 5: 1.0}))
    assert merged.areas_m2 == {1: 1.0, 2: 3.0, 5: 1.0}
    with pytest.raises(ValueError, match="different bins"):
        histogram({1: 1.0}).merged(histogram({1: 1.0}, Binning(origin=0, width=2, count=5)))


@given(
    st.dictionaries(
        st.integers(min_value=1, max_value=50),
        st.floats(min_value=1e-3, max_value=1e6, allow_nan=False),
        min_size=1,
    ),
    st.floats(min_value=0.0, max_value=1.0),
)
def test_quantiles_are_ordered_and_within_the_data(areas: dict[int, float], q: float) -> None:
    data = histogram(areas, Binning(origin=-5.0, width=0.5, count=50))
    value = data.quantile(q)
    assert data.minimum() <= value <= data.maximum()
    assert data.quantile(0.1) <= data.quantile(0.5) <= data.quantile(0.9)
    assert data.minimum() <= data.mean() <= data.maximum()
    assert math.fsum(data.class_areas((0.0, 10.0)).values()) == pytest.approx(data.total_m2)


def test_band_integral() -> None:
    soil = BandIntegral(area_m2=20_000.0, integral=20_000.0 * 45.0)
    assert soil.mean == 45.0
    assert soil.per_hectare_total == 90.0
    assert BandIntegral(area_m2=0.0, integral=0.0).mean is None


def test_variable_summary_from_histogram() -> None:
    data = histogram({1: 10_000.0, 3: 30_000.0})
    summary = VariableSummary.from_histogram("slope", "%", data)
    assert summary.area_ha == 4.0
    assert summary.mean == pytest.approx(2.0)
    assert summary.median == pytest.approx(2 + 1 / 3)
    assert (summary.minimum, summary.maximum, summary.bin_width) == (0.0, 3.0, 1.0)
    assert summary.total is None
    assert not summary.open_top


def test_variable_summary_with_an_exact_integral() -> None:
    data = histogram({5: 10_000.0, 10: 10_000.0})
    exact = VariableSummary.from_histogram(
        "carbon", "t/ha", data, BandIntegral(area_m2=20_000.0, integral=20_000.0 * 6.0)
    )
    assert exact.mean == 6.0
    assert exact.total == 12.0
    assert exact.open_top
    clamped = VariableSummary.from_histogram(
        "people", "/ha", data, BandIntegral(area_m2=20_000.0, integral=20_000.0 * 50.0)
    )
    assert clamped.mean == clamped.maximum == 10.0
    no_data = VariableSummary.from_histogram(
        "people", "/ha", data, BandIntegral(area_m2=0.0, integral=0.0)
    )
    assert no_data.mean == pytest.approx(data.mean())


def test_scene_counts_and_the_best_month() -> None:
    counts = scene_counts({7: (12, 9), 8: (10, 9), 1: (20, 1)})
    assert len(counts) == 12
    assert counts[1] == SceneCount(month=2, scenes=0, clear=0)
    assert counts[1].clear_share == 0.0
    assert counts[6].clear_share == 0.75
    assert best_month(counts) == 8
    assert best_month(scene_counts({})) is None
    with pytest.raises(ValidationError, match="outnumber"):
        SceneCount(month=1, scenes=1, clear=2)
