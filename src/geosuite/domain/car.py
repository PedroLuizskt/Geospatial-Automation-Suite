"""CAR (Cadastro Ambiental Rural) records: property perimeters and the themes declared in them.

A rural property registered in the CAR has a perimeter and a set of declared
themes: land cover (native vegetation, consolidated area, fallow), Permanent
Preservation Areas (APP), Legal Reserve (RL), administrative easements and the
features that generate APP (rivers, springs, hilltops...). The adapters of
:mod:`geosuite.adapters.sicar` read them from the SICAR web services, from the
zip of a property downloaded from the public consultation portal or from a
GeoParquet copy, and return the types of this module:

* :class:`CarProperty`: a perimeter with its registry attributes (status, type,
  condition, declared area, fiscal modules, municipality, dates);
* :class:`CarRead`: the properties of one read and where they came from;
* :class:`CarThemeFeature` and :class:`CarThemes`: the declared themes of a
  property, each in a :class:`ThemeGroup`.

Geometries are SIRGAS 2000 longitude/latitude. Theme names are the ones the
SICAR prints (``"Remanescente de Vegetação Nativa"``); :func:`theme_group`
sorts any of them into a group, so the zip (which only has names) and the web
service (which has a layer per theme) feed the same analysis.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Final

from pydantic import ValidationError

from geosuite.core.geometry import Polygonal
from geosuite.core.text import match_key
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import RuralProperty
from geosuite.exceptions import AOINotFoundError

type Words = tuple[str, str]
"""A name in Portuguese and English."""

_ISO_DATE: Final = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")
_BR_DATE: Final = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


class CarStatus(StrEnum):
    """Status of a registration in the SICAR, by its code."""

    ACTIVE = "AT"
    PENDING = "PE"
    SUSPENDED = "SU"
    CANCELLED = "CA"
    RECTIFIED = "RE"

    @property
    def words(self) -> Words:
        """Name of the status, e.g. ``("Ativo", "Active")``."""
        return _STATUS_WORDS[self]

    @property
    def color(self) -> str:
        """Map color of the status (the colors of the QGIS plugin "Consulta SICAR")."""
        return _STATUS_COLORS[self]

    @classmethod
    def parse(cls, value: object) -> CarStatus | None:
        """The status of a code (``"AT"``) or a name (``"Ativo"``), ``None`` if unknown.

        Example:
            >>> CarStatus.parse("at"), CarStatus.parse("Cancelado"), CarStatus.parse("?")
            (<CarStatus.ACTIVE: 'AT'>, <CarStatus.CANCELLED: 'CA'>, None)
        """
        if value is None:
            return None
        key = match_key(str(value))
        for status in cls:
            if key in {status.value.lower(), match_key(status.words[0])}:
                return status
        return None


_STATUS_WORDS: Final[dict[CarStatus, Words]] = {
    CarStatus.ACTIVE: ("Ativo", "Active"),
    CarStatus.PENDING: ("Pendente", "Pending"),
    CarStatus.SUSPENDED: ("Suspenso", "Suspended"),
    CarStatus.CANCELLED: ("Cancelado", "Cancelled"),
    CarStatus.RECTIFIED: ("Retificado", "Rectified"),
}
_STATUS_COLORS: Final[dict[CarStatus, str]] = {
    CarStatus.ACTIVE: "#2e7d32",
    CarStatus.PENDING: "#ef6c00",
    CarStatus.SUSPENDED: "#616161",
    CarStatus.CANCELLED: "#c62828",
    CarStatus.RECTIFIED: "#1565c0",
}


class CarKind(StrEnum):
    """Type of registration: rural property, settlement or traditional community."""

    RURAL = "IRU"
    SETTLEMENT = "AST"
    TRADITIONAL = "PCT"

    @property
    def words(self) -> Words:
        """Name of the type, e.g. ``("Imóvel rural", "Rural property")``."""
        return _KIND_WORDS[self]

    @classmethod
    def parse(cls, value: object) -> CarKind | None:
        """The type of a code (``"IRU"``, ``"RU"``) or a name (``"Imóvel rural"``).

        Example:
            >>> CarKind.parse("RU"), CarKind.parse("Assentamento da reforma agrária")
            (<CarKind.RURAL: 'IRU'>, <CarKind.SETTLEMENT: 'AST'>)
        """
        if value is None:
            return None
        key = match_key(str(value))
        if key == "ru":
            return cls.RURAL
        for kind in cls:
            if key == kind.value.lower() or key.startswith(match_key(kind.words[0])):
                return kind
        return None


_KIND_WORDS: Final[dict[CarKind, Words]] = {
    CarKind.RURAL: ("Imóvel rural", "Rural property"),
    CarKind.SETTLEMENT: ("Assentamento da reforma agrária", "Agrarian reform settlement"),
    CarKind.TRADITIONAL: (
        "Povos e comunidades tradicionais",
        "Traditional peoples and communities",
    ),
}


class SizeClass(StrEnum):
    """Size of a property in fiscal modules (Lei 8.629/1993, art. 4)."""

    MINIFUNDIUM = "minifundium"
    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"

    @property
    def words(self) -> Words:
        """Name of the class with its range, e.g. ``("Pequena (1 a 4 MF)", ...)``."""
        return _SIZE_WORDS[self]

    @classmethod
    def of(cls, fiscal_modules: float | None) -> SizeClass | None:
        """The class of a size in fiscal modules, ``None`` when it is unknown.

        Minifundium is under 1 module, small 1 to 4, medium over 4 up to 15,
        large over 15.

        Example:
            >>> [str(SizeClass.of(m)) for m in (0.5, 4, 4.01, 888.4, None)]
            ['minifundium', 'small', 'medium', 'large', 'None']
        """
        if fiscal_modules is None or not math.isfinite(fiscal_modules) or fiscal_modules < 0:
            return None
        if fiscal_modules < SMALL_MIN_MODULES:
            return cls.MINIFUNDIUM
        if fiscal_modules <= SMALL_MAX_MODULES:
            return cls.SMALL
        if fiscal_modules <= MEDIUM_MAX_MODULES:
            return cls.MEDIUM
        return cls.LARGE


SMALL_MIN_MODULES: Final = 1.0
SMALL_MAX_MODULES: Final = 4.0
"""Also the limit of art. 67 of Lei 12.651/2012 (Legal Reserve of small properties)."""
MEDIUM_MAX_MODULES: Final = 15.0
_SIZE_WORDS: Final[dict[SizeClass, Words]] = {
    SizeClass.MINIFUNDIUM: ("Minifúndio (< 1 MF)", "Minifundium (< 1 FM)"),
    SizeClass.SMALL: ("Pequena (1 a 4 MF)", "Small (1 to 4 FM)"),
    SizeClass.MEDIUM: ("Média (4 a 15 MF)", "Medium (4 to 15 FM)"),
    SizeClass.LARGE: ("Grande (> 15 MF)", "Large (> 15 FM)"),
}


def parse_date(value: object) -> date | None:
    """A date written by the SICAR services: ISO (``2020-01-09T17:26:37Z``) or ``09/01/2020``.

    Example:
        >>> parse_date("2025-03-07Z"), parse_date("09/01/2020"), parse_date("")
        (datetime.date(2025, 3, 7), datetime.date(2020, 1, 9), None)
    """
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if found := _ISO_DATE.match(text):
        year, month, day = (int(part) for part in found.groups())
    elif found := _BR_DATE.match(text):
        day, month, year = (int(part) for part in found.groups())
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_number(value: object) -> float | None:
    """A finite number from a number or a text (``"35535.1827"``, ``"35535,1827"``), else ``None``.

    Example:
        >>> parse_number("888,3844"), parse_number(None), parse_number("n/a")
        (888.3844, None, None)
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip().replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def clean_text(value: object) -> str | None:
    """Stripped text, ``None`` when missing or blank."""
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def car_unit(code: str) -> RuralProperty:
    """The territorial unit of a CAR code as typed (spaces and case are forgiven).

    Example:
        >>> car_unit(" mg-3121605-0c5fde61120e4bb7b3cd1728a97638e2 ").municipality_geocode
        '3121605'

    Raises:
        AOINotFoundError: If ``code`` is not a valid CAR code.
    """
    try:
        return RuralProperty(car_code=code)
    except ValidationError as exc:
        reason = str(exc.errors()[0]["msg"]).removeprefix("Value error, ")
        raise AOINotFoundError(f"Invalid CAR code {code!r}: {reason}") from None


