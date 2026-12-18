"""The drainage network measured over a unit: recorded BHO stretches and small fake networks."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from shapely.geometry import LineString, MultiLineString, Point, box

from geosuite.adapters.geojson import to_features
from geosuite.analyses.drainage import DrainageAnalysis, upstream_end
from geosuite.domain.aoi import AOI
from geosuite.domain.features import Feature
from geosuite.domain.territory import CustomArea
from geosuite.domain.vector_themes.drainage import (
    BHO_5K,
    BHO_50K,
    BHO_FIELDS,
    HYDROGRAPHY,
    DrainageNetwork,
)
from geosuite.testing import FakeFeatureService

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "features"
UNIT = box(-43.6, -21.9, -43.4, -21.7)
GLEBA = AOI(unit=CustomArea(name="Gleba"), geometry=UNIT)


def stretch(code: int, line: list[tuple[float, float]], **properties: object) -> Feature:
    values: dict[str, object] = {"COTRECHO": code, "NUSTRAHLER": 1, **properties}
    return Feature(LineString(line), values)


def bho_sample() -> list[Feature]:
    features: list[Feature] = []
    for name in ("arcgis_bho_page1.geojson", "arcgis_bho_page2.geojson"):
        raw = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["features"]
        features += to_features(raw, BHO_FIELDS)
    return features


def test_recorded_stretches_around_juiz_de_fora() -> None:
    jf_box = AOI(
        unit=CustomArea(name="Caixa de Juiz de Fora"),
        geometry=box(-43.68761, -21.94402, -43.15319, -21.55107),
    )
    service = FakeFeatureService({BHO_50K.name: bho_sample()})
    outcome = DrainageAnalysis(service, HYDROGRAPHY, DrainageNetwork.COARSE).run(jf_box)
    result = outcome.result
    assert result.network == "50k"
    assert result.edition == "BHO 2017 50k"
    assert result.stretches == 3  # the fourth stretch lies west of the box
    assert result.springs == 1  # 54801: nothing read flows into it, and it starts inside
    assert [river.name for river in result.rivers] == ["Rio do Peixe"]
    assert {item.domain for item in result.domains} == {"Federal"}
    assert result.max_order == 3
    assert sum(outcome.pieces.lengths_km) == pytest.approx(result.length_km)
    assert 54801 in outcome.pieces.codes


def test_lengths_springs_and_orders_of_a_small_network(caplog: pytest.LogCaptureFixture) -> None:
    network = [
        stretch(1, [(-43.55, -21.75), (-43.5, -21.8)], NUTRJUS=3, NUCOMPTREC=6.0),
        stretch(2, [(-43.45, -21.75), (-43.5, -21.8)], NUTRJUS=3),
        stretch(
            3,
            [(-43.5, -21.8), (-43.5, -22.0)],
            NUTRJUS=None,
            NUSTRAHLER=2,
            NORIOCOMP="Rio Novo",
            DEDOMINIAL="Federal",
            NUCOMPTREC=22.0,
        ),
        stretch(4, [(-43.5, -21.6), (-43.55, -21.75)], NUTRJUS=1, NUSTRAHLER=None),
        Feature(Point(-43.5, -21.8), {"COTRECHO": 5}),
        Feature(LineString([(-43.45, -21.85), (-43.42, -21.85)]), {"NUSTRAHLER": 1}),
    ]
    service = FakeFeatureService({BHO_5K.name: network})
    analysis = DrainageAnalysis(service, HYDROGRAPHY)
    assert analysis.network_for(GLEBA) is DrainageNetwork.FINE
    with caplog.at_level(logging.INFO):
        outcome = analysis.run(GLEBA)
    result = outcome.result
    assert result.springs == 1  # 2 (4 starts outside the unit; 1 is fed by 4)
    assert result.stretches == 5
    by_order = {item.order: item for item in result.orders}
    assert by_order[0].stretches == 1
    assert by_order[2].length_km == pytest.approx(11.0, rel=0.01)  # half of 22 km inside
    assert result.rivers[0].name == "Rio Novo"
    assert result.rivers[0].order == 2
    assert {item.domain for item in result.domains} == {"Federal", "Sem informação"}
    assert outcome.pieces.names.count("Rio Novo") == 1
    assert "hydrography of Gleba: 5 stretch(es)" in caplog.text


def test_no_stretch_inside_the_unit_is_reported() -> None:
    service = FakeFeatureService({BHO_5K.name: [stretch(1, [(-44.0, -21.0), (-43.9, -21.0)])]})
    result = DrainageAnalysis(service, HYDROGRAPHY).run(GLEBA).result
    assert result.warnings == ("No drainage stretch inside the unit",)
    assert result.springs == 0
    assert result.length_km == 0.0


def test_upstream_end_of_multilines_and_errors() -> None:
    parts = MultiLineString([[(0, 0), (1, 0)], [(1, 0), (2, 0)]])
    assert upstream_end(parts, Point(2, 0)).coords[0] == (0.0, 0.0)
    assert upstream_end(parts, Point(-1, 0)).coords[0] == (2.0, 0.0)
    with pytest.raises(ValueError, match="must be linear, got Point"):
        upstream_end(Point(0, 0), None)
