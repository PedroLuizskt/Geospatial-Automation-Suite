from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
    MAX_SPLIT_DEPTH,
    TILE_SCALE,
    TRANSITION_FACTOR,
    EarthEngineClient,
    EeBackend,
    Expression,
    region_digest,
    simplify_for_grid,
)
from geosuite.adapters.earthengine.errors import RequestTooLargeError
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.core.geometry import Polygonal, to_polygonal
from geosuite.core.raster import PixelGrid
from geosuite.exceptions import (
    ConfigurationError,
    DataSourceError,
    EarthEngineError,
    GeoSuiteError,
    QuotaExceededError,
)
from geosuite.ports import CachePolicy

ASSET = "projects/mapbiomas-public/assets/brazil/lulc/collection11/coverage"
REGION = box(-43.5, -21.9, -43.4, -21.8)
TIMED_OUT = RuntimeError("Computation timed out.")
type Failure = Callable[[Mapping[str, Expression], Polygonal], Exception | None]


def never(_expressions: Mapping[str, Expression], _region: Polygonal) -> Exception | None:
    return None


@dataclass
class FakeBackend:
    """Answers like Earth Engine: areas proportional to the share of ``REGION`` requested."""

    areas: Mapping[str, Mapping[int, float]] = field(default_factory=dict)
    fail: Failure = never
    pixel_values: NDArray[np.uint8] | None = None
    pixel_error: Exception | None = None
    calls: list[tuple[tuple[str, ...], Polygonal]] = field(default_factory=list)
    pixel_calls: list[tuple[str, dict[str, Any], PixelGrid]] = field(default_factory=list)

    def grouped_areas(
        self, asset_id: str, expressions: Mapping[str, Expression], region: dict[str, Any]
    ) -> dict[str, list[dict[str, float]]]:
        assert asset_id == ASSET
        part = to_polygonal(shape(region))
        self.calls.append((tuple(expressions), part))
        error = self.fail(expressions, part)
        if error is not None:
            raise error
        share = part.area / REGION.area
        return {
            name: [
                {"class": value, "sum": area * share} for value, area in self.areas[name].items()
            ]
            for name in expressions
        }

    def pixels(
        self, asset_id: str, band: str, region: dict[str, Any], grid: PixelGrid
    ) -> NDArray[np.uint8]:
        assert asset_id == ASSET
        self.pixel_calls.append((band, region, grid))
        if self.pixel_error is not None:
            raise self.pixel_error
        if self.pixel_values is not None:
            return self.pixel_values
        return np.full((grid.height, grid.width), 3, dtype=np.uint8)

    # Recipe calls are covered in test_ee_layer_client.py.
    def value_areas(self, *_args: Any) -> list[dict[str, float]]:
        raise NotImplementedError

    def band_integrals(self, *_args: Any) -> dict[str, dict[str, float]]:
        raise NotImplementedError

    def layer_pixels(self, *_args: Any) -> NDArray[np.uint8]:
        raise NotImplementedError

    def monthly_scenes(self, *_args: Any) -> dict[str, list[int]]:
        raise NotImplementedError


def client(
    backend: FakeBackend,
    tmp_path: Path,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    scale_m: float = 30.0,
) -> EarthEngineClient:
    return EarthEngineClient(
        backend, DiskCache(tmp_path / "cache", ttl=None), policy=policy, scale_m=scale_m
    )


AREAS = {
    "classification_1985": {3: 6.0e6, 15: 4.0e6, 0: 1.0e5},
    "classification_2025": {3: 5.0e6, 15: 5.0e6},
}