@dataclass(frozen=True, slots=True)
class CarProperty:
    """One registration of the CAR: its perimeter and registry attributes.

    Attributes:
        code: CAR code, ``UF-GEOCODE-HASH``.
        geometry: Perimeter, SIRGAS 2000 longitude/latitude.
        status: Registration status, when known.
        kind: Type of registration, when known.
        condition: Stage of the analysis by the state agency (``"Aguardando análise"``).
        area_ha: Area declared in the registry.
        fiscal_modules: Size in fiscal modules.
        municipality: Name of the municipality of registration.
        municipality_code: Its IBGE geocode.
        created_on: Date of registration.
        updated_on: Date of the last change.
    """

    code: str
    geometry: Polygonal
    status: CarStatus | None = None
    kind: CarKind | None = None
    condition: str | None = None
    area_ha: float | None = None
    fiscal_modules: float | None = None
    municipality: str | None = None
    municipality_code: str | None = None
    created_on: date | None = None
    updated_on: date | None = None

    @property
    def unit(self) -> RuralProperty:
        """The property as a territorial unit (validates the CAR code)."""
        return RuralProperty(car_code=self.code)

    @property
    def size_class(self) -> SizeClass | None:
        """Size class by fiscal modules."""
        return SizeClass.of(self.fiscal_modules)


