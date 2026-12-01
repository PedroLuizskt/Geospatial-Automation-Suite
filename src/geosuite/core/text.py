"""Text normalization for matching Brazilian place names and building file names.

Official names mix accents, apostrophe variants and hyphens: "Olhos-d'Água",
"Santa Bárbara d'Oeste", "Pau D'Arco". :func:`match_key` reduces each name to a
comparison key so user input and IBGE records meet halfway, and :func:`slugify`
turns any label into a lowercase ASCII token safe for file names.
"""

from __future__ import annotations

import re
import unicodedata

_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u00b4": "'", "`": "'"})
_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_WHITESPACE = re.compile(r"\s+")


def strip_accents(text: str) -> str:
    """Remove diacritics while keeping the base letters ("São João" -> "Sao Joao").

    Args:
        text: Any Unicode string.

    Returns:
        The string with combining marks removed, in NFC form.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    without_marks = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", without_marks)


def fold(text: str) -> str:
    """Return a case- and accent-insensitive form of ``text``.

    Apostrophe variants become ``'`` and runs of whitespace become one space, so
    two spellings of the same name fold to the same string.

    Args:
        text: Any Unicode string.

    Returns:
        The folded string.

    Examples:
        >>> fold("  Santa Bárbara D\u2019Oeste ")
        "santa barbara d'oeste"
    """
    folded = strip_accents(text.translate(_APOSTROPHES)).casefold()
    return _WHITESPACE.sub(" ", folded).strip()


def match_key(text: str) -> str:
    """Return a key for comparing place names that ignores punctuation entirely.

    Hyphens, apostrophes and dots are treated as word separators, so
    "Olhos-d'Água", "olhos d agua" and "OLHOS D'AGUA" share one key.

    Args:
        text: A place name as typed by a user or returned by an API.

    Returns:
        Space-separated lowercase ASCII words.

    Examples:
        >>> match_key("Olhos-d'Água")
        'olhos d agua'
    """
    return _NON_ALNUM.sub(" ", fold(text)).strip()


def slugify(text: str, separator: str = "-") -> str:
    """Turn ``text`` into a lowercase ASCII slug for file and folder names.

    Args:
        text: Any label, e.g. a municipality name.
        separator: Character placed between words.

    Returns:
        The slug, or an empty string when ``text`` has no letters or digits.

    Examples:
        >>> slugify("Juiz de Fora / MG")
        'juiz-de-fora-mg'
    """
    return match_key(text).replace(" ", separator)