def test_class_areas_in_one_cached_request(tmp_path: Path) -> None:
    backend = FakeBackend(AREAS)
    bands = ["classification_1985", "classification_2025"]
    first = client(backend, tmp_path).class_areas(ASSET, bands, REGION, label="JF")
    assert first == {
        "classification_1985": {3: 6.0e6, 15: 4.0e6},  # 0 (not mapped) is dropped
        "classification_2025": {3: 5.0e6, 15: 5.0e6},
    }
    assert len(backend.calls) == 1
    again = client(backend, tmp_path, policy=CachePolicy.OFFLINE).class_areas(ASSET, bands, REGION)
    assert again == first
    assert len(backend.calls) == 1


def test_band_order_does_not_change_the_cache_entry(tmp_path: Path) -> None:
    backend = FakeBackend(AREAS)
    gateway = client(backend, tmp_path)
    gateway.class_areas(ASSET, ["classification_1985", "classification_2025"], REGION)
    gateway.class_areas(ASSET, ["classification_2025", "classification_1985"], REGION)
    assert len(backend.calls) == 1


def test_refresh_asks_again(tmp_path: Path) -> None:
    backend = FakeBackend(AREAS)
    client(backend, tmp_path).class_areas(ASSET, ["classification_1985"], REGION)
    client(backend, tmp_path, policy=CachePolicy.REFRESH).class_areas(
        ASSET, ["classification_1985"], REGION
    )
    assert len(backend.calls) == 2


def test_offline_without_cache_fails(tmp_path: Path) -> None:
    gateway = client(FakeBackend(AREAS), tmp_path, policy=CachePolicy.OFFLINE)
    with pytest.raises(DataSourceError, match="offline mode"):
        gateway.class_areas(ASSET, ["classification_1985"], REGION)


def test_groups_without_class_or_sum_are_ignored_and_repeats_added(tmp_path: Path) -> None:
    class Messy(FakeBackend):
        def grouped_areas(
            self, asset_id: str, expressions: Mapping[str, Expression], region: dict[str, Any]
        ) -> dict[str, list[dict[str, Any]]]:
            del asset_id, region
            return {
                name: [{"class": 3.0, "sum": 1.0}, {"class": 3, "sum": 2.0}, {"sum": 5.0}, {}]
                for name in expressions
            }

    areas = client(Messy(), tmp_path).class_areas(ASSET, ["b"], REGION)
    assert areas == {"b": {3: 3.0}}


def test_transitions_are_decoded_and_unmapped_pairs_dropped(tmp_path: Path) -> None:
    pair = ("classification_1985", "classification_2025")
    encoded = {
        3 * TRANSITION_FACTOR + 15: 2.0e6,
        3 * TRANSITION_FACTOR + 3: 4.0e6,
        15: 1.0e5,  # from 0: outside the 1985 map
        3 * TRANSITION_FACTOR: 1.0e5,  # to 0
    }
    backend = FakeBackend({"classification_1985>classification_2025": encoded})
    moved = client(backend, tmp_path).transition_areas(ASSET, [pair], REGION, label="JF")
    assert moved == {pair: {(3, 15): 2.0e6, (3, 3): 4.0e6}}
    assert backend.calls[0][0] == ("classification_1985>classification_2025",)


def test_large_regions_are_split_and_summed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    backend = FakeBackend(AREAS)
    with caplog.at_level(logging.INFO, logger="geosuite"):
        areas = client(backend, tmp_path, scale_m=1.0).class_areas(
            ASSET, ["classification_1985", "classification_2025"], REGION, label="Big"
        )
    assert len({part.wkt for _, part in backend.calls}) > 1
    assert areas["classification_1985"][3] == pytest.approx(6.0e6)
    assert areas["classification_2025"][15] == pytest.approx(5.0e6)
    assert "Earth Engine: class areas of Big split into" in caplog.text


