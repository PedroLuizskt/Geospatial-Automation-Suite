"""The demo world of the vector themes and the fake feature service."""

from __future__ import annotations

from shapely.geometry import box

from geosuite.analyses.drainage import DrainageAnalysis
from geosuite.analyses.vectors import VectorThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import VECTOR_THEMES
from geosuite.domain.territory import CustomArea
from geosuite.domain.vector_themes.base import VectorTheme
from geosuite.domain.vector_themes.drainage import BHO_5K, HYDROGRAPHY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.testing import FakeFeatureService
from geosuite.testing.vector_demo import demo_features, demo_network

BOUNDS = (-43.7, -22.0, -43.1, -21.5)
AREA = AOI(unit=CustomArea(name="Demo"), geometry=box(*BOUNDS))


def test_every_polygon_theme_covers_the_box() -> None:
    service = demo_features(BOUNDS)
    for theme in VECTOR_THEMES.values():
        if isinstance(theme, VectorTheme):
            result = VectorThemeAnalysis(service, theme).run(AREA).result
            assert result.warnings == (), theme.key
            assert result.classes.rows


def test_demo_network_flows_to_one_outlet() -> None:
    network = demo_network(BOUNDS)
    codes = {feature.integer("COTRECHO") for feature in network}
    outlets = [feature for feature in network if feature.integer("NUTRJUS") is None]
    assert len(network) == 13
    assert [feature.integer("COTRECHO") for feature in outlets] == [12]
    assert {feature.integer("NUTRJUS") for feature in network} - {None} <= codes
    result = DrainageAnalysis(demo_features(BOUNDS), HYDROGRAPHY).run(AREA).result
    assert result.springs == 6  # two per tributary; stream 40 is born outside the box
    assert result.max_order == 4
    assert result.rivers[0].name == "Rio Paraibuna"


def test_fake_service_records_calls_and_filters_by_box() -> None:
    service = FakeFeatureService(
        {SOILS.layer.name: [*demo_features(BOUNDS).layers[SOILS.layer.name]]}
    )
    far = service.features(SOILS.layer, box(0, 0, 1, 1), label="far")
    near = service.features(SOILS.layer, box(-43.6, -21.9, -43.5, -21.8))
    missing = service.features(BHO_5K, box(-43.6, -21.9, -43.5, -21.8))
    assert far == ()
    assert near
    assert missing == ()
    assert [call.label for call in service.calls] == ["far", "", ""]
    assert service.calls[0].bounds == (0.0, 0.0, 1.0, 1.0)
