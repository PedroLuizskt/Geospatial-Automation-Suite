from __future__ import annotations

import math
from datetime import UTC, date, datetime

import pytest
from shapely.geometry import box

from geosuite.domain.car import (
    CarKind,
    CarProperty,
    CarStatus,
    SizeClass,
    ThemeGroup,
    car_unit,
    clean_text,
    is_perimeter,
    parse_date,
    parse_number,
    theme_group,
)
from geosuite.exceptions import AOINotFoundError

CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("AT", CarStatus.ACTIVE),
        (" pe ", CarStatus.PENDING),
        ("Suspenso", CarStatus.SUSPENDED),
        ("CA", CarStatus.CANCELLED),
        ("retificado", CarStatus.RECTIFIED),
        ("XX", None),
        (None, None),
    ],
)
def test_status_parses_codes_and_names(raw: object, expected: CarStatus | None) -> None:
    assert CarStatus.parse(raw) is expected


def test_every_status_has_words_and_a_color() -> None:
    for status in CarStatus:
        portuguese, english = status.words
        assert portuguese
        assert english
        assert status.color.startswith("#")
        assert len(status.color) == 7


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("IRU", CarKind.RURAL),
        ("RU", CarKind.RURAL),
        ("Imóvel rural", CarKind.RURAL),
        ("AST", CarKind.SETTLEMENT),
        ("Povos e comunidades tradicionais", CarKind.TRADITIONAL),
        ("pct", CarKind.TRADITIONAL),
        ("other", None),
        (None, None),
    ],
)
def test_kind_parses_codes_and_names(raw: object, expected: CarKind | None) -> None:
    assert CarKind.parse(raw) is expected


@pytest.mark.parametrize(
    ("modules", "expected"),
    [
        (0.0, SizeClass.MINIFUNDIUM),
        (0.99, SizeClass.MINIFUNDIUM),
        (1.0, SizeClass.SMALL),
        (4.0, SizeClass.SMALL),
        (4.5, SizeClass.MEDIUM),
        (15.0, SizeClass.MEDIUM),
        (15.01, SizeClass.LARGE),
        (None, None),
        (-1.0, None),
        (math.nan, None),
    ],
)
def test_size_class_follows_the_fiscal_modules(
    modules: float | None, expected: SizeClass | None
) -> None:
    assert SizeClass.of(modules) is expected


def test_every_size_class_names_its_range() -> None:
    assert all("MF" in size.words[0] and "FM" in size.words[1] for size in SizeClass)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2020-01-09T17:26:37.987Z", date(2020, 1, 9)),
        ("2025-03-07Z", date(2025, 3, 7)),
        ("09/01/2020", date(2020, 1, 9)),
        (datetime(2024, 5, 14, 12, 0, tzinfo=UTC), date(2024, 5, 14)),
        (date(2024, 5, 14), date(2024, 5, 14)),
        ("2024-02-30", None),
        ("31/02/2020", None),
        ("ontem", None),
        (20200109, None),
        (None, None),
    ],
)
def test_dates_of_every_source_are_read(raw: object, expected: date | None) -> None:
    assert parse_date(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (35535.1827, 35535.1827),
        (3, 3.0),
        ("888.3844", 888.3844),
        (" 888,3844 ", 888.3844),
        ("", None),
        ("abc", None),
        (True, None),
        (None, None),
        (math.inf, None),
        ([1], None),
    ],
)
def test_numbers_are_read_from_numbers_and_texts(raw: object, expected: float | None) -> None:
    assert parse_number(raw) == expected


def test_text_is_stripped_and_blank_is_missing() -> None:
    assert clean_text("  Aguardando   análise ") == "Aguardando análise"
    assert clean_text("   ") is None
    assert clean_text(None) is None
    assert clean_text(3109402) == "3109402"


def test_car_unit_accepts_typed_codes_and_rejects_invalid_ones() -> None:
    assert car_unit(CODE.lower()).car_code == CODE
    with pytest.raises(AOINotFoundError, match=r"Invalid CAR code 'MG-123': CAR code must look"):
        car_unit("MG-123")
    with pytest.raises(AOINotFoundError, match="is not in SP"):
        car_unit("SP-3121605-0C5FDE61120E4BB7B3CD1728A97638E2")


def test_a_property_knows_its_unit_and_size() -> None:
    record = CarProperty(code=CODE, geometry=box(0, 0, 1, 1), fiscal_modules=888.3844)
    assert record.unit.municipality_geocode == "3121605"
    assert record.size_class is SizeClass.LARGE
    assert CarProperty(code=CODE, geometry=box(0, 0, 1, 1)).size_class is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION),
        ("Área Consolidada", ThemeGroup.CONSOLIDATED),
        ("Área de Pousio", ThemeGroup.FALLOW),
        ("Área de Preservação Permanente de Rios até 10 metros", ThemeGroup.APP),
        ("APP de Nascentes ou Olhos d'Água Perenes", ThemeGroup.APP),
        (
            "Área de Preservação Permanente a recompor de Rios até 10 metros",
            ThemeGroup.APP_TO_RESTORE,
        ),
        ("APP escadinha de rios até 10 metros", ThemeGroup.APP_TO_RESTORE),
        ("Área de Uso Restrito para declividade de 25 a 45 graus", ThemeGroup.RESTRICTED_USE),
        ("Reserva Legal Proposta", ThemeGroup.LEGAL_RESERVE),
        ("Reserva Legal Averbada", ThemeGroup.LEGAL_RESERVE),
        ("Infraestrutura Pública", ThemeGroup.EASEMENT),
        ("Utilidade Pública", ThemeGroup.EASEMENT),
        ("Área de Servidão Administrativa", ThemeGroup.EASEMENT),
        ("Curso d'água natural de até 10 metros", ThemeGroup.WATER),
        ("Área de Topo de Morro", ThemeGroup.RELIEF),
        ("Área com Declividade Superior a 45 graus", ThemeGroup.RELIEF),
        ("Lago natural", ThemeGroup.WATER),
        ("APP Total", None),
        ("Área de Reserva Legal Total", None),
        ("Área do Imóvel", None),
        ("Área Líquida do Imóvel", None),
        ("Área de Preservação Permanente em área de Vegetação Nativa", None),
        ("Área de Preservação Permanente em área antropizada", None),
        ("", None),
    ],
)
def test_theme_names_fall_into_groups(name: str, expected: ThemeGroup | None) -> None:
    assert theme_group(name) is expected


def test_every_group_has_words_and_a_color() -> None:
    for group in ThemeGroup:
        assert all(group.words)
        assert group.color.startswith("#")


def test_the_perimeter_theme_is_recognized_with_or_without_accents() -> None:
    assert is_perimeter("Área do Imóvel")
    assert is_perimeter("AREA DO IMOVEL")
    assert not is_perimeter("Área Líquida do Imóvel")
