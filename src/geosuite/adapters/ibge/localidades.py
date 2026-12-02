"""Official list of municipalities from the IBGE API de Localidades (v1).

One request returns every municipality of the country (about 1.5 MB of JSON).
The list is cached and parsed into a :class:`~geosuite.domain.gazetteer.Gazetteer`,
so name lookups are local, accent-insensitive and report homonyms instead of
silently picking one.

Only ``id`` and ``nome`` are read from each record. The state comes from the
first two digits of the geocode, which the IBGE coding scheme guarantees; the
nested ``microrregiao`` chain is ``null`` for municipalities created after 2017
(e.g. Boa Esperança do Norte/MT), and parsers that follow it break.
"""

from __future__ import annotations

import json
from typing import Any, Final

from pydantic import ValidationError

from geosuite.adapters.http import HttpGetter
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.territory import UF, Municipality
from geosuite.exceptions import DataSourceError
from geosuite.ports import Cache, CacheKey, CachePolicy

IBGE_API: Final = "https://servicodados.ibge.gov.br/api"
MUNICIPALITIES_URL: Final = f"{IBGE_API}/v1/localidades/municipios"
MUNICIPALITIES_KEY: Final = CacheKey(
    "ibge/localidades", {"resource": "municipios"}, version="1", suffix=".json"
)


def parse_municipalities(payload: bytes) -> list[Municipality]:
    """Parse the JSON list returned by ``/v1/localidades/municipios``.

    Args:
        payload: Raw response body.

    Returns:
        One :class:`Municipality` per record, in the order received.

    Raises:
        DataSourceError: If the body is not a non-empty list of records with an
            integer ``id`` of 7 digits and a non-empty ``nome``.
    """
    try:
        records: Any = json.loads(payload)
    except ValueError as exc:
        raise DataSourceError(f"IBGE Localidades answered invalid JSON: {exc}") from exc
    if not isinstance(records, list) or not records:
        raise DataSourceError("IBGE Localidades did not return a list of municipalities")
    municipalities: list[Municipality] = []
    for position, record in enumerate(records):
        municipalities.append(_parse_record(record, position))
    return municipalities


def _parse_record(record: Any, position: int) -> Municipality:
    try:
        geocode = str(record["id"])
        name = record["nome"]
        uf = UF.from_ibge_code(geocode[:2])
        return Municipality(geocode=geocode, name=name, uf=uf)
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise DataSourceError(
            f"IBGE Localidades record #{position} is not a valid municipality: {record!r:.120}"
        ) from exc


class IbgeLocalidades:
    """:class:`~geosuite.ports.MunicipalityDirectory` backed by the IBGE API."""

    def __init__(
        self,
        http: HttpGetter,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        url: str = MUNICIPALITIES_URL,
    ) -> None:
        """Prepare the directory; nothing is downloaded until :meth:`gazetteer`.

        Args:
            http: Client used for the download.
            cache: Cache that stores the raw list.
            policy: Cache behaviour (default, refresh or offline).
            url: Endpoint of the full list; override only in tests.
        """
        self._http = http
        self._cache = cache
        self._policy = policy
        self._url = url
        self._gazetteer: Gazetteer | None = None

    def gazetteer(self) -> Gazetteer:
        """Return the index of every municipality, downloading the list if needed."""
        if self._gazetteer is None:
            payload = self._cache.fetch(
                MUNICIPALITIES_KEY,
                lambda: self._http.get_bytes(self._url),
                policy=self._policy,
                label="IBGE municipality list",
            )
            self._gazetteer = Gazetteer(parse_municipalities(payload.data))
        return self._gazetteer
