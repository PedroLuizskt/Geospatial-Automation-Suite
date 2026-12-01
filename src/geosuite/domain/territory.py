"""Territorial units: the identity of what is being characterized.

A territorial unit says *which* place is analysed (a macro-region, a state, a
municipality, a CAR rural property or a user-drawn area); it carries no
geometry. Boundaries are fetched by an adapter and combined with the unit in an
:class:`~geosuite.domain.aoi.AOI`.

Every unit exposes the same interface (``code``, ``name``, ``label``, ``slug``
and ``uf``), so analyses accept any of them interchangeably. Parsing a dict
or JSON with :data:`TerritorialUnit` picks the right class from ``kind``.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from enum import IntEnum, StrEnum
from typing import Annotated, Any, Final, Literal, NamedTuple, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from geosuite.core.text import slugify


class MacroRegion(IntEnum):
    """The five IBGE macro-regions, by IBGE code."""

    NORTE = 1
    NORDESTE = 2
    SUDESTE = 3
    SUL = 4
    CENTRO_OESTE = 5

    @property
    def display_name(self) -> str:
        """Official name, e.g. ``"Centro-Oeste"``."""
        return _REGION_NAMES[self]


_REGION_NAMES: Final[dict[MacroRegion, str]] = {
    MacroRegion.NORTE: "Norte",
    MacroRegion.NORDESTE: "Nordeste",
    MacroRegion.SUDESTE: "Sudeste",
    MacroRegion.SUL: "Sul",
    MacroRegion.CENTRO_OESTE: "Centro-Oeste",
}


class _UFInfo(NamedTuple):
    code: str
    name: str


_UF_INFO: Final[dict[str, _UFInfo]] = {
    "RO": _UFInfo("11", "Rondônia"),
    "AC": _UFInfo("12", "Acre"),
    "AM": _UFInfo("13", "Amazonas"),
    "RR": _UFInfo("14", "Roraima"),
    "PA": _UFInfo("15", "Pará"),
    "AP": _UFInfo("16", "Amapá"),
    "TO": _UFInfo("17", "Tocantins"),
    "MA": _UFInfo("21", "Maranhão"),
    "PI": _UFInfo("22", "Piauí"),
    "CE": _UFInfo("23", "Ceará"),
    "RN": _UFInfo("24", "Rio Grande do Norte"),
    "PB": _UFInfo("25", "Paraíba"),
    "PE": _UFInfo("26", "Pernambuco"),
    "AL": _UFInfo("27", "Alagoas"),
    "SE": _UFInfo("28", "Sergipe"),
    "BA": _UFInfo("29", "Bahia"),
    "MG": _UFInfo("31", "Minas Gerais"),
    "ES": _UFInfo("32", "Espírito Santo"),
    "RJ": _UFInfo("33", "Rio de Janeiro"),
    "SP": _UFInfo("35", "São Paulo"),
    "PR": _UFInfo("41", "Paraná"),
    "SC": _UFInfo("42", "Santa Catarina"),
    "RS": _UFInfo("43", "Rio Grande do Sul"),
    "MS": _UFInfo("50", "Mato Grosso do Sul"),
    "MT": _UFInfo("51", "Mato Grosso"),
    "GO": _UFInfo("52", "Goiás"),
    "DF": _UFInfo("53", "Distrito Federal"),
}


class UF(StrEnum):
    """The 27 federative units (26 states and the Federal District), by acronym."""

    RO = "RO"
    AC = "AC"
    AM = "AM"
    RR = "RR"
    PA = "PA"
    AP = "AP"
    TO = "TO"
    MA = "MA"
    PI = "PI"
    CE = "CE"
    RN = "RN"
    PB = "PB"
    PE = "PE"
    AL = "AL"
    SE = "SE"
    BA = "BA"
    MG = "MG"
    ES = "ES"
    RJ = "RJ"
    SP = "SP"
    PR = "PR"
    SC = "SC"
    RS = "RS"
    MS = "MS"
    MT = "MT"
    GO = "GO"
    DF = "DF"

    @property
    def ibge_code(self) -> str:
        """Two-digit IBGE code, e.g. ``"31"`` for MG."""
        return _UF_INFO[self.value].code

    @property
    def state_name(self) -> str:
        """Official name with accents, e.g. ``"São Paulo"``."""
        return _UF_INFO[self.value].name

    @property
    def region(self) -> MacroRegion:
        """Macro-region, given by the first digit of the IBGE code."""
        return MacroRegion(int(self.ibge_code[0]))

    @classmethod
    def from_ibge_code(cls, code: str | int) -> UF:
        """Return the UF with a given two-digit IBGE code.

        Raises:
            ValueError: If no UF has that code.
        """
        wanted = f"{int(code):02d}"
        for uf in cls:
            if uf.ibge_code == wanted:
                return uf
        raise ValueError(f"No UF has IBGE code {code!r}")


_MUNICIPALITY_GEOCODE: Final = re.compile(r"^\d{7}$")
_CAR_CODE: Final = re.compile(r"^(?P<uf>[A-Z]{2})-(?P<geocode>\d{7})-(?P<hash>[0-9A-F]{32})$")

_FROZEN = ConfigDict(
    frozen=True,
    extra="forbid",
    str_strip_whitespace=True,
    validate_by_name=True,
    validate_by_alias=True,
    serialize_by_alias=True,
)


class TerritorialUnitBase(BaseModel, ABC):
    """Interface shared by every territorial unit."""

    model_config = _FROZEN

    @property
    @abstractmethod
    def code(self) -> str:
        """Stable identifier: IBGE code, CAR code or slug."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Official or user-given name."""

    @property
    @abstractmethod
    def label(self) -> str:
        """Short display label for titles and logs, e.g. ``"Juiz de Fora/MG"``."""

    @property
    @abstractmethod
    def slug(self) -> str:
        """Lowercase ASCII token for file and folder names."""

    @property
    def uf(self) -> UF | None:
        """State of the unit, when it belongs to exactly one."""
        return None

    def __str__(self) -> str:
        """Return the display label."""
        return self.label


