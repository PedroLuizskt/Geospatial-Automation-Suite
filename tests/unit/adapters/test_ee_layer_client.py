"""The Earth Engine client on recipes: areas per value, sums per band, map pixels and scenes."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest
from numpy.typing import NDArray
from shapely.geometry import Polygon, box, shape

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.earthengine.client import (
    MAX_PIXELS,
    TILE_SCALE,
    EarthEngineClient,
    EeBackend,
    Sums,
)
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.core.geometry import to_polygonal
from geosuite.core.raster import PixelGrid
from geosuite.domain.layers import (
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    IndexLayer,
    Layer,
    SlopeLayer,
)
from geosuite.domain.statistics import BandIntegral, Binning, SceneCount
from geosuite.exceptions import ConfigurationError, EarthEngineError, QuotaExceededError
from geosuite.ports import CachePolicy

REGION = box(-43.5, -21.9, -43.4, -21.8)
DEM = AssetLayer(asset_id="NASA/NASADEM_HGT/001", select=("elevation",), native_scale_m=30.0)
SLOPE_CLASSES = ClassifiedLayer(source=SlopeLayer(dem=DEM), breaks=(3.0, 8.0, 20.0, 45.0, 75.0))
SOIL = AssetLayer(
    asset_id="soil/carbon", select=("carbon_2000", "carbon_2024"), native_scale_m=30.0
)
NDVI = BinnedLayer(
    source=IndexLayer(index="ndvi", start=date(2025, 8, 1), end=date(2025, 9, 1)),
    binning=Binning(origin=-1.0, width=0.01, count=200),
)
TIMED_OUT = RuntimeError("Computation timed out.")


@dataclass
class LayerBackend:
    """Answers per unit of area of ``REGION``, so split parts add up to the whole."""

    areas: dict[int, float] = field(default_factory=lambda: {1: 4.0e6, 2: 1.0e6, 0: 5.0})
    fail: Exception | None = None
    fail_above: float | None = None
    calls: list[tuple[str, tuple[str, ...], float | None, Polygon]] = field(default_factory=list)
    scenes: dict[str, list[int]] = field(default_factory=lambda: {"7": [12, 9], "8": [10, 9]})

    def _share(self, method: str, names: Sequence[str], scale: float | None, region: Any) -> float:
        part = to_polygonal(shape(region))
        self.calls.append((method, tuple(names), scale, part))  # type: ignore[arg-type]
        if self.fail is not None and (self.fail_above is None or part.area > self.fail_above):
            raise self.fail
        return part.area / REGION.area

    def value_areas(
        self, layer: Layer, region: dict[str, Any], scale_m: float | None
    ) -> list[dict[str, float]]:
        share = self._share("value_areas", layer.bands, scale_m, region)
        return [{"class": value, "sum": area * share} for value, area in self.areas.items()]

    def band_integrals(
        self, layer: Layer, bands: Sequence[str], region: dict[str, Any], scale_m: float | None
    ) -> Sums:
        del layer
        share = self._share("band_integrals", bands, scale_m, region)
        return {band: {"area": 2.0e4 * share, "integral": 9.0e5 * share} for band in bands}

    def layer_pixels(
        self, layer: Layer, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        self._share("layer_pixels", layer.bands, None, region)
        return np.full((grid.height, grid.width), 2, dtype=np.uint8)

    def monthly_scenes(
        self,
        collection_id: str,
        region: dict[str, Any],
        year: int,
        cloud_property: str,
        max_cloud: float,
    ) -> dict[str, list[int]]:
        del collection_id, cloud_property, max_cloud
        self._share("monthly_scenes", [str(year)], None, region)
        return self.scenes

    # Land cover calls are not used here.
    def grouped_areas(self, *_args: Any) -> dict[str, list[dict[str, float]]]:
        raise NotImplementedError

    def pixels(self, *_args: Any) -> NDArray[np.uint8]:
        raise NotImplementedError


def client(
    backend: LayerBackend, tmp_path: Path, policy: CachePolicy = CachePolicy.DEFAULT
) -> EarthEngineClient:
    return EarthEngineClient(backend, DiskCache(tmp_path / "cache", ttl=None), policy=policy)


def test_value_areas_drop_zero_and_are_cached(tmp_path: Path) -> None:
    backend = LayerBackend()
    areas = client(backend, tmp_path).value_areas(SLOPE_CLASSES, REGION, label="JF")
    assert areas == {1: 4.0e6, 2: 1.0e6}
    assert backend.calls[0][:3] == ("value_areas", ("class",), None)  # native grid
    again = client(backend, tmp_path, CachePolicy.OFFLINE).value_areas(SLOPE_CLASSES, REGION)
    assert again == areas
    assert len(backend.calls) == 1


def test_another_recipe_is_another_request(tmp_path: Path) -> None:
    backend = LayerBackend()
    gateway = client(backend, tmp_path)
    gateway.value_areas(SLOPE_CLASSES, REGION)
    gateway.value_areas(SLOPE_CLASSES.model_copy(update={"breaks": (3.0, 8.0)}), REGION)
    assert len(backend.calls) == 2


def test_composites_of_large_regions_use_coarser_pixels(tmp_path: Path) -> None:
    backend = LayerBackend()
    state = box(-51.0, -23.0, -40.0, -14.0)
    client(backend, tmp_path).value_areas(NDVI, state, label="MG")
    scales = {scale for _, _, scale, _ in backend.calls}
    assert scales == {140.0}
    assert len(backend.calls) > 1  # still split: a composite is heavy


def test_large_value_areas_are_split_and_summed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    backend = LayerBackend()
    state = box(-51.0, -23.0, -40.0, -14.0)
    with caplog.at_level(logging.INFO, logger="geosuite"):
        areas = client(backend, tmp_path).value_areas(SLOPE_CLASSES, state, label="MG")
    assert len(backend.calls) > 10
    assert areas[1] == pytest.approx(4.0e6 * state.area / REGION.area)
    assert "value areas of MG split into" in caplog.text


def test_single_values_that_time_out_are_retried_in_quarters(tmp_path: Path) -> None:
    backend = LayerBackend(fail=TIMED_OUT, fail_above=REGION.area / 3)
    areas = client(backend, tmp_path).value_areas(SLOPE_CLASSES, REGION)
    assert areas[1] == pytest.approx(4.0e6)
    assert len(backend.calls) == 5


def test_band_integrals_per_band(tmp_path: Path) -> None:
    backend = LayerBackend()
    sums = client(backend, tmp_path).band_integrals(SOIL, REGION, label="JF")
    assert sums == {
        "carbon_2000": BandIntegral(area_m2=2.0e4, integral=9.0e5),
        "carbon_2024": BandIntegral(area_m2=2.0e4, integral=9.0e5),
    }
    assert sums["carbon_2024"].mean == 45.0
    assert backend.calls[0][1] == ("carbon_2000", "carbon_2024")


def test_band_integrals_halve_the_bands_on_time_out(tmp_path: Path) -> None:
    @dataclass
    class TwoBandsTooMany(LayerBackend):
        def band_integrals(
            self, layer: Layer, bands: Sequence[str], region: dict[str, Any], scale_m: float | None
        ) -> Sums:
            if len(bands) > 1:
                self.calls.append(("band_integrals", tuple(bands), scale_m, REGION))
                raise TIMED_OUT
            return super().band_integrals(layer, bands, region, scale_m)

    backend = TwoBandsTooMany()
    sums = client(backend, tmp_path).band_integrals(SOIL, REGION)
    assert sums["carbon_2000"].area_m2 == pytest.approx(2.0e4)
    assert [names for _, names, _, _ in backend.calls] == [
        ("carbon_2000", "carbon_2024"),
        ("carbon_2000",),
        ("carbon_2024",),
    ]


def test_layer_errors_are_translated(tmp_path: Path) -> None:
    backend = LayerBackend(fail=RuntimeError("Too many concurrent aggregations"))
    with pytest.raises(QuotaExceededError, match="value areas of JF"):
        client(backend, tmp_path).value_areas(SLOPE_CLASSES, REGION, label="JF")
    backend.fail = original = ConfigurationError("set GEOSUITE_EE_PROJECT")
    with pytest.raises(ConfigurationError) as excinfo:
        client(backend, tmp_path).band_integrals(SOIL, REGION)
    assert excinfo.value is original


def grid(width: int = 40, height: int = 30) -> PixelGrid:
    return PixelGrid.covering(
        "EPSG:31983", (660_000.0, 670_000.0, 7_580_000.0, 7_587_500.0), (width, height)
    )


def test_layer_pixels_are_cached(tmp_path: Path) -> None:
    backend = LayerBackend()
    values = client(backend, tmp_path).layer_pixels(SLOPE_CLASSES, REGION, grid(), label="JF")
    assert values.shape == (30, 40)
    assert set(np.unique(values)) == {2}
    client(backend, tmp_path, CachePolicy.OFFLINE).layer_pixels(SLOPE_CLASSES, REGION, grid())
    assert len(backend.calls) == 1


def test_layer_pixel_errors_name_the_recipe(tmp_path: Path) -> None:
    backend = LayerBackend(fail=RuntimeError("Image.load: asset not found"))
    with pytest.raises(EarthEngineError, match=r"map pixels of JF \(classified, 40x30\)"):
        client(backend, tmp_path).layer_pixels(SLOPE_CLASSES, REGION, grid(), label="JF")


def test_monthly_scenes_are_counted_once(tmp_path: Path) -> None:
    backend = LayerBackend()
    counts = client(backend, tmp_path).monthly_scenes(
        "COPERNICUS/S2_SR_HARMONIZED",
        REGION,
        2025,
        cloud_property="CLOUDY_PIXEL_PERCENTAGE",
        max_cloud=20.0,
        label="JF",
    )
    assert len(counts) == 12
    assert counts[6] == SceneCount(month=7, scenes=12, clear=9)
    assert counts[0] == SceneCount(month=1, scenes=0, clear=0)
    client(backend, tmp_path, CachePolicy.OFFLINE).monthly_scenes(
        "COPERNICUS/S2_SR_HARMONIZED",
        REGION,
        2025,
        cloud_property="CLOUDY_PIXEL_PERCENTAGE",
        max_cloud=20.0,
    )
    assert len(backend.calls) == 1


def test_monthly_scene_errors_are_translated(tmp_path: Path) -> None:
    backend = LayerBackend(fail=RuntimeError("Collection.size: bad filter"))
    with pytest.raises(EarthEngineError, match="scene counts of region"):
        client(backend, tmp_path).monthly_scenes(
            "S2", REGION, 2025, cloud_property="CLOUDY", max_cloud=20.0
        )
    backend.fail = original = ConfigurationError("no project")
    with pytest.raises(ConfigurationError) as excinfo:
        client(backend, tmp_path).monthly_scenes(
            "S2", REGION, 2024, cloud_property="CLOUDY", max_cloud=20.0
        )
    assert excinfo.value is original


# ---------------------------------------------------------------------------
# EeBackend on a mocked ``ee`` module
# ---------------------------------------------------------------------------
class EEException(Exception):  # noqa: N818 - the name of the ee exception
    """Stand-in for ``ee.EEException``."""


def backend_on() -> tuple[EeBackend, MagicMock]:
    ee = MagicMock(name="ee")
    ee.EEException = EEException
    return EeBackend(EarthEngineSession("demo-project", module=ee)), ee


GEOJSON = {"type": "Polygon", "coordinates": [list(REGION.exterior.coords)]}


def test_backend_value_areas_group_the_pixel_area_by_value() -> None:
    backend, ee = backend_on()
    reduced = ee.Image.pixelArea.return_value.addBands.return_value.reduceRegion
    reduced.return_value.get.return_value.getInfo.return_value = [{"class": 1, "sum": 2.0}]
    groups = backend.value_areas(SLOPE_CLASSES, GEOJSON, None)
    assert groups == [{"class": 1, "sum": 2.0}]
    ee.Reducer.sum.return_value.group.assert_called_once_with(groupField=1, groupName="class")
    options = reduced.call_args.kwargs
    assert options["geometry"] is ee.Geometry.return_value
    assert options["maxPixels"] == MAX_PIXELS
    assert options["tileScale"] == TILE_SCALE
    assert "crs" in options
    assert "scale" not in options  # the native grid of the elevation model
    reduced.return_value.get.assert_called_once_with("groups")


def test_backend_value_areas_without_groups() -> None:
    backend, ee = backend_on()
    reduced = ee.Image.pixelArea.return_value.addBands.return_value.reduceRegion
    reduced.return_value.get.return_value.getInfo.return_value = None
    assert backend.value_areas(NDVI, GEOJSON, 140.0) == []
    assert reduced.call_args.kwargs["scale"] == 140.0
    assert reduced.call_args.kwargs["crs"] == "EPSG:4326"


def test_backend_band_integrals_add_area_and_value_times_area() -> None:
    backend, ee = backend_on()
    selected = ee.Image.return_value.select.return_value.rename.return_value.select.return_value
    covered = selected.mask.return_value.multiply.return_value.rename.return_value
    reduce = covered.addBands.return_value.reduceRegion
    reduce.return_value.getInfo.return_value = {
        "area_carbon_2000": 10.0,
        "value_carbon_2000": 450.0,
        "area_carbon_2024": None,
    }
    sums = backend.band_integrals(SOIL, ["carbon_2000", "carbon_2024"], GEOJSON, None)
    assert sums == {
        "carbon_2000": {"area": 10.0, "integral": 450.0},
        "carbon_2024": {"area": 0.0, "integral": 0.0},
    }
    selected.mask.return_value.multiply.return_value.rename.assert_called_once_with(
        ["area_carbon_2000", "area_carbon_2024"]
    )
    selected.multiply.return_value.rename.assert_called_once_with(
        ["value_carbon_2000", "value_carbon_2024"]
    )
    assert reduce.call_args.kwargs["reducer"] is ee.Reducer.sum.return_value
    reduce.return_value.getInfo.return_value = None
    assert backend.band_integrals(SOIL, ["carbon_2000"], GEOJSON, None) == {
        "carbon_2000": {"area": 0.0, "integral": 0.0}
    }


def test_backend_layer_pixels_clip_and_fill_with_zero() -> None:
    backend, ee = backend_on()
    expected = np.ones((3, 4), dtype=np.uint8)
    ee.data.computePixels.return_value = expected
    target = PixelGrid.covering("EPSG:31983", (0.0, 40.0, 0.0, 30.0), (4, 3))
    values = backend.layer_pixels(SLOPE_CLASSES, GEOJSON, target)
    assert np.array_equal(values, expected)
    request = ee.data.computePixels.call_args.args[0]
    request["expression"].assert_not_called()
    classes = ee.Terrain.slope.return_value.multiply.return_value.tan.return_value.multiply
    renamed = classes.return_value.rename.return_value.select.return_value.gte.return_value
    final = renamed.add.return_value.add.return_value.add.return_value.add.return_value.add
    clipped = final.return_value.toUint8.return_value.rename.return_value.select.return_value.clip
    clipped.assert_called_once_with(ee.Geometry.return_value)
    clipped.return_value.unmask.assert_called_once_with(0, False)


def test_backend_monthly_scenes_count_in_one_request() -> None:
    backend, ee = backend_on()
    ee.Dictionary.return_value.getInfo.return_value = {"8": [10, 9]}
    counts = backend.monthly_scenes("S2", GEOJSON, 2025, "CLOUDY_PIXEL_PERCENTAGE", 20.0)
    assert counts == {"8": [10, 9]}
    collection = ee.ImageCollection.return_value
    collection.filterBounds.assert_called_once_with(ee.Geometry.return_value)
    collection.filterBounds.return_value.filterDate.assert_called_once_with(
        "2025-01-01", "2026-01-01"
    )
    ee.Filter.lt.assert_called_with("CLOUDY_PIXEL_PERCENTAGE", 20.0)
    assert ee.Filter.calendarRange.call_count == 12
    assert len(ee.Dictionary.call_args.args[0]) == 12
    ee.Dictionary.return_value.getInfo.return_value = None
    assert backend.monthly_scenes("S2", GEOJSON, 2025, "CLOUDY", 20.0) == {}


def test_the_resolver_is_created_once_per_backend() -> None:
    backend, ee = backend_on()
    layer = AssetLayer(asset_id="soil", pick="000_030", native_scale_m=30.0)
    ee.data.getAsset.return_value = {"type": "IMAGE", "bands": [{"id": "g_000_030"}]}
    backend.value_areas(layer, GEOJSON, None)
    backend.value_areas(layer, GEOJSON, None)
    ee.data.getAsset.assert_called_once_with("soil")


def test_composite_layers_reduce_on_the_first_image_grid() -> None:
    backend, ee = backend_on()
    layer = BinnedLayer(
        source=CompositeLayer(
            collection_id="MODIS/061/MOD11A2",
            band="LST_Day_1km",
            first_year=2016,
            last_year=2025,
            statistic="mean",
            grouping="period",
            multiply=0.02,
            add=-273.15,
            native_scale_m=1000.0,
            images_per_year=46,
        ),
        binning=Binning(origin=-10.0, width=0.1, count=800),
    )
    backend.value_areas(layer, GEOJSON, None)
    reduced = ee.Image.pixelArea.return_value.addBands.return_value.reduceRegion
    selected = ee.ImageCollection.return_value.filterDate.return_value.select.return_value
    native = selected.first.return_value.select.return_value.projection.return_value
    assert reduced.call_args.kwargs["crs"] is native
