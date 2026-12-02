from __future__ import annotations

import pytest

from geosuite.domain.gazetteer import Gazetteer, resolve_region, resolve_state
from geosuite.domain.territory import UF, MacroRegion, Municipality
from geosuite.exceptions import AmbiguousAOIError, AOINotFoundError


def _municipality(geocode: str, name: str) -> Municipality:
    return Municipality(geocode=geocode, name=name, uf=UF.from_ibge_code(geocode[:2]))


@pytest.fixture(scope="module")
def gazetteer() -> Gazetteer:
    return Gazetteer(
        [
            _municipality("3136702", "Juiz de Fora"),
            _municipality("4302303", "Bom Jesus"),
            _municipality("2201903", "Bom Jesus"),
            _municipality("4202537", "Bom Jesus"),
            _municipality("1505551", "Pau D'Arco"),
            _municipality("1716307", "Pau D'Arco"),
            _municipality("3145455", "Olhos-d'Água"),
            _municipality("3545803", "Santa Bárbara d'Oeste"),
            _municipality("3110707", "Cambuquira"),
        ]
    )


# --- states and regions -------------------------------------------------------
@pytest.mark.parametrize(
    "query", ["MG", "mg", " MG ", "31", "Minas Gerais", "minas gerais", "MINAS-GERAIS"]
)
def test_resolve_state(query: str) -> None:
    assert resolve_state(query) is UF.MG


def test_resolve_state_with_accents_or_without() -> None:
    assert resolve_state("São Paulo") is UF.SP
    assert resolve_state("sao paulo") is UF.SP
    assert resolve_state("Espirito Santo") is UF.ES


@pytest.mark.parametrize("query", ["XX", "99", "Minas", ""])
def test_unknown_state(query: str) -> None:
    with pytest.raises(AOINotFoundError, match="No state"):
        resolve_state(query)


@pytest.mark.parametrize(
    ("query", "region"),
    [
        ("Sudeste", MacroRegion.SUDESTE),
        ("sudeste", MacroRegion.SUDESTE),
        ("3", MacroRegion.SUDESTE),
        ("SE", MacroRegion.SUDESTE),
        ("Centro-Oeste", MacroRegion.CENTRO_OESTE),
        ("centro oeste", MacroRegion.CENTRO_OESTE),
        ("CO", MacroRegion.CENTRO_OESTE),
        ("n", MacroRegion.NORTE),
        ("Nordeste", MacroRegion.NORDESTE),
        ("4", MacroRegion.SUL),
    ],
)
def test_resolve_region(query: str, region: MacroRegion) -> None:
    assert resolve_region(query) is region


@pytest.mark.parametrize("query", ["Leste", "6", "0"])
def test_unknown_region_lists_the_valid_names(query: str) -> None:
    with pytest.raises(AOINotFoundError, match="Norte, Nordeste, Sudeste, Sul, Centro-Oeste"):
        resolve_region(query)


# --- municipalities ---------------------------------------------------------------
@pytest.mark.parametrize(
    "query",
    ["Juiz de Fora", "juiz de fora", "JUIZ DE FORA", "Juiz-de-Fora", "  juiz  de fora ", "3136702"],
)
def test_resolve_by_name_or_geocode(gazetteer: Gazetteer, query: str) -> None:
    assert gazetteer.resolve(query).geocode == "3136702"


@pytest.mark.parametrize(
    ("query", "geocode"),
    [
        ("Olhos-d'Água", "3145455"),
        ("olhos d'agua", "3145455"),
        ("Olhos d\u2019Agua", "3145455"),
        ("santa barbara d oeste", "3545803"),
        ("SANTA BÁRBARA D'OESTE", "3545803"),
    ],
)
def test_accents_case_and_apostrophes_do_not_matter(
    gazetteer: Gazetteer, query: str, geocode: str
) -> None:
    assert gazetteer.resolve(query).geocode == geocode


def test_homonyms_raise_with_every_candidate_sorted_by_state(gazetteer: Gazetteer) -> None:
    with pytest.raises(AmbiguousAOIError) as excinfo:
        gazetteer.resolve("Bom Jesus")
    assert excinfo.value.candidates == (
        "Bom Jesus/PI (2201903)",
        "Bom Jesus/RS (4302303)",
        "Bom Jesus/SC (4202537)",
    )
    assert "Pass the state (UF)" in str(excinfo.value)


def test_state_disambiguates_homonyms(gazetteer: Gazetteer) -> None:
    assert gazetteer.resolve("Bom Jesus", UF.RS).geocode == "4302303"
    assert gazetteer.resolve("pau d arco", UF.TO).geocode == "1716307"


def test_geocode_in_another_state_is_rejected(gazetteer: Gazetteer) -> None:
    with pytest.raises(AOINotFoundError, match="Juiz de Fora/MG, which is not in SP"):
        gazetteer.resolve("3136702", UF.SP)


def test_unknown_geocode(gazetteer: Gazetteer) -> None:
    with pytest.raises(AOINotFoundError, match="No municipality has IBGE code 9999999"):
        gazetteer.resolve("9999999")


def test_name_in_another_state_points_to_it(gazetteer: Gazetteer) -> None:
    with pytest.raises(AOINotFoundError) as excinfo:
        gazetteer.resolve("Juiz de Fora", UF.RJ)
    assert "No municipality named 'Juiz de Fora' in RJ" in str(excinfo.value)
    assert "exists in: Juiz de Fora/MG (3136702)" in str(excinfo.value)


def test_typos_get_suggestions(gazetteer: Gazetteer) -> None:
    with pytest.raises(AOINotFoundError, match=r"Did you mean: Juiz de Fora/MG \(3136702\)\?"):
        gazetteer.resolve("Juis de Fora")


def test_unknown_name_without_close_spelling(gazetteer: Gazetteer) -> None:
    with pytest.raises(AOINotFoundError) as excinfo:
        gazetteer.resolve("Atlantis")
    assert str(excinfo.value) == "No municipality named 'Atlantis'."


def test_suggestions_respect_the_state(gazetteer: Gazetteer) -> None:
    assert [m.geocode for m in gazetteer.suggest("Bom Jesu", UF.SC)] == ["4202537"]
    assert gazetteer.suggest("Bom Jesu", UF.MG) == ()


def test_find_returns_every_homonym(gazetteer: Gazetteer) -> None:
    assert len(gazetteer.find("bom jesus")) == 3
    assert gazetteer.find("Nowhere") == ()


def test_size_and_iteration_order(gazetteer: Gazetteer) -> None:
    assert len(gazetteer) == 9
    geocodes = [item.geocode for item in gazetteer]
    assert geocodes == sorted(geocodes)


def test_duplicate_geocodes_are_rejected() -> None:
    with pytest.raises(ValueError, match="Duplicate geocode 3136702"):
        Gazetteer([_municipality("3136702", "Juiz de Fora"), _municipality("3136702", "JF")])