class Region(TerritorialUnitBase):
    """One of the five IBGE macro-regions."""

    kind: Literal["region"] = "region"
    region: MacroRegion

    @property
    def code(self) -> str:
        """IBGE region code, ``"1"`` to ``"5"``."""
        return str(self.region.value)

    @property
    def name(self) -> str:
        """Region name, e.g. ``"Sudeste"``."""
        return self.region.display_name

    @property
    def label(self) -> str:
        """Display label, e.g. ``"Região Sudeste"``."""
        return f"Região {self.name}"

    @property
    def slug(self) -> str:
        """File-name token, e.g. ``"regiao-sudeste"``."""
        return slugify(self.label)


class State(TerritorialUnitBase):
    """A state or the Federal District."""

    kind: Literal["state"] = "state"
    uf_code: UF = Field(alias="uf")

    @property
    def uf(self) -> UF:
        """The federative unit itself."""
        return self.uf_code

    @property
    def code(self) -> str:
        """Two-digit IBGE code."""
        return self.uf_code.ibge_code

    @property
    def name(self) -> str:
        """State name, e.g. ``"Minas Gerais"``."""
        return self.uf_code.state_name

    @property
    def label(self) -> str:
        """Display label, e.g. ``"Minas Gerais (MG)"``."""
        return f"{self.name} ({self.uf_code})"

    @property
    def slug(self) -> str:
        """File-name token, e.g. ``"uf-mg"``."""
        return f"uf-{self.uf_code.lower()}"


