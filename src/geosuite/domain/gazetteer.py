"""Name and code resolution for territorial units, without any I/O.

:class:`Gazetteer` indexes the official list of municipalities (supplied by an
adapter) and turns user input into exactly one :class:`Municipality`:

* a 7-digit IBGE geocode is looked up directly;
* a name matches regardless of accents, case, hyphens and apostrophes
  ("olhos dagua" is not "Olhos-d'Água", but "olhos d agua" is);
* a name shared by several states raises :class:`AmbiguousAOIError` listing
  every candidate, unless the state (UF) narrows it down;
* an unknown name raises :class:`AOINotFoundError` with close spellings.

States and macro-regions are fixed by the Constitution, so
:func:`resolve_state` and :func:`resolve_region` need no external data.
"""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Final

from geosuite.core.text import match_key
from geosuite.domain.territory import UF, MacroRegion, Municipality
from geosuite.exceptions import AmbiguousAOIError, AOINotFoundError

_GEOCODE: Final = re.compile(r"^\d{7}$")
_UF_CODE: Final = re.compile(r"^\d{2}$")
SUGGESTION_CUTOFF: Final = 0.8
MAX_SUGGESTIONS: Final = 5

_REGION_ALIASES: Final[dict[str, MacroRegion]] = {
    "n": MacroRegion.NORTE,
    "ne": MacroRegion.NORDESTE,
    "se": MacroRegion.SUDESTE,
    "s": MacroRegion.SUL,
    "co": MacroRegion.CENTRO_OESTE,
}


def resolve_state(query: str) -> UF:
    """Return the UF named by an acronym, a 2-digit IBGE code or a state name.

    Args:
        query: ``"MG"``, ``"31"``, ``"Minas Gerais"`` or ``"minas-gerais"``.

    Raises:
        AOINotFoundError: If no state matches.

    Examples:
        >>> resolve_state("sao paulo")
        <UF.SP: 'SP'>
    """
    text = query.strip()
    if text.upper() in UF.__members__:
        return UF(text.upper())
    if _UF_CODE.fullmatch(text):
        try:
            return UF.from_ibge_code(text)
        except ValueError:
            pass
    wanted = match_key(text)
    for uf in UF:
        if match_key(uf.state_name) == wanted:
            return uf
    raise AOINotFoundError(f"No state (UF) matches {query!r}; use an acronym such as MG or SP")


def resolve_region(query: str) -> MacroRegion:
    """Return the macro-region named by its name, IBGE code (1-5) or acronym.

    Args:
        query: ``"Sudeste"``, ``"3"``, ``"SE"`` or ``"centro oeste"``.

    Raises:
        AOINotFoundError: If no macro-region matches.
    """
    text = query.strip()
    if text.isdigit() and int(text) in {region.value for region in MacroRegion}:
        return MacroRegion(int(text))
    wanted = match_key(text)
    if wanted in _REGION_ALIASES:
        return _REGION_ALIASES[wanted]
    for region in MacroRegion:
        if match_key(region.display_name) == wanted:
            return region
    names = ", ".join(region.display_name for region in MacroRegion)
    raise AOINotFoundError(f"No macro-region matches {query!r}; expected one of {names}")


class Gazetteer:
    """Immutable index of municipalities by geocode and by name."""

    def __init__(self, municipalities: Iterable[Municipality]) -> None:
        """Index ``municipalities``.

        Args:
            municipalities: Every municipality of the country (or of a test subset).

        Raises:
            ValueError: If two entries share a geocode.
        """
        by_geocode: dict[str, Municipality] = {}
        by_name: defaultdict[str, list[Municipality]] = defaultdict(list)
        for municipality in municipalities:
            if municipality.geocode in by_geocode:
                raise ValueError(f"Duplicate geocode {municipality.geocode} in the gazetteer")
            by_geocode[municipality.geocode] = municipality
            by_name[match_key(municipality.name)].append(municipality)
        self._by_geocode = by_geocode
        self._by_name = {key: tuple(sorted(found, key=_order)) for key, found in by_name.items()}

    def __len__(self) -> int:
        """Number of municipalities indexed."""
        return len(self._by_geocode)

    def __iter__(self) -> Iterator[Municipality]:
        """Iterate over the municipalities ordered by geocode."""
        return iter(sorted(self._by_geocode.values(), key=lambda item: item.geocode))

    def by_geocode(self, geocode: str) -> Municipality:
        """Return the municipality with a 7-digit IBGE geocode.

        Raises:
            AOINotFoundError: If the geocode is unknown.
        """
        try:
            return self._by_geocode[geocode.strip()]
        except KeyError:
            raise AOINotFoundError(f"No municipality has IBGE code {geocode.strip()}") from None

    def find(self, name: str, uf: UF | None = None) -> tuple[Municipality, ...]:
        """Return every municipality whose name matches ``name``, optionally in one UF."""
        found = self._by_name.get(match_key(name), ())
        return tuple(item for item in found if uf is None or item.uf is uf)

    def suggest(self, name: str, uf: UF | None = None) -> tuple[Municipality, ...]:
        """Return municipalities with names close to ``name`` (typos, missing words)."""
        close = difflib.get_close_matches(
            match_key(name), self._by_name, n=MAX_SUGGESTIONS, cutoff=SUGGESTION_CUTOFF
        )
        found = [item for key in close for item in self._by_name[key]]
        return tuple(item for item in found if uf is None or item.uf is uf)[:MAX_SUGGESTIONS]

    def resolve(self, query: str, uf: UF | None = None) -> Municipality:
        """Turn a name or geocode into exactly one municipality.

        Args:
            query: Municipality name in any spelling, or its 7-digit IBGE code.
            uf: State that must contain the municipality.

        Returns:
            The single matching municipality.

        Raises:
            AmbiguousAOIError: If the name exists in more than one state and ``uf``
                is not given. The message lists every candidate with its code.
            AOINotFoundError: If nothing matches; close spellings are suggested.
        """
        text = query.strip()
        if _GEOCODE.fullmatch(text):
            municipality = self.by_geocode(text)
            if uf is not None and municipality.uf is not uf:
                raise AOINotFoundError(
                    f"IBGE code {text} is {municipality.label}, which is not in {uf.value}"
                )
            return municipality
        matches = self.find(text, uf)
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise AmbiguousAOIError(text, [_candidate(item) for item in matches])
        raise AOINotFoundError(self._not_found_message(text, uf))

    def _not_found_message(self, query: str, uf: UF | None) -> str:
        scope = f" in {uf.value}" if uf is not None else ""
        message = f"No municipality named {query!r}{scope}."
        elsewhere = self.find(query) if uf is not None else ()
        if elsewhere:
            states = ", ".join(_candidate(item) for item in elsewhere)
            return f"{message} The name exists in: {states}."
        suggestions = self.suggest(query, uf)
        if suggestions:
            return f"{message} Did you mean: {', '.join(_candidate(i) for i in suggestions)}?"
        return message


def _order(municipality: Municipality) -> tuple[str, str]:
    return (municipality.uf.value, municipality.geocode)


def _candidate(municipality: Municipality) -> str:
    return f"{municipality.label} ({municipality.geocode})"
