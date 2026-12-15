"""The recipe compiler on a mocked ``ee`` module: which server-side calls each recipe makes."""

from __future__ import annotations

import math
from datetime import date
from typing import Any
from unittest.mock import MagicMock, call

import pytest

from geosuite.adapters.earthengine.layers import (
    DEGREES_TO_RADIANS,
    EVI_EXPRESSION,
    GEOGRAPHIC_CRS,
    REFLECTANCE_SCALE,
    AssetResolver,
    Compiled,
    clear_pixels,
    compile_layer,
    reduction_grid,
)
from geosuite.domain.layers import (
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    IndexLayer,
    SlopeLayer,
)
from geosuite.domain.statistics import Binning
from geosuite.exceptions import EarthEngineError

DEM = AssetLayer(asset_id="NASA/NASADEM_HGT/001", select=("elevation",), native_scale_m=30.0)


def resolver(ee: MagicMock) -> AssetResolver:
    return AssetResolver(ee)


def test_a_stored_band_keeps_its_native_grid() -> None:
    ee = MagicMock(name="ee")
    compiled = compile_layer(ee, DEM, resolver(ee))
    image = ee.Image.return_value
    ee.Image.assert_called_once_with("NASA/NASADEM_HGT/001")
    image.select.assert_any_call(["elevation"])
    image.select.return_value.rename.assert_called_once_with(["elevation"])
    assert compiled.image is image.select.return_value.rename.return_value
    image.select.assert_any_call([0])
    assert compiled.projection is image.select.return_value.projection.return_value


def test_first_band_scale_and_offset() -> None:
    ee = MagicMock(name="ee")
    layer = AssetLayer(asset_id="x", native_scale_m=30.0, multiply=0.5, add=2.0)
    compiled = compile_layer(ee, layer, resolver(ee))
    first = ee.Image.return_value.select.return_value
    first.multiply.assert_called_once_with(0.5)
    first.multiply.return_value.add.assert_called_once_with(2.0)
    first.multiply.return_value.add.return_value.rename.assert_called_once_with(["value"])
    assert compiled.image is first.multiply.return_value.add.return_value.rename.return_value


def test_a_mosaic_takes_the_grid_of_the_first_image() -> None:
    ee = MagicMock(name="ee")
    layer = AssetLayer(
        asset_id="FAO/SOFO/1/TPP", select=("TPP_1km",), mosaic=True, native_scale_m=100
    )
    compiled = compile_layer(ee, layer, resolver(ee))
    collection = ee.ImageCollection.return_value
    collection.mosaic.return_value.select.assert_called_once_with(["TPP_1km"])
    first = collection.first.return_value
    assert compiled.projection is first.select.return_value.projection.return_value
    ee.Image.assert_not_called()


def test_a_picked_band_of_a_multiband_image() -> None:
    ee = MagicMock(name="ee")
    ee.data.getAsset.return_value = {
        "type": "IMAGE",
        "bands": [{"id": "textural_group_000_010cm"}, {"id": "textural_group_000_030cm"}],
    }
    picker = resolver(ee)
    layer = AssetLayer(asset_id="soil/group", pick="000_030", native_scale_m=30.0)
    compile_layer(ee, layer, picker)
    compile_layer(ee, layer, picker)
    ee.data.getAsset.assert_called_once_with("soil/group")  # looked up once
    ee.Image.assert_called_with("soil/group")
    ee.Image.return_value.select.assert_any_call(["textural_group_000_030cm"])


@pytest.mark.parametrize("kind", ["IMAGE_COLLECTION", "FOLDER"])
def test_a_picked_image_of_a_collection_or_folder(kind: str) -> None:
    ee = MagicMock(name="ee")
    ee.data.getAsset.return_value = {"type": kind}
    ee.data.listAssets.return_value = {
        "assets": [
            {"id": "soil/group/textural_group_000_010_v1"},
            {"name": "projects/x/assets/soil/group/textural_group_000_030_v1"},
        ]
    }
    image = resolver(ee).image("soil/group", "000_030")
    ee.data.listAssets.assert_called_once_with({"parent": "soil/group"})
    ee.Image.assert_called_once_with("projects/x/assets/soil/group/textural_group_000_030_v1")
    assert image is ee.Image.return_value