class CarSource(StrEnum):
    """Where a read of the CAR came from."""

    WFS = "wfs"
    """The SICAR web services (official)."""
    PARQUET = "parquet"
    """The GeoParquet copy on Source Cooperative (third party, may lag)."""
    ARCHIVE = "zip"
    """The zip of one property downloaded from the public consultation portal."""


@dataclass(frozen=True, slots=True)
class CarRead:
    """Properties read from one source, with its provenance.

    Attributes:
        properties: The registrations, one per CAR code.
        provenance: Where they came from; cited in the stamp.
        source: Kind of source (official service, copy or zip).
        warnings: Problems met while reading (duplicated codes, unreadable geometries).
    """

    properties: tuple[CarProperty, ...]
    provenance: Provenance
    source: CarSource
    warnings: tuple[str, ...] = ()


class ThemeGroup(StrEnum):
    """What a declared theme means for the characterization of a property."""

    NATIVE_VEGETATION = "native_vegetation"
    CONSOLIDATED = "consolidated"
    FALLOW = "fallow"
    APP = "app"
    APP_TO_RESTORE = "app_to_restore"
    RESTRICTED_USE = "restricted_use"
    LEGAL_RESERVE = "legal_reserve"
    EASEMENT = "easement"
    WATER = "water"
    RELIEF = "relief"

    @property
    def words(self) -> Words:
        """Name of the group, e.g. ``("Reserva Legal", "Legal Reserve")``."""
        return _GROUP_WORDS[self]

    @property
    def color(self) -> str:
        """Map color of the group (the fill colors of the QGIS plugin where it has one)."""
        return _GROUP_COLORS[self]


_GROUP_WORDS: Final[dict[ThemeGroup, Words]] = {
    ThemeGroup.NATIVE_VEGETATION: ("Remanescente de vegetação nativa", "Native vegetation"),
    ThemeGroup.CONSOLIDATED: ("Área consolidada", "Consolidated area"),
    ThemeGroup.FALLOW: ("Área de pousio", "Fallow land"),
    ThemeGroup.APP: ("Área de Preservação Permanente (APP)", "Permanent Preservation Area (APP)"),
    ThemeGroup.APP_TO_RESTORE: (
        "APP a recompor (art. 61-A)",
        "APP to restore (art. 61-A)",
    ),
    ThemeGroup.RESTRICTED_USE: ("Área de uso restrito", "Restricted use area"),
    ThemeGroup.LEGAL_RESERVE: ("Reserva Legal (RL)", "Legal Reserve (RL)"),
    ThemeGroup.EASEMENT: ("Servidão administrativa", "Administrative easement"),
    ThemeGroup.WATER: (
        "Hidrografia e ecossistemas associados",
        "Water bodies and associated ecosystems",
    ),
    ThemeGroup.RELIEF: ("Relevo que gera APP", "Relief that generates APP"),
}
_GROUP_COLORS: Final[dict[ThemeGroup, str]] = {
    ThemeGroup.NATIVE_VEGETATION: "#40ae65",
    ThemeGroup.CONSOLIDATED: "#dddddd",
    ThemeGroup.FALLOW: "#e9d8a6",
    ThemeGroup.APP: "#ffe11e",
    ThemeGroup.APP_TO_RESTORE: "#e0896c",
    ThemeGroup.RESTRICTED_USE: "#fdae6b",
    ThemeGroup.LEGAL_RESERVE: "#1b5e20",
    ThemeGroup.EASEMENT: "#7b4fa0",
    ThemeGroup.WATER: "#2b8cbe",
    ThemeGroup.RELIEF: "#a1887f",
}

