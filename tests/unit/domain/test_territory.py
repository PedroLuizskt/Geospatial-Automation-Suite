from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from geosuite.domain.territory import (
    UF,
    CustomArea,
    MacroRegion,
    Municipality,
    Region,
    RuralProperty,
    State,
    TerritorialUnit,
    TerritorialUnitBase,
)

UNIT = TypeAdapter(TerritorialUnit)
CAR = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"


# --- reference data -----------------------------------------------------------
def test_there_are_27_federative_units_with_unique_codes() -> None:
    assert len(UF) == 27
    assert len({uf.ibge_code for uf in UF}) == 27


@pytest.mark.parametrize(
    ("uf", "code", "name", "region"),
    [
        (UF.MG, "31", "Minas Gerais", MacroRegion.SUDESTE),
        (UF.SP, "35", "São Paulo", MacroRegion.SUDESTE),
        (UF.PA, "15", "Pará", MacroRegion.NORTE),
        (UF.MA, "21", "Maranhão", MacroRegion.NORDESTE),
        (UF.RS, "43", "Rio Grande do Sul", MacroRegion.SUL),
        (UF.DF, "53", "Distrito Federal", MacroRegion.CENTRO_OESTE),
    ],
)
def test_uf_metadata(uf: UF, code: str, name: str, region: MacroRegion) -> None:
    assert (uf.ibge_code, uf.state_name, uf.region) == (code, name, region)
    assert UF.from_ibge_code(code) is uf
    assert UF.from_ibge_code(int(code)) is uf


def test_uf_from_unknown_code() -> None:
    with pytest.raises(ValueError, match="No UF"):
        UF.from_ibge_code("99")


def test_macro_region_names() -> None:
    assert [r.display_name for r in MacroRegion] == [
        "Norte",
        "Nordeste",
        "Sudeste",
        "Sul",
        "Centro-Oeste",
    ]


# --- units --------------------------------------------------------------------
def test_region() -> None:
    region = Region(region=MacroRegion.CENTRO_OESTE)
    assert (region.code, region.name, region.label, region.slug) == (
        "5",
        "Centro-Oeste",
        "Região Centro-Oeste",
        "regiao-centro-oeste",
    )
    assert region.uf is None


def test_state() -> None:
    state = State(uf=UF.MG)
    assert (state.code, state.name, state.label, state.slug, state.uf) == (
        "31",
        "Minas Gerais",
        "Minas Gerais (MG)",
        "uf-mg",
        UF.MG,
    )
    assert str(state) == "Minas Gerais (MG)"


def test_municipality() -> None:
    city = Municipality.model_validate({"geocode": 3136702, "name": "Juiz de Fora", "uf": "MG"})
    assert (city.code, city.name, city.label, city.slug, city.uf) == (
        "3136702",
        "Juiz de Fora",
        "Juiz de Fora/MG",
        "mg-3136702-juiz-de-fora",
        UF.MG,
    )


@pytest.mark.parametrize(
    ("geocode", "uf", "message"),
    [
        ("313670", "MG", "7 digits"),
        ("31367O2", "MG", "7 digits"),
        ("4302105", "MG", "not to MG"),  # Bom Jesus/RS presented as MG
    ],
)
def test_municipality_rejects_bad_geocodes(geocode: str, uf: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Municipality.model_validate({"geocode": geocode, "name": "Bom Jesus", "uf": uf})


def test_homonyms_are_different_units() -> None:
    rs = Municipality(geocode="4302105", name="Bom Jesus", uf=UF.RS)
    pi = Municipality(geocode="2201903", name="Bom Jesus", uf=UF.PI)
    assert rs != pi
    assert {rs.label, pi.label} == {"Bom Jesus/RS", "Bom Jesus/PI"}


def test_rural_property_normalizes_and_derives_location() -> None:
    prop = RuralProperty(car_code=f"  {CAR.lower()}  ")
    assert prop.code == CAR
    assert prop.uf is UF.MG
    assert prop.municipality_geocode == "3121605"
    assert prop.name == CAR
    assert prop.label == "MG-3121605-0C5F...38E2"
    assert prop.slug == CAR.lower()


def test_rural_property_with_name_uses_it_as_label() -> None:
    prop = RuralProperty(car_code=CAR, name="Fazenda Boa Vista")
    assert prop.label == prop.name == "Fazenda Boa Vista"


@pytest.mark.parametrize(
    ("car_code", "message"),
    [
        ("MG-3121605-0C5F", "CAR code must look like"),
        ("XX-3121605-0C5FDE61120E4BB7B3CD1728A97638E2", "Unknown UF"),
        ("SP-3121605-0C5FDE61120E4BB7B3CD1728A97638E2", "is not in SP"),
        ("MG-3121605-0C5FDE61120E4BB7B3CD1728A97638EZ", "CAR code must look like"),
    ],
)
def test_rural_property_rejects_inconsistent_codes(car_code: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        RuralProperty(car_code=car_code)


def test_custom_area() -> None:
    area = CustomArea(name="  Pátio Lenhoso + Acessos ", uf=UF.MG)
    assert (area.name, area.label, area.slug, area.code, area.uf) == (
        "Pátio Lenhoso + Acessos",
        "Pátio Lenhoso + Acessos",
        "patio-lenhoso-acessos",
        "patio-lenhoso-acessos",
        UF.MG,
    )
    assert CustomArea(name="Botafora").uf is None


def test_custom_area_name_needs_letters_or_digits() -> None:
    with pytest.raises(ValidationError, match="no letters or digits"):
        CustomArea(name="---")


def test_units_are_immutable() -> None:
    city = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
    with pytest.raises(ValidationError, match="frozen"):
        city.geocode = "3106200"


def test_units_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs"):
        State.model_validate({"uf": "MG", "population": 21_000_000})


# --- polymorphic parsing --------------------------------------------------------
@pytest.mark.parametrize(
    ("payload", "expected_type"),
    [
        ({"kind": "region", "region": 3}, Region),
        ({"kind": "state", "uf": "SP"}, State),
        (
            {"kind": "municipality", "geocode": "3136702", "name": "Juiz de Fora", "uf": "MG"},
            Municipality,
        ),
        ({"kind": "rural_property", "car_code": CAR}, RuralProperty),
        ({"kind": "custom", "name": "Botafora"}, CustomArea),
    ],
)
def test_discriminated_union_round_trip(payload: dict[str, Any], expected_type: type) -> None:
    unit = UNIT.validate_python(payload)
    assert type(unit) is expected_type
    assert isinstance(unit, TerritorialUnitBase)
    dumped = UNIT.dump_python(unit, mode="json")
    assert UNIT.validate_python(dumped) == unit
    assert UNIT.validate_json(UNIT.dump_json(unit)) == unit


def test_serialization_uses_public_field_names() -> None:
    city = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
    assert city.model_dump(mode="json") == {
        "kind": "municipality",
        "geocode": "3136702",
        "name": "Juiz de Fora",
        "uf": "MG",
    }


def test_unknown_kind_is_rejected() -> None:
    with pytest.raises(ValidationError, match="kind"):
        UNIT.validate_python({"kind": "planet", "name": "Earth"})
