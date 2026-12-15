from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from shapely.geometry import box

from geosuite.core.raster import PixelGrid
from geosuite.domain.layers import (
    AssetLayer,
    BinnedLayer,
    ClassifiedLayer,
    CompositeLayer,
    IndexLayer,
    SlopeLayer,
)
from geosuite.domain.statistics import Binning, SceneCount
from geosuite.exceptions import EarthEngineError
from geosuite.ports import EarthEngineGateway
from geosuite.testing import FakeEarthEngineGateway, GatewayCall, surface_name

REGION = box(-44.0, -21.0, -43.0, -20.0)
DEM = AssetLayer(asset_id="dem", select=("elevation",), native_scale_m=30.0)


def test_the_fake_implements_the_port() -> None:
    fake: EarthEngineGateway = FakeEarthEngineGateway()
    assert isinstance(fake, FakeEarthEngineGateway)


def test_areas_and_transitions_are_returned_and_recorded() -> None:
    pair = ("classification_1985", "classification_2025")
    fake = FakeEarthEngineGateway({"classification_2025": {3: 2.0}}, {pair: {(3, 15): 1.0}})
    assert fake.class_areas("asset", ["classification_2025", "other"], REGION, label="X") == {
        "classification_2025": {3: 2.0},
        "other": {},
    }
    assert fake.transition_areas("asset", [pair, ("a", "b")], REGION) == {
        pair: {(3, 15): 1.0},
        ("a", "b"): {},
    }
    assert fake.calls == [
        GatewayCall(
            "class_areas", ("classification_2025", "other"), (-44.0, -21.0, -43.0, -20.0), "X"
        ),
        GatewayCall(
            "transition_areas",
            ("classification_1985>classification_2025", "a>b"),
            (-44.0, -21.0, -43.0, -20.0),
            "",
        ),
    ]


def test_errors_are_raised_after_recording() -> None:
    fake = FakeEarthEngineGateway(error=EarthEngineError("down"))
    grid = PixelGrid.covering("EPSG:4674", (-44.0, -43.0, -21.0, -20.0), (4, 4))
    for call in (
        lambda: fake.class_areas("asset", ["b"], REGION),
        lambda: fake.transition_areas("asset", [("a", "b")], REGION),
        lambda: fake.class_pixels("asset", "b", REGION, grid),
        lambda: fake.value_areas(DEM, REGION),
        lambda: fake.band_integrals(DEM, REGION),
        lambda: fake.layer_pixels(DEM, REGION, grid),
        lambda: fake.monthly_scenes("S2", REGION, 2025, cloud_property="C", max_cloud=20),
    ):
        with pytest.raises(EarthEngineError, match="down"):
            call()
    assert [call.method for call in fake.calls] == [
        "class_areas",
        "transition_areas",
        "class_pixels",
        "value_areas",
        "band_integrals",
        "layer_pixels",
        "monthly_scenes",
    ]


def test_pixels_are_stripes_proportional_to_area_inside_the_region() -> None:
    fake = FakeEarthEngineGateway({"b": {3: 3.0, 15: 1.0}})
    grid = PixelGrid.covering("EPSG:4674", (-44.0, -43.0, -21.0, -20.0), (40, 10))
    values = fake.class_pixels("asset", "b", REGION, grid)
    assert values.shape == (10, 40)
    assert values.dtype == np.uint8
    assert (values[:, :30] == 3).all()
    assert (values[:, 30:] == 15).all()
    west = fake.class_pixels("asset", "b", box(-44.0, -21.0, -43.5, -20.0), grid)
    assert (west[:, :20] == 3).all()
    assert (west[:, 20:] == 0).all()  # outside the region


def test_pixels_in_a_projected_grid_and_without_areas() -> None:
    fake = FakeEarthEngineGateway({"b": {24: 1.0}})
    grid = PixelGrid.covering(
        "EPSG:31983", (550_000.0, 650_000.0, 7_700_000.0, 7_780_000.0), (20, 16)
    )
    values = fake.class_pixels("asset", "b", REGION, grid)
    assert set(np.unique(values)) <= {0, 24}
    assert (values == 24).any()
    assert not fake.class_pixels("asset", "missing", REGION, grid).any()


def test_surface_names() -> None:
    assert surface_name(DEM) == "dem"
    assert surface_name(AssetLayer(asset_id="s", pick="000", native_scale_m=30)) == "s#000"
    assert surface_name(SlopeLayer(dem=DEM)) == "slope:dem"
    rain = CompositeLayer(
        collection_id="chirps",
        band="precipitation",
        first_year=2001,
        last_year=2002,
        statistic="total",
        grouping="year",
        native_scale_m=5566,
        images_per_year=72,
    )
    assert surface_name(rain) == "chirps:precipitation:total"
    assert (
        surface_name(IndexLayer(index="evi", start=date(2025, 1, 1), end=date(2025, 2, 1))) == "evi"
    )


def test_layers_are_computed_from_the_surfaces() -> None:
    slope = SlopeLayer(dem=DEM)
    fake = FakeEarthEngineGateway(
        surfaces={
            "slope:dem": [(1.0, 2.0e6), (10.0, 1.0e6), (80.0, 1.0e6)],
            "dem": [(700.0, 3.0e6), (900.0, 1.0e6)],
            "soil/carbon_2024": [(40.0, 2.0e4)],
            "soil": [(20.0, 1.0e4), (0.0, 1.0e4)],
        }
    )
    classes = ClassifiedLayer(source=slope, breaks=(3.0, 8.0, 20.0, 45.0, 75.0))
    assert fake.value_areas(classes, REGION) == {1: 2.0e6, 3: 1.0e6, 6: 1.0e6}
    bins = BinnedLayer(source=DEM, binning=Binning(origin=0.0, width=100.0, count=50))
    assert fake.value_areas(bins, REGION, label="JF") == {8: 3.0e6, 10: 1.0e6}
    assert fake.calls[-1].layer == bins.key()
    soil = AssetLayer(asset_id="soil", select=("carbon_2000", "carbon_2024"), native_scale_m=30)
    sums = fake.band_integrals(soil, REGION)
    assert sums["carbon_2024"].mean == 40.0
    assert sums["carbon_2000"].mean == 10.0
    assert fake.value_areas(soil.model_copy(update={"select": ("carbon_2000",)}), REGION) == {
        20: 1.0e4
    }  # value 0 is no class
    grid = PixelGrid.covering("EPSG:4674", (-44.0, -43.0, -21.0, -20.0), (40, 10))
    values = fake.layer_pixels(classes, REGION, grid)
    assert set(np.unique(values)) == {1, 3, 6}
    assert not fake.layer_pixels(
        AssetLayer(asset_id="nothing", native_scale_m=30), REGION, grid
    ).any()


def test_scenes_are_returned_for_every_month() -> None:
    fake = FakeEarthEngineGateway(scenes={8: (10, 9)})
    counts = fake.monthly_scenes("S2", REGION, 2025, cloud_property="C", max_cloud=20.0)
    assert counts[7] == SceneCount(month=8, scenes=10, clear=9)
    assert fake.calls[-1] == GatewayCall("monthly_scenes", ("2025",), REGION.bounds, "", "S2")
