from __future__ import annotations

import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from geosuite.core.text import fold, match_key, slugify, strip_accents

SLUG = re.compile(r"^([a-z0-9]+(-[a-z0-9]+)*)?$")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("São João del-Rei", "Sao Joao del-Rei"),
        ("Itapuã do Oeste", "Itapua do Oeste"),
        ("Açaí, Ñandú, Über", "Acai, Nandu, Uber"),
    ],
)
def test_strip_accents(text: str, expected: str) -> None:
    assert strip_accents(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("  Santa Bárbara D\u2019Oeste ", "santa barbara d'oeste"),
        ("SANTA  BÁRBARA\td\u00b4Oeste", "santa barbara d'oeste"),
        ("Pau D`Arco", "pau d'arco"),
    ],
)
def test_fold_unifies_case_accents_apostrophes_and_spaces(text: str, expected: str) -> None:
    assert fold(text) == expected


@pytest.mark.parametrize(
    "variant",
    ["Olhos-d'Água", "olhos d agua", "OLHOS D'AGUA", "Olhos d\u2019Água", " olhos--d.agua "],
)
def test_match_key_ignores_punctuation(variant: str) -> None:
    assert match_key(variant) == "olhos d agua"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Juiz de Fora / MG", "juiz-de-fora-mg"),
        ("Região Centro-Oeste", "regiao-centro-oeste"),
        ("!!!", ""),
    ],
)
def test_slugify(text: str, expected: str) -> None:
    assert slugify(text) == expected


def test_slugify_custom_separator() -> None:
    assert slugify("Mata Atlântica", separator="_") == "mata_atlantica"


@given(st.text())
def test_fold_is_idempotent(text: str) -> None:
    assert fold(fold(text)) == fold(text)


@given(st.text())
def test_slug_is_always_file_safe_and_idempotent(text: str) -> None:
    slug = slugify(text)
    assert SLUG.match(slug)
    assert slugify(slug) == slug


PORTUGUESE_NAMES = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyzáàâãéêíóôõúüç -'.", min_size=1, max_size=40
)


@given(PORTUGUESE_NAMES)
def test_match_key_ignores_case_of_portuguese_names(text: str) -> None:
    assert match_key(text.upper()) == match_key(text)
