from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st
from shapely.geometry import box

from geosuite.core.forest_code import LEGAL_AMAZON_FULL_STATES
from geosuite.core.geometry import Polygonal, transform_geometry
from geosuite.core.legal_amazon import (
    LEGAL_AMAZON_STATES,
    legal_amazon_geometry,
    legal_amazon_share,
    west_of_meridian,
)
from geosuite.exceptions import GeometryError, LegalRuleError


def _states(maranhao: Polygonal | None = None) -> dict[str, Polygonal]:
    """Eight disjoint 1x1 degree squares plus Maranhão straddling 44°W."""
    states: dict[str, Polygonal] = {
        uf: box(-70 + 2 * index, -10, -69 + 2 * index, -9)
        for index, uf in enumerate(sorted(LEGAL_AMAZON_FULL_STATES))
    }
    states["MA"] = maranhao if maranhao is not None else box(-46.0, -6.0, -42.0, -2.0)
    return states


def test_legal_amazon_has_nine_states() -> None:
    assert sorted(LEGAL_AMAZON_STATES) == [
        "AC",
        "AM",
        "AP",
        "MA",
        "MT",
        "PA",
        "RO",
        "RR",
        "TO",
    ]


def test_west_of_meridian_cuts_at_the_given_longitude() -> None:
    west = west_of_meridian(box(-46.0, -6.0, -42.0, -2.0), -44.0)
    assert west.bounds == (-46.0, -6.0, -44.0, -2.0)


def test_nothing_west_of_the_meridian_is_an_error() -> None:
    with pytest.raises(GeometryError):
        west_of_meridian(box(-43.0, -6.0, -42.0, -2.0), -44.0)


def test_legal_amazon_keeps_full_states_and_only_western_maranhao() -> None:
    geometry = legal_amazon_geometry(_states())
    assert geometry.area == pytest.approx(8 * 1.0 + 2.0 * 4.0)
    assert geometry.bounds[2] == -44.0
    assert not geometry.intersects(box(-43.9, -5.9, -42.1, -2.1))


def test_extra_states_are_ignored() -> None:
    states = _states()
    states["MG"] = box(-50, -22, -40, -14)
    assert legal_amazon_geometry(states).area == pytest.approx(16.0)


def test_missing_states_are_named() -> None:
    states = _states()
    del states["MA"]
    del states["AC"]
    with pytest.raises(LegalRuleError, match=r"needs the boundaries of AC, MA \(LC 124/2007"):
        legal_amazon_geometry(states)


@given(st.floats(min_value=-47.5, max_value=-44.5), st.floats(min_value=0.1, max_value=3.0))
def test_maranhao_contribution_is_exactly_its_western_part(west_edge: float, width: float) -> None:
    maranhao = box(west_edge, -6.0, west_edge + width + 1.0, -2.0)
    geometry = legal_amazon_geometry(_states(maranhao))
    expected_western_width = min(maranhao.bounds[2], -44.0) - west_edge
    assert geometry.area == pytest.approx(8.0 + 4.0 * expected_western_width)


@pytest.mark.parametrize(("uf", "share"), [("PA", 1.0), ("MT", 1.0), ("MG", 0.0), ("SP", 0.0)])
def test_share_of_full_and_outside_states(uf: str, share: float) -> None:
    assert legal_amazon_share(uf, box(-50, -10, -49, -9)) == share


def test_share_in_maranhao_is_the_area_west_of_44w() -> None:
    assert legal_amazon_share("MA", box(-45.0, -5.0, -43.0, -4.0)) == pytest.approx(0.5, abs=1e-3)
    assert legal_amazon_share("MA", box(-46.0, -5.0, -45.0, -4.0)) == 1.0
    assert legal_amazon_share("MA", box(-43.0, -5.0, -42.0, -4.0)) == 0.0


def test_share_accepts_projected_geometries() -> None:
    projected = transform_geometry(box(-45.0, -5.0, -43.0, -4.0), "EPSG:4674", "EPSG:10857")
    assert legal_amazon_share("MA", projected, "EPSG:10857") == pytest.approx(0.5, abs=1e-3)