def test_a_pick_that_matches_nothing_lists_what_exists() -> None:
    ee = MagicMock(name="ee")
    ee.data.getAsset.return_value = {"type": "IMAGE_COLLECTION"}
    ee.data.listAssets.return_value = {"assets": [{"id": "soil/clay_000_010_v1"}]}
    with pytest.raises(
        EarthEngineError, match=r"No image in soil matches '000_030'; found: clay_000"
    ):
        resolver(ee).image("soil", "000_030")
    ee.data.getAsset.return_value = {"type": "IMAGE", "bands": []}
    with pytest.raises(EarthEngineError, match="No band of other matches 'x'; found: none"):
        resolver(ee).image("other", "x")


@pytest.mark.parametrize(
    ("info", "kind"), [({"type": "TABLE"}, "TABLE"), (None, "an unknown asset")]
)
def test_a_pick_needs_an_image_collection_or_folder(info: dict[str, str] | None, kind: str) -> None:
    ee = MagicMock(name="ee")
    ee.data.getAsset.return_value = info
    with pytest.raises(EarthEngineError, match=f"is {kind}, not an image"):
        resolver(ee).image("table", "x")


def test_slope_in_percent_on_the_grid_of_the_elevation_model() -> None:
    ee = MagicMock(name="ee")
    compiled = compile_layer(ee, SlopeLayer(dem=DEM), resolver(ee))
    dem = ee.Image.return_value.select.return_value.rename.return_value
    ee.Terrain.slope.assert_called_once_with(dem)
    degrees = ee.Terrain.slope.return_value
    degrees.multiply.assert_called_once_with(DEGREES_TO_RADIANS)
    tangent = degrees.multiply.return_value.tan.return_value
    tangent.multiply.assert_called_once_with(100.0)
    tangent.multiply.return_value.rename.assert_called_once_with(["slope"])
    assert compiled.projection is ee.Image.return_value.select.return_value.projection.return_value
    assert math.isclose(DEGREES_TO_RADIANS, math.pi / 180)


def composite(**changes: Any) -> CompositeLayer:
    fields: dict[str, Any] = {
        "collection_id": "UCSB-CHC/CHIRPS/V3/PENTAD",
        "band": "precipitation",
        "first_year": 2001,
        "last_year": 2002,
        "statistic": "total",
        "grouping": "period",
        "native_scale_m": 5566.0,
        "images_per_year": 72,
    }
    fields.update(changes)
    return CompositeLayer.model_validate(fields)


def test_a_mean_yearly_total() -> None:
    ee = MagicMock(name="ee")
    compiled = compile_layer(ee, composite(), resolver(ee))
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    ee.ImageCollection.return_value.filterDate.assert_called_once_with("2001-01-01", "2003-01-01")
    selected.sum.return_value.divide.assert_called_once_with(2)
    selected.sum.return_value.divide.return_value.rename.assert_called_once_with(["period"])
    native = selected.first.return_value.select.return_value.projection.return_value
    assert compiled.projection is native


def test_yearly_totals_one_band_per_year() -> None:
    ee = MagicMock(name="ee")
    compile_layer(ee, composite(grouping="year"), resolver(ee))
    assert ee.Filter.calendarRange.call_args_list == [
        call(2001, 2001, "year"),
        call(2002, 2002, "year"),
    ]
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    parts = ee.Image.cat.call_args.args[0]
    assert parts == [selected.filter.return_value.sum.return_value] * 2
    ee.Image.cat.return_value.rename.assert_called_once_with(["y2001", "y2002"])


def test_monthly_means_with_a_scale_and_offset() -> None:
    ee = MagicMock(name="ee")
    layer = composite(
        collection_id="MODIS/061/MOD11A2",
        band="LST_Day_1km",
        statistic="mean",
        grouping="month",
        multiply=0.02,
        add=-273.15,
    )
    compile_layer(ee, layer, resolver(ee))
    assert ee.Filter.calendarRange.call_count == 12
    assert ee.Filter.calendarRange.call_args_list[-1] == call(12, 12, "month")
    cat = ee.Image.cat.return_value
    cat.multiply.assert_called_once_with(0.02)
    cat.multiply.return_value.add.assert_called_once_with(-273.15)
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    selected.filter.return_value.mean.assert_called()


def test_monthly_totals_are_averaged_over_the_years() -> None:
    ee = MagicMock(name="ee")
    compile_layer(ee, composite(grouping="month"), resolver(ee))
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    selected.filter.return_value.sum.return_value.divide.assert_called_with(2)


def test_mean_of_the_whole_period() -> None:
    ee = MagicMock(name="ee")
    compile_layer(ee, composite(statistic="mean"), resolver(ee))
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    selected.mean.return_value.rename.assert_called_once_with(["period"])