def test_too_large_requests_are_retried_with_half_the_bands(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def many_bands(expressions: Mapping[str, Expression], _region: Polygonal) -> Exception | None:
        return TIMED_OUT if len(expressions) > 1 else None

    backend = FakeBackend(AREAS, fail=many_bands)
    areas = client(backend, tmp_path).class_areas(
        ASSET, ["classification_1985", "classification_2025"], REGION
    )
    assert areas["classification_2025"] == {3: 5.0e6, 15: 5.0e6}
    assert [names for names, _ in backend.calls] == [
        ("classification_1985", "classification_2025"),
        ("classification_1985",),
        ("classification_2025",),
    ]
    assert "retrying with half the bands" in caplog.text


def test_too_large_single_bands_are_retried_in_quarters(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    def big_parts(_expressions: Mapping[str, Expression], region: Polygonal) -> Exception | None:
        return TIMED_OUT if region.area > REGION.area / 3 else None

    backend = FakeBackend(AREAS, fail=big_parts)
    areas = client(backend, tmp_path).class_areas(ASSET, ["classification_1985"], REGION)
    assert areas["classification_1985"][3] == pytest.approx(6.0e6)
    assert len(backend.calls) == 5  # the whole region, then four quarters
    assert "retrying in four parts" in caplog.text


def test_splitting_stops_at_the_maximum_depth(tmp_path: Path) -> None:
    def always(_expressions: Mapping[str, Expression], _region: Polygonal) -> Exception | None:
        return TIMED_OUT

    backend = FakeBackend(AREAS, fail=always)
    with pytest.raises(RequestTooLargeError, match="could not finish class areas of region"):
        client(backend, tmp_path).class_areas(ASSET, ["classification_1985"], REGION)
    assert len(backend.calls) == 1 + MAX_SPLIT_DEPTH  # depth first: one quarter per level


def test_quota_errors_are_not_retried(tmp_path: Path) -> None:
    def quota(_expressions: Mapping[str, Expression], _region: Polygonal) -> Exception | None:
        return RuntimeError("Quota exceeded")

    backend = FakeBackend(AREAS, fail=quota)
    with pytest.raises(QuotaExceededError):
        client(backend, tmp_path).class_areas(ASSET, ["classification_1985"], REGION)
    assert len(backend.calls) == 1


@pytest.mark.parametrize(
    "original",
    [EarthEngineError("already translated"), ConfigurationError("set GEOSUITE_EE_PROJECT")],
)
def test_geosuite_errors_from_the_backend_pass_through(
    tmp_path: Path, original: GeoSuiteError
) -> None:

    def translated(_expressions: Mapping[str, Expression], _region: Polygonal) -> Exception | None:
        return original

    with pytest.raises(GeoSuiteError) as excinfo:
        client(FakeBackend(AREAS, fail=translated), tmp_path).class_areas(ASSET, ["b"], REGION)
    assert excinfo.value is original


def grid(width: int = 40, height: int = 30) -> PixelGrid:
    return PixelGrid.covering(
        "EPSG:31983", (660_000.0, 670_000.0, 7_580_000.0, 7_587_500.0), (width, height)
    )


def test_class_pixels_are_cached_as_arrays(tmp_path: Path) -> None:
    backend = FakeBackend()
    values = client(backend, tmp_path).class_pixels(ASSET, "b", REGION, grid(), label="JF 2025")
    assert values.shape == (30, 40)
    assert values.dtype == np.uint8
    assert set(np.unique(values)) == {3}
    again = client(backend, tmp_path, policy=CachePolicy.OFFLINE).class_pixels(
        ASSET, "b", REGION, grid()
    )
    assert np.array_equal(values, again)
    assert len(backend.pixel_calls) == 1
    client(backend, tmp_path).class_pixels(ASSET, "b", REGION, grid(20, 15))
    assert len(backend.pixel_calls) == 2  # another grid is another request


def test_class_pixels_reject_a_wrong_shape(tmp_path: Path) -> None:
    backend = FakeBackend(pixel_values=np.zeros((2, 2), dtype=np.uint8))
    with pytest.raises(EarthEngineError, match="expected 30x40 pixels, got"):
        client(backend, tmp_path).class_pixels(ASSET, "b", REGION, grid())


def test_class_pixel_errors_are_translated(tmp_path: Path) -> None:
    backend = FakeBackend(pixel_error=RuntimeError("Too many requests"))
    with pytest.raises(QuotaExceededError, match="map pixels of region"):
        client(backend, tmp_path).class_pixels(ASSET, "b", REGION, grid())
    backend.pixel_error = original = ConfigurationError("set GEOSUITE_EE_PROJECT")
    with pytest.raises(ConfigurationError) as excinfo:
        client(backend, tmp_path).class_pixels(ASSET, "b", REGION, grid())
    assert excinfo.value is original


def test_the_map_region_is_simplified_before_it_is_sent(tmp_path: Path) -> None:
    ring = [(-43.5 + i / 10_000, -21.9 + (i % 2) / 1_000_000) for i in range(1001)]
    wiggly = Polygon([*ring, (-43.4, -21.8), (-43.5, -21.8)])
    backend = FakeBackend()
    client(backend, tmp_path).class_pixels(ASSET, "b", wiggly, grid())
    sent = shape(backend.pixel_calls[0][1])
    assert isinstance(sent, Polygon)
    assert len(sent.exterior.coords) < 10
    assert sent.symmetric_difference(wiggly).area < 1e-4 * wiggly.area


def test_simplify_for_grid_in_degrees_and_meters() -> None:
    wiggly = Polygon([(0, 0), (0.5, 0.0001), (1, 0), (1, 1), (0, 1)])
    geographic = PixelGrid.covering("EPSG:4674", (0.0, 1.0, 0.0, 1.0), (10, 10))
    coarse = simplify_for_grid(wiggly, geographic)
    assert isinstance(coarse, Polygon)
    assert len(coarse.exterior.coords) == 5
    fine = PixelGrid.covering("EPSG:4674", (0.0, 1.0, 0.0, 1.0), (100_000, 100_000))
    detailed = simplify_for_grid(wiggly, fine)
    assert isinstance(detailed, Polygon)
    assert len(detailed.exterior.coords) == 6
    assert simplify_for_grid(REGION, grid()).equals(REGION)


def test_region_digest_ignores_vertex_order() -> None:
    reversed_ring = Polygon(list(REGION.exterior.coords)[::-1])
    assert region_digest(REGION) == region_digest(reversed_ring)
    assert region_digest(REGION) != region_digest(box(-43.5, -21.9, -43.4, -21.85))
    assert len(region_digest(REGION)) == 64


# ---------------------------------------------------------------------------
# EeBackend on a mocked ``ee`` module
# ---------------------------------------------------------------------------
class EEException(Exception):  # noqa: N818 - the name of the ee exception
    """Stand-in for ``ee.EEException``."""


def mocked_ee() -> MagicMock:
    ee = MagicMock(name="ee")
    ee.EEException = EEException
    return ee


def backend_on(ee: MagicMock) -> EeBackend:
    return EeBackend(EarthEngineSession("demo-project", module=ee))


def test_grouped_areas_builds_one_dictionary_request() -> None:
    ee = mocked_ee()
    ee.Dictionary.return_value.getInfo.return_value = {
        "classification_2025": [{"class": 3, "sum": 1.0}],
        "a>b": None,
    }
    region = {"type": "Polygon", "coordinates": [list(REGION.exterior.coords)]}
    raw = backend_on(ee).grouped_areas(
        ASSET, {"classification_2025": "classification_2025", "a>b": ("a", "b")}, region
    )
    assert raw == {"classification_2025": [{"class": 3, "sum": 1.0}], "a>b": []}
    ee.Initialize.assert_called_once_with(project="demo-project")
    ee.Geometry.assert_called_once_with(region, None, False)
    image = ee.Image.return_value
    image.select.assert_any_call([0])
    image.select.assert_any_call(["classification_2025"])
    image.select.assert_any_call(["a"])
    image.select.assert_any_call(["b"])
    image.select.return_value.toInt32.return_value.multiply.assert_called_once_with(
        TRANSITION_FACTOR
    )
    # The summed area comes first and the class (group) band last.
    ee.Reducer.sum.return_value.group.assert_called_once_with(groupField=1, groupName="class")
    stacked = ee.Image.pixelArea.return_value.addBands
    assert stacked.call_args_list[0].args == (image.select.return_value,)
    reduce = stacked.return_value.reduceRegion
    assert reduce.call_count == 2
    options = reduce.call_args.kwargs
    assert options["reducer"] is ee.Reducer.sum.return_value.group.return_value
    assert options["geometry"] is ee.Geometry.return_value
    assert options["crs"] is image.select.return_value.projection.return_value  # native grid
    assert options["maxPixels"] == MAX_PIXELS
    assert options["tileScale"] == TILE_SCALE


def structured(values: NDArray[np.uint8]) -> NDArray[Any]:
    array = np.zeros(values.shape, dtype=[("classification_2025", np.uint8)])
    array["classification_2025"] = values
    return array


def test_pixels_use_the_epsg_code_first() -> None:
    ee = mocked_ee()
    expected = np.arange(12, dtype=np.uint8).reshape(3, 4)
    ee.data.computePixels.return_value = structured(expected)
    target = PixelGrid.covering("EPSG:31983", (0.0, 40.0, 0.0, 30.0), (4, 3))
    values = backend_on(ee).pixels(ASSET, "classification_2025", {"type": "Polygon"}, target)
    assert np.array_equal(values, expected)
    request = ee.data.computePixels.call_args.args[0]
    assert request["fileFormat"] == "NUMPY_NDARRAY"
    assert request["grid"]["crsCode"] == "EPSG:31983"
    assert request["grid"]["dimensions"] == {"width": 4, "height": 3}
    assert request["grid"]["affineTransform"] == target.affine()
    clipped = ee.Image.return_value.select.return_value.clip
    clipped.return_value.unmask.assert_called_once_with(0, False)


def test_pixels_fall_back_to_the_wkt() -> None:
    ee = mocked_ee()
    plain = np.ones((3, 4), dtype=np.uint8)
    ee.data.computePixels.side_effect = [EEException("Unknown CRS"), plain]
    target = PixelGrid.covering("EPSG:31983", (0.0, 40.0, 0.0, 30.0), (4, 3))
    values = backend_on(ee).pixels(ASSET, "b", {"type": "Polygon"}, target)
    assert np.array_equal(values, plain)
    second = ee.data.computePixels.call_args_list[1].args[0]
    assert second["grid"]["crsWkt"] == target.crs_wkt
    assert "crsCode" not in second["grid"]


def test_pixels_raise_the_last_failure() -> None:
    ee = mocked_ee()
    ee.data.computePixels.side_effect = EEException("Grid not supported")
    target = PixelGrid(
        crs_code=None,
        crs_wkt=PixelGrid.covering("EPSG:31983", (0.0, 4.0, 0.0, 3.0), (4, 3)).crs_wkt,
        x_min=0.0,
        y_max=3.0,
        pixel_width=1.0,
        pixel_height=1.0,
        width=4,
        height=3,
    )
    with pytest.raises(EEException, match="Grid not supported"):
        backend_on(ee).pixels(ASSET, "b", {"type": "Polygon"}, target)
    assert ee.data.computePixels.call_count == 1  # no EPSG code: the WKT only


def test_on_builds_a_client_on_the_session(tmp_path: Path) -> None:
    ee = mocked_ee()
    ee.Dictionary.return_value.getInfo.return_value = {"b": [{"class": 15, "sum": 9.0}]}
    session = EarthEngineSession("demo-project", module=ee)
    gateway = EarthEngineClient.on(session, DiskCache(tmp_path, ttl=None))
    assert gateway.class_areas(ASSET, ["b"], REGION) == {"b": {15: 9.0}}
