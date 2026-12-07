from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import box

from geosuite.core.raster import PixelGrid
from geosuite.exceptions import EarthEngineError
from geosuite.ports import EarthEngineGateway
from geosuite.testing import FakeEarthEngineGateway, GatewayCall

REGION = box(-44.0, -21.0, -43.0, -20.0)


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
    ):
        with pytest.raises(EarthEngineError, match="down"):
            call()
    assert [call.method for call in fake.calls] == [
        "class_areas",
        "transition_areas",
        "class_pixels",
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