@pytest.mark.parametrize("region", [None, "geometry"])
def test_ndvi_from_clear_sentinel2_pixels(region: str | None) -> None:
    ee = MagicMock(name="ee")
    layer = IndexLayer(index="ndvi", start=date(2025, 8, 1), end=date(2025, 9, 1))
    compiled = compile_layer(ee, layer, resolver(ee), region)
    scenes = ee.ImageCollection.return_value.filterDate.return_value
    ee.ImageCollection.return_value.filterDate.assert_called_once_with("2025-08-01", "2025-09-01")
    if region is None:
        scenes.filterBounds.assert_not_called()
        linked = scenes.linkCollection
    else:
        scenes.filterBounds.assert_called_once_with(region)
        linked = scenes.filterBounds.return_value.linkCollection
    assert linked.call_args.args[1] == ["cs_cdf"]
    median = linked.return_value.map.return_value.median.return_value
    median.divide.assert_called_once_with(REFLECTANCE_SCALE)
    median.divide.return_value.normalizedDifference.assert_called_once_with(["B8", "B4"])
    assert compiled.projection is None


def test_evi_is_clamped() -> None:
    ee = MagicMock(name="ee")
    layer = IndexLayer(index="evi", start=date(2025, 8, 1), end=date(2025, 9, 1))
    compiled = compile_layer(ee, layer, resolver(ee))
    scenes = ee.ImageCollection.return_value.filterDate.return_value
    reflectance = scenes.linkCollection.return_value.map.return_value.median.return_value.divide
    expression = reflectance.return_value.expression
    assert expression.call_args.args[0] == EVI_EXPRESSION
    assert set(expression.call_args.args[1]) == {"N", "R", "B"}
    expression.return_value.clamp.assert_called_once_with(-1, 1)
    assert compiled.image is expression.return_value.clamp.return_value.rename.return_value


def test_clear_pixels_keep_the_bands_where_the_score_passes() -> None:
    image = MagicMock(name="image")
    kept = clear_pixels(["B8", "B4"], "cs_cdf", 0.6)(image)
    image.select.assert_any_call(["B8", "B4"])
    image.select.assert_any_call("cs_cdf")
    image.select.return_value.gte.assert_called_once_with(0.6)
    assert kept is image.select.return_value.updateMask.return_value


def test_classes_count_the_breaks_passed() -> None:
    ee = MagicMock(name="ee")
    layer = ClassifiedLayer(source=SlopeLayer(dem=DEM), breaks=(3.0, 8.0, 20.0))
    compiled = compile_layer(ee, layer, resolver(ee))
    band = ee.Terrain.slope.return_value.multiply.return_value.tan.return_value.multiply
    source = band.return_value.rename.return_value.select
    source.assert_called_once_with(["slope"])
    selected = source.return_value
    assert selected.gte.call_args_list == [call(3.0), call(8.0), call(20.0)]
    total = selected.gte.return_value.add.return_value.add.return_value
    total.add.assert_called_once_with(1)
    total.add.return_value.toUint8.return_value.rename.assert_called_once_with(["class"])
    assert compiled.projection is not None


def test_bins_are_clamped_integers() -> None:
    ee = MagicMock(name="ee")
    layer = BinnedLayer(source=DEM, binning=Binning(origin=-100.0, width=5.0, count=820))
    compile_layer(ee, layer, resolver(ee))
    source = ee.Image.return_value.select.return_value.rename.return_value.select.return_value
    source.subtract.assert_called_once_with(-100.0)
    divided = source.subtract.return_value.divide
    divided.assert_called_once_with(5.0)
    clamp = divided.return_value.floor.return_value.add.return_value.clamp
    clamp.assert_called_once_with(1, 820)
    clamp.return_value.toInt32.return_value.rename.assert_called_once_with(["bin"])


def test_reduction_grid() -> None:
    native = Compiled(image="image", projection="projection")
    composite_grid = Compiled(image="image", projection=None)
    layer = IndexLayer(index="ndvi", start=date(2025, 8, 1), end=date(2025, 9, 1))
    assert reduction_grid(native, DEM, None) == {"crs": "projection"}
    assert reduction_grid(native, DEM, 60.0) == {"crs": "projection", "scale": 60.0}
    assert reduction_grid(composite_grid, layer, None) == {"crs": GEOGRAPHIC_CRS, "scale": 10.0}
    assert reduction_grid(composite_grid, layer, 100.0) == {"crs": GEOGRAPHIC_CRS, "scale": 100.0}
