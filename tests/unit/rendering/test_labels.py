from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from geosuite.domain.provenance import Provenance
from geosuite.rendering import labels
from geosuite.rendering.labels import Language, cite, format_date, format_number, hemispheres, label


def test_every_label_exists_in_both_languages() -> None:
    for key, (portuguese, english) in labels._LABELS.items():
        assert portuguese.strip(), key
        assert english.strip(), key


def test_label_follows_the_language() -> None:
    assert label("statistics", Language.PT_BR) == "QUADRO DE ESTATÍSTICAS"
    assert label("statistics", Language.EN) == "STATISTICS"


def test_unknown_label_is_a_programming_error() -> None:
    with pytest.raises(KeyError):
        label("no-such-label", Language.PT_BR)


def test_hemisphere_letters() -> None:
    assert hemispheres(Language.PT_BR) == ("L", "O", "N", "S")
    assert hemispheres(Language.EN) == ("E", "W", "N", "S")


@pytest.mark.parametrize(
    ("value", "lang", "decimals", "expected"),
    [
        (143578.94, Language.PT_BR, 1, "143.578,9"),
        (143578.94, Language.EN, 1, "143,578.9"),
        (166000, Language.PT_BR, 0, "166.000"),
        (0.5, Language.PT_BR, 2, "0,50"),
        (-1234.5, Language.EN, 0, "-1,234"),
    ],
)
def test_number_separators(value: float, lang: Language, decimals: int, expected: str) -> None:
    assert format_number(value, lang, decimals) == expected


def test_dates() -> None:
    assert format_date(date(2026, 12, 2), Language.PT_BR) == "02/12/2026"
    assert format_date(date(2026, 12, 2), Language.EN) == "2026-12-02"


def test_citation_with_and_without_version() -> None:
    accessed = datetime(2026, 12, 2, 18, 0, tzinfo=UTC)
    with_version = Provenance(
        source="IBGE - API de Malhas v3",
        dataset="Malha municipal",
        version="qualidade maxima",
        uri="https://servicodados.ibge.gov.br/api/v3/malhas/municipios/3136702",
        accessed_at=accessed,
    )
    assert cite(with_version, Language.PT_BR) == (
        "IBGE - API de Malhas v3, Malha municipal (qualidade maxima), acesso em 02/12/2026"
    )
    bare = with_version.model_copy(update={"version": None})
    assert (
        cite(bare, Language.EN) == "IBGE - API de Malhas v3, Malha municipal, accessed 2026-12-02"
    )
