from __future__ import annotations

from datetime import date

import pytest
from pydantic import TypeAdapter, ValidationError
from shapely.geometry import box

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import area_m2
from geosuite.domain.layers import (
    COARSE_STEP_M,
    INDEX_COST,
    MAX_COMPOSITE_PIXELS,
    SLOPE_COST,
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    IndexLayer,
    Layer,
    SlopeLayer,
    analysis_scale,
    class_of,
)
from geosuite.domain.statistics import Binning

DEM = AssetLayer(asset_id="NASA/NASADEM_HGT/001", select=("elevation",), native_scale_m=30.0)
RAIN = CompositeLayer(
    collection_id="UCSB-CHC/CHIRPS/V3/PENTAD",
    band="precipitation",
    first_year=2001,
    last_year=2003,
    statistic="total",
    grouping="period",
    native_scale_m=5566.0,
    images_per_year=72,
)
NDVI = IndexLayer(index="ndvi", start=date(2025, 8, 1), end=date(2025, 9, 1))


def test_asset_layer_bands_and_cost() -> None:
    assert DEM.bands == ("elevation",)
    assert (DEM.scale_m, DEM.cost, DEM.coarsen) == (30.0, 1.0, False)
    first_band = AssetLayer(asset_id="x", native_scale_m=30.0, pick="000_030")
    assert first_band.bands == ("value",)


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"mosaic": True, "pick": "a"}, "not both"),
        ({"select": ("a", "a")}, "unique"),
        ({"native_scale_m": 0}, "greater than 0"),
        ({"pick": ""}, "at least 1 character"),
    ],
)
def test_asset_layer_validation(fields: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        AssetLayer.model_validate({"asset_id": "x", "native_scale_m": 30.0, **fields})


def test_slope_layer() -> None:
    slope = SlopeLayer(dem=DEM)
    assert (slope.bands, slope.scale_m, slope.cost) == (("slope",), 30.0, SLOPE_COST)
    with pytest.raises(ValidationError, match="exactly one band"):
        SlopeLayer(dem=DEM.model_copy(update={"select": ("a", "b")}))


def test_composite_bands_by_grouping() -> None:
    assert RAIN.bands == ("period",)
    assert RAIN.cost == 3 * 72
    yearly = RAIN.model_copy(update={"grouping": "year"})
    assert yearly.bands == ("y2001", "y2002", "y2003")
    assert yearly.cost == 72
    monthly = RAIN.model_copy(update={"grouping": "month"})
    assert monthly.bands[0] == "m01"
    assert len(monthly.bands) == 12
    assert monthly.cost == 18.0
    assert list(RAIN.years) == [2001, 2002, 2003]
    assert RAIN.scale_m == 5566.0
    one_image = RAIN.model_copy(update={"grouping": "month", "images_per_year": 1})
    assert one_image.cost == 1.0
    with pytest.raises(ValidationError, match="first_year"):
        CompositeLayer.model_validate({**RAIN.model_dump(), "first_year": 2010})
    with pytest.raises(ValidationError, match="does not add up"):
        CompositeLayer.model_validate({**RAIN.model_dump(), "add": -273.15})
    mean = CompositeLayer.model_validate(
        {**RAIN.model_dump(), "statistic": "mean", "multiply": 0.02, "add": -273.15}
    )
    assert mean.add == -273.15


def test_index_layer() -> None:
    assert (NDVI.bands, NDVI.scale_m, NDVI.cost, NDVI.coarsen) == (
        ("ndvi",),
        10.0,
        INDEX_COST,
        True,
    )
    with pytest.raises(ValidationError, match="end after it starts"):
        IndexLayer(index="evi", start=date(2025, 8, 1), end=date(2025, 8, 1))


def test_classified_layer() -> None:
    classes = ClassifiedLayer(source=SlopeLayer(dem=DEM), breaks=(3, 8, 20, 45, 75))
    assert classes.bands == ("class",)
    assert classes.class_count == 6
    assert classes.source_band == "slope"
    assert (classes.scale_m, classes.cost, classes.coarsen) == (30.0, SLOPE_COST, False)
    assert ClassifiedLayer(source=NDVI, breaks=(0.2,)).coarsen
    for breaks in ((8, 3), (3, 3)):
        with pytest.raises(ValidationError, match="strictly ascending"):
            ClassifiedLayer(source=DEM, breaks=breaks)


def test_derived_layers_need_one_band() -> None:
    yearly = RAIN.model_copy(update={"grouping": "year"})
    binning = Binning(origin=0.0, width=10.0, count=600)
    binned = BinnedLayer(source=yearly, band="y2002", binning=binning)
    assert (binned.bands, binned.source_band) == (("bin",), "y2002")
    with pytest.raises(ValidationError, match="Name the band"):
        BinnedLayer(source=yearly, binning=binning)
    with pytest.raises(ValidationError, match="is not in"):
        BinnedLayer(source=yearly, band="y1999", binning=binning)


def test_keys_are_canonical_and_round_trip() -> None:
    layer = BinnedLayer(source=SlopeLayer(dem=DEM), binning=Binning(origin=0, width=0.5, count=400))
    assert layer.key() == BinnedLayer.model_validate_json(layer.model_dump_json()).key()
    assert layer.key() != layer.model_copy(update={"band": "slope"}).key()
    parsed = TypeAdapter(Layer).validate_json(layer.model_dump_json())
    assert parsed == layer
    assert isinstance(parsed, BinnedLayer)
    assert isinstance(parsed.source, SlopeLayer)


def test_class_of_matches_the_server_rule() -> None:
    assert [class_of(value, (3.0, 8.0)) for value in (0.0, 2.99, 3.0, 7.9, 8.0, 100.0)] == [
        1,
        1,
        2,
        2,
        3,
        3,
    ]


def test_analysis_scale_coarsens_only_large_composites() -> None:
    state = box(-51.0, -23.0, -40.0, -14.0)
    square = box(-44.0, -22.0, -43.0, -21.0)
    assert analysis_scale(DEM, state) == 30.0
    assert analysis_scale(NDVI, box(-44.0, -21.0, -43.9, -20.9)) == 10.0
    assert analysis_scale(NDVI, square) == 20.0
    coarse = analysis_scale(ClassifiedLayer(source=NDVI, breaks=(0.2,)), state)
    assert coarse % COARSE_STEP_M == 0
    pixels = area_m2(state, SIRGAS2000_GEOGRAPHIC) / coarse**2
    finer = area_m2(state, SIRGAS2000_GEOGRAPHIC) / (coarse - COARSE_STEP_M) ** 2
    assert pixels <= MAX_COMPOSITE_PIXELS < finer
