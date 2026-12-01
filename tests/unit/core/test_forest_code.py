from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from geosuite.core.forest_code import (
    DEFAULT_FRACTION,
    LEGAL_AMAZON_FRACTIONS,
    LEGAL_AMAZON_FULL_STATES,
    LEGAL_AMAZON_MA_MERIDIAN_DEG,
    LEGAL_AMAZON_PARTIAL_STATE,
    Biome,
    ReserveStatus,
    ReserveZone,
    Typology,
    legal_reserve_requirement,
    required_fraction,
    typology_from_biome,
)
from geosuite.exceptions import LegalRuleError


def test_article_12_fractions() -> None:
    assert LEGAL_AMAZON_FRACTIONS == {
        Typology.FOREST: 0.80,
        Typology.CERRADO: 0.35,
        Typology.GENERAL_FIELDS: 0.20,
    }
    assert DEFAULT_FRACTION == 0.20


def test_legal_amazon_definition_from_lc_124_2007() -> None:
    assert frozenset({"AC", "AP", "AM", "MT", "PA", "RO", "RR", "TO"}) == LEGAL_AMAZON_FULL_STATES
    assert LEGAL_AMAZON_PARTIAL_STATE == "MA"
    assert LEGAL_AMAZON_MA_MERIDIAN_DEG == -44.0


@pytest.mark.parametrize(
    ("typology", "in_amazon", "expected"),
    [
        (Typology.FOREST, True, 0.80),
        (Typology.CERRADO, True, 0.35),
        (Typology.GENERAL_FIELDS, True, 0.20),
        (Typology.FOREST, False, 0.20),
        (None, False, 0.20),
    ],
)
def test_required_fraction(typology: Typology | None, in_amazon: bool, expected: float) -> None:
    assert required_fraction(typology, in_legal_amazon=in_amazon) == expected


def test_required_fraction_needs_typology_inside_legal_amazon() -> None:
    with pytest.raises(LegalRuleError, match="typology"):
        required_fraction(None, in_legal_amazon=True)


@pytest.mark.parametrize(
    ("biome", "typology"),
    [
        (Biome.AMAZONIA, Typology.FOREST),
        (Biome.CERRADO, Typology.CERRADO),
        (Biome.PANTANAL, Typology.GENERAL_FIELDS),
        (Biome.CAATINGA, Typology.GENERAL_FIELDS),
        (Biome.MATA_ATLANTICA, Typology.GENERAL_FIELDS),
        (Biome.PAMPA, Typology.GENERAL_FIELDS),
    ],
)
def test_biome_proxy_reproduces_v1_rule(biome: Biome, typology: Typology) -> None:
    assert typology_from_biome(biome) is typology


@pytest.mark.parametrize("name", ["Amazônia", "amazonia", "  AMAZÔNIA ", "Mata Atlantica"])
def test_biome_from_name_is_tolerant(name: str) -> None:
    assert Biome.from_name(name) in {Biome.AMAZONIA, Biome.MATA_ATLANTICA}


def test_biome_from_name_rejects_unknown() -> None:
    with pytest.raises(LegalRuleError, match="Unknown biome"):
        Biome.from_name("Tundra")


def test_property_crossing_forest_and_cerrado_is_area_weighted() -> None:
    """The v1 scripts used one biome for the whole property; art. 12, paragraph 2 says otherwise."""
    requirement = legal_reserve_requirement(
        [
            ReserveZone(600.0, in_legal_amazon=True, typology=Typology.FOREST),
            ReserveZone(400.0, in_legal_amazon=True, typology=Typology.CERRADO),
        ]
    )
    assert requirement.total_ha == pytest.approx(1000.0)
    assert requirement.required_ha == pytest.approx(620.0)
    assert requirement.effective_fraction == pytest.approx(0.62)


def test_property_crossing_the_legal_amazon_border() -> None:
    requirement = legal_reserve_requirement(
        [
            ReserveZone(300.0, in_legal_amazon=True, typology=Typology.CERRADO),
            ReserveZone(700.0, in_legal_amazon=False),
        ]
    )
    assert requirement.required_ha == pytest.approx(0.35 * 300 + 0.20 * 700)


@pytest.mark.parametrize(
    ("existing", "status"),
    [
        (700.0, ReserveStatus.SURPLUS),
        (620.005, ReserveStatus.COMPLIANT),
        (619.995, ReserveStatus.COMPLIANT),
        (500.0, ReserveStatus.DEFICIT),
    ],
)
def test_balance_status(existing: float, status: ReserveStatus) -> None:
    requirement = legal_reserve_requirement(
        [
            ReserveZone(600.0, in_legal_amazon=True, typology=Typology.FOREST),
            ReserveZone(400.0, in_legal_amazon=True, typology=Typology.CERRADO),
        ]
    )
    balance = requirement.balance(existing)
    assert balance.status is status
    assert balance.balance_ha == pytest.approx(existing - 620.0)
    assert balance.required_ha == pytest.approx(620.0)
    assert balance.existing_ha == existing


@pytest.mark.parametrize(
    ("existing", "tolerance"), [(-1.0, 0.01), (math.inf, 0.01), (10.0, -0.5), (10.0, math.nan)]
)
def test_balance_rejects_invalid_numbers(existing: float, tolerance: float) -> None:
    requirement = legal_reserve_requirement([ReserveZone(10.0, in_legal_amazon=False)])
    with pytest.raises(LegalRuleError):
        requirement.balance(existing, tolerance_ha=tolerance)


@pytest.mark.parametrize("area", [-1.0, math.inf, math.nan])
def test_zone_rejects_invalid_area(area: float) -> None:
    with pytest.raises(LegalRuleError, match="finite"):
        ReserveZone(area, in_legal_amazon=False)


def test_zone_inside_legal_amazon_needs_typology() -> None:
    with pytest.raises(LegalRuleError, match="typology"):
        ReserveZone(10.0, in_legal_amazon=True)


def test_requirement_needs_zones_with_area() -> None:
    with pytest.raises(LegalRuleError, match="At least one zone"):
        legal_reserve_requirement([])
    with pytest.raises(LegalRuleError, match="no area"):
        legal_reserve_requirement([ReserveZone(0.0, in_legal_amazon=False)])


ZONES = st.lists(
    st.builds(
        ReserveZone,
        area_ha=st.floats(min_value=0.0, max_value=1e6),
        in_legal_amazon=st.just(True),
        typology=st.sampled_from(list(Typology)),
    )
    | st.builds(
        ReserveZone, area_ha=st.floats(min_value=0.0, max_value=1e6), in_legal_amazon=st.just(False)
    ),
    min_size=1,
    max_size=8,
).filter(lambda zones: sum(z.area_ha for z in zones) > 1e-6)


@given(ZONES)
def test_effective_fraction_stays_within_the_legal_bounds(zones: list[ReserveZone]) -> None:
    requirement = legal_reserve_requirement(zones)
    assert 0.20 - 1e-12 <= requirement.effective_fraction <= 0.80 + 1e-12
    assert requirement.required_ha <= requirement.total_ha + 1e-9


@given(ZONES)
def test_requirement_is_the_sum_of_its_zones(zones: list[ReserveZone]) -> None:
    requirement = legal_reserve_requirement(zones)
    assert requirement.required_ha == pytest.approx(
        math.fsum(z.area_ha * z.fraction for z in zones), rel=1e-12, abs=1e-9
    )