class Municipality(TerritorialUnitBase):
    """A municipality identified by its 7-digit IBGE geocode.

    The first two digits of the geocode must match the state, which rules out
    the homonym mix-ups of v1 ("Bom Jesus" exists in several states).
    """

    kind: Literal["municipality"] = "municipality"
    geocode: str
    municipality_name: str = Field(alias="name", min_length=1)
    uf_code: UF = Field(alias="uf")

    @field_validator("geocode", mode="before")
    @classmethod
    def _geocode_as_text(cls, value: Any) -> Any:
        return str(value).strip() if isinstance(value, int | str) else value

    @model_validator(mode="after")
    def _geocode_matches_state(self) -> Self:
        if not _MUNICIPALITY_GEOCODE.match(self.geocode):
            raise ValueError(f"IBGE geocode must have 7 digits, got {self.geocode!r}")
        if self.geocode[:2] != self.uf_code.ibge_code:
            raise ValueError(
                f"Geocode {self.geocode} belongs to UF code {self.geocode[:2]}, "
                f"not to {self.uf_code} ({self.uf_code.ibge_code})"
            )
        return self

    @property
    def uf(self) -> UF:
        """State of the municipality."""
        return self.uf_code

    @property
    def code(self) -> str:
        """7-digit IBGE geocode."""
        return self.geocode

    @property
    def name(self) -> str:
        """Municipality name, e.g. ``"Juiz de Fora"``."""
        return self.municipality_name

    @property
    def label(self) -> str:
        """Display label, e.g. ``"Juiz de Fora/MG"``."""
        return f"{self.name}/{self.uf_code}"

    @property
    def slug(self) -> str:
        """File-name token, e.g. ``"mg-3136702-juiz-de-fora"``."""
        return f"{self.uf_code.lower()}-{self.geocode}-{slugify(self.name)}"


class RuralProperty(TerritorialUnitBase):
    """A rural property registered in the CAR (Cadastro Ambiental Rural).

    The CAR code has the form ``UF-GEOCODE-HASH``, for example
    ``MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2``: the state, the IBGE
    geocode of the municipality and a 32-character hexadecimal hash.
    """

    kind: Literal["rural_property"] = "rural_property"
    car_code: str
    property_name: str | None = Field(default=None, alias="name")

    @field_validator("car_code", mode="before")
    @classmethod
    def _normalize_car_code(cls, value: Any) -> Any:
        return value.strip().upper() if isinstance(value, str) else value

    @model_validator(mode="after")
    def _car_code_is_consistent(self) -> Self:
        match = _CAR_CODE.match(self.car_code)
        if match is None:
            raise ValueError(
                f"CAR code must look like 'UF-1234567-<32 hex chars>', got {self.car_code!r}"
            )
        try:
            uf = UF(match["uf"])
        except ValueError:
            raise ValueError(f"Unknown UF {match['uf']!r} in CAR code") from None
        if match["geocode"][:2] != uf.ibge_code:
            raise ValueError(
                f"CAR code {self.car_code}: geocode {match['geocode']} is not in {uf.value}"
            )
        return self

    @property
    def uf(self) -> UF:
        """State of the property, taken from the CAR code."""
        return UF(self.car_code[:2])

    @property
    def municipality_geocode(self) -> str:
        """IBGE geocode of the municipality, taken from the CAR code."""
        return self.car_code[3:10]

    @property
    def code(self) -> str:
        """The CAR code."""
        return self.car_code

    @property
    def name(self) -> str:
        """Property name when known, else the CAR code."""
        return self.property_name or self.car_code

    @property
    def label(self) -> str:
        """Display label: the name, or the CAR code shortened for titles."""
        if self.property_name:
            return self.property_name
        return f"{self.car_code[:15]}...{self.car_code[-4:]}"

    @property
    def slug(self) -> str:
        """File-name token: the CAR code in lowercase."""
        return self.car_code.lower()


class CustomArea(TerritorialUnitBase):
    """An area of interest drawn or supplied by the user (GeoJSON, GeoPackage, KML)."""

    kind: Literal["custom"] = "custom"
    area_name: str = Field(alias="name", min_length=1)
    uf_code: UF | None = Field(default=None, alias="uf")

    @model_validator(mode="after")
    def _name_has_letters_or_digits(self) -> Self:
        if not slugify(self.area_name):
            raise ValueError(f"Area name {self.area_name!r} has no letters or digits")
        return self

    @property
    def uf(self) -> UF | None:
        """State, when the user provided one."""
        return self.uf_code

    @property
    def code(self) -> str:
        """The slug of the name (custom areas have no official code)."""
        return self.slug

    @property
    def name(self) -> str:
        """User-given name."""
        return self.area_name

    @property
    def label(self) -> str:
        """Display label: the name as given."""
        return self.area_name

    @property
    def slug(self) -> str:
        """File-name token derived from the name."""
        return slugify(self.area_name)


TerritorialUnit = Annotated[
    Region | State | Municipality | RuralProperty | CustomArea,
    Field(discriminator="kind"),
]
"""Any territorial unit, parsed by its ``kind`` field."""