_DERIVED: Final = re.compile(
    r"\btotal\b|\barea liquida\b|^area do imovel$|\bem area de\b|\bem area antropizada\b"
)
"""Sums and overlays the SICAR derives from the declared themes; measured here instead."""
_RULES: Final[tuple[tuple[re.Pattern[str], ThemeGroup], ...]] = (
    (re.compile(r"\ba recompor\b|\bescadinha\b"), ThemeGroup.APP_TO_RESTORE),
    (re.compile(r"\bpreservacao permanente\b|^app\b"), ThemeGroup.APP),
    (re.compile(r"\breserva legal\b"), ThemeGroup.LEGAL_RESERVE),
    (re.compile(r"\buso restrito\b"), ThemeGroup.RESTRICTED_USE),
    (
        re.compile(r"\bservidao administrativa\b|\binfraestrutura publica\b|\butilidade publica\b"),
        ThemeGroup.EASEMENT,
    ),
    (re.compile(r"\bvegetacao nativa\b"), ThemeGroup.NATIVE_VEGETATION),
    (re.compile(r"\bconsolidada\b"), ThemeGroup.CONSOLIDATED),
    (re.compile(r"\bpousio\b"), ThemeGroup.FALLOW),
    (
        re.compile(r"\btopo de morro\b|\bdeclividade\b|\bborda\b|\bchapada\b|\baltitude\b"),
        ThemeGroup.RELIEF,
    ),
)


def theme_group(name: str) -> ThemeGroup | None:
    """The group of a SICAR theme name; ``None`` for the perimeter and derived themes.

    Derived themes (``"APP Total"``, ``"Área de Reserva Legal Total"``, ``"Área
    Líquida do Imóvel"``, ``"... em área de Vegetação Nativa"``) are sums and
    overlays of the declared ones; the analysis measures them itself, so they
    are left out. Hilltops, steep slopes, plateau edges and high altitudes are
    relief; names that match no rule (rivers, springs, lakes, wetlands...)
    are water features.

    Examples:
        >>> theme_group("Remanescente de Vegetação Nativa")
        <ThemeGroup.NATIVE_VEGETATION: 'native_vegetation'>
        >>> theme_group("Área de Preservação Permanente de Rios até 10 metros")
        <ThemeGroup.APP: 'app'>
        >>> theme_group("APP Total") is None, theme_group("Área do Imóvel") is None
        (True, True)
        >>> theme_group("Curso d'água natural de até 10 metros")
        <ThemeGroup.WATER: 'water'>
    """
    key = match_key(name)
    if not key or _DERIVED.search(key):
        return None
    for pattern, group in _RULES:
        if pattern.search(key):
            return group
    return ThemeGroup.WATER


def is_perimeter(name: str) -> bool:
    """Whether a theme name is the perimeter of the property (``"Área do Imóvel"``).

    Example:
        >>> is_perimeter("Área do Imovel"), is_perimeter("Área Líquida do Imóvel")
        (True, False)
    """
    return match_key(name) == "area do imovel"


@dataclass(frozen=True, slots=True)
class CarThemeFeature:
    """One declared theme polygon of a property.

    Attributes:
        name: SICAR theme name (``"Reserva Legal Proposta"``).
        group: What the theme means (:func:`theme_group`).
        geometry: The polygon, SIRGAS 2000 longitude/latitude.
        declared_ha: Area declared for this polygon, when the source gives it.
    """

    name: str
    group: ThemeGroup
    geometry: Polygonal
    declared_ha: float | None = None


@dataclass(frozen=True, slots=True)
class CarThemes:
    """The declared themes of one property.

    Attributes:
        code: CAR code of the property.
        features: Every theme polygon, derived themes left out.
        provenance: Where they came from; cited in the stamp.
        source: Kind of source.
    """

    code: str
    features: tuple[CarThemeFeature, ...]
    provenance: Provenance
    source: CarSource
