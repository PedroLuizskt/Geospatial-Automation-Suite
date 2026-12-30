"""Property perimeters from the SICAR GeoServer (WFS 2.0), one layer per state.

``https://geoserver.car.gov.br/geoserver/sicar/ows`` publishes the perimeter
of every CAR registration in ``sicar:sicar_imoveis_<uf>``, with its status,
type, condition, declared area, fiscal modules, municipality and dates
(probed on 2026-12-30, ADR 0001). :class:`SicarGeoServer` reads:

* one property: ``CQL_FILTER=cod_imovel='<code>'`` on the layer of its state;
* a municipality: ``CQL_FILTER=cod_municipio_ibge=<geocode>``, paged with
  ``count``/``startIndex`` and sorted by ``cod_imovel``, so pages never overlap.

The server only negotiates TLS 1.2 with static RSA key exchange, which
Python's default list of cipher suites leaves out, so the handshake fails.
:func:`sicar_mounts` gives the HTTP client a transport for that origin only,
whose context keeps Python's list and appends ``RSA+AESGCM``; certificate
and host name are still verified.

Example:
    >>> from geosuite.adapters.cache import DiskCache  # doctest: +SKIP
    >>> from geosuite.adapters.http import HttpClient  # doctest: +SKIP
    >>> with HttpClient(mounts=sicar_mounts()) as http:  # doctest: +SKIP
    ...     sicar = SicarGeoServer(http, DiskCache(Path("cache")))
    ...     sicar.property("MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2").properties[0].area_ha
    35535.1827
"""

from __future__ import annotations

import math
import ssl
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

import certifi
import httpx

from geosuite.adapters.http import HttpGetter
from geosuite.adapters.sicar.records import (
    CRS,
    SICAR_PUBLISHER,
    Page,
    PageReader,
    cql_literal,
    records_of,
    unique_properties,
)
from geosuite.core.geometry import Polygonal
from geosuite.domain.car import (
    CarKind,
    CarProperty,
    CarRead,
    CarSource,
    CarStatus,
    car_unit,
    clean_text,
    parse_date,
    parse_number,
)
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality
from geosuite.exceptions import AOINotFoundError
from geosuite.log import get_logger
from geosuite.ports import Cache, CachePolicy

log = get_logger(__name__)

SICAR_ORIGIN: Final = "https://geoserver.car.gov.br"
SICAR_WFS: Final = f"{SICAR_ORIGIN}/geoserver/sicar/ows"
WFS_VERSION: Final = "2.0.0"
GEOMETRY_FIELD: Final = "geo_area_imovel"
FIELDS: Final = (
    "cod_imovel",
    "status_imovel",
    "tipo_imovel",
    "condicao",
    "area",
    "m_fiscal",
    "municipio",
    "cod_municipio_ibge",
    "dat_criacao",
    "data_atualizacao",
)
PAGE_SIZE: Final = 1000
PYTHON_CIPHERS: Final = (
    "@SECLEVEL=2:ECDH+AESGCM:ECDH+CHACHA20:ECDH+AES:DHE+AES:!aNULL:!eNULL:!aDSS:!SHA1:!AESCCM"
)
"""The cipher list of Python's default ``ssl`` context (``ssl._DEFAULT_CIPHERS``)."""
SICAR_CIPHERS: Final = (
    "@SECLEVEL=2:ECDH+AESGCM:ECDH+CHACHA20:ECDH+AES:DHE+AES:RSA+AESGCM"
    ":!aNULL:!eNULL:!aDSS:!SHA1:!AESCCM"
)
"""Python's list with ``RSA+AESGCM`` added after the forward-secret suites (ADR 0001)."""
DATASET: Final = "Imóveis do CAR"


def sicar_tls_context() -> ssl.SSLContext:
    """A verifying context (certifi roots, host name checked) that the SICAR server accepts."""
    context = ssl.create_default_context(cafile=certifi.where())
    context.set_ciphers(SICAR_CIPHERS)
    return context


def sicar_mounts() -> dict[str, httpx.BaseTransport]:
    """Transports of :class:`~geosuite.adapters.http.HttpClient` for the SICAR GeoServer only."""
    return {SICAR_ORIGIN: httpx.HTTPTransport(verify=sicar_tls_context())}


def layer_of(uf: str) -> str:
    """WFS type name of the properties of a state.

    Example:
        >>> layer_of("MG")
        'sicar:sicar_imoveis_mg'
    """
    return f"sicar:sicar_imoveis_{uf.lower()}"


def property_record(properties: Mapping[str, Any], geometry: Polygonal) -> CarProperty:
    """A record from the attributes of ``sicar:sicar_imoveis_<uf>``."""
    code = properties.get("cod_municipio_ibge")
    municipality_code = parse_number(code)
    return CarProperty(
        code=str(properties["cod_imovel"]).strip().upper(),
        geometry=geometry,
        status=CarStatus.parse(properties.get("status_imovel")),
        kind=CarKind.parse(properties.get("tipo_imovel")),
        condition=clean_text(properties.get("condicao")),
        area_ha=parse_number(properties.get("area")),
        fiscal_modules=parse_number(properties.get("m_fiscal")),
        municipality=clean_text(properties.get("municipio")),
        municipality_code=(
            str(int(municipality_code))
            if municipality_code is not None and municipality_code.is_integer()
            else None
        ),
        created_on=parse_date(properties.get("dat_criacao")),
        updated_on=parse_date(properties.get("data_atualizacao")),
    )


class SicarGeoServer:
    """:class:`~geosuite.ports.CarRepository` over the SICAR GeoServer."""

    def __init__(
        self,
        http: HttpGetter,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        url: str = SICAR_WFS,
        page_size: int = PAGE_SIZE,
    ) -> None:
        """Prepare the repository.

        Args:
            http: Client used for downloads; it needs :func:`sicar_mounts` to reach
                the real server.
            cache: Stores each page, compressed, with the regular lifetime.
            policy: Cache behaviour (default, refresh or offline).
            url: WFS endpoint.
            page_size: Features per request for a municipality.
        """
        if page_size < 1:
            raise ValueError("page_size must be positive")
        self._pages = PageReader(http, cache, namespace="sicar/imoveis", policy=policy)
        self._url = url
        self._page_size = page_size

    def params(self, layer: str, cql: str, start: int, count: int) -> dict[str, str | int]:
        """Query parameters of one ``GetFeature`` page."""
        return {
            "service": "WFS",
            "version": WFS_VERSION,
            "request": "GetFeature",
            "typeNames": layer,
            "outputFormat": "application/json",
            "srsName": CRS,
            "propertyName": ",".join((*FIELDS, GEOMETRY_FIELD)),
            "CQL_FILTER": cql,
            "sortBy": "cod_imovel",
            "count": count,
            "startIndex": start,
        }

    def _provenance(self, layer: str, accessed_at: datetime) -> Provenance:
        return Provenance(
            source=SICAR_PUBLISHER,
            dataset=f"{DATASET} ({layer})",
            uri=f"{self._url}?service=WFS&typeNames={layer}",
            accessed_at=accessed_at,
        )

    def property(self, code: str) -> CarRead:
        """The registration of ``code`` (see :class:`~geosuite.ports.CarPropertySource`).

        Raises:
            AOINotFoundError: If ``code`` is not a valid CAR code or the registry
                does not have it.
            DataSourceError: If the request fails.
        """
        unit = car_unit(code)
        layer = layer_of(unit.uf.value)
        what = f"SICAR WFS {layer} {unit.car_code}"
        page = self._pages.page(
            self._url,
            self.params(layer, f"cod_imovel={cql_literal(unit.car_code)}", 0, 2),
            what,
        )
        records, warnings = unique_properties(records_of(page.features, property_record), what)
        if not records:
            raise AOINotFoundError(f"CAR code {unit.car_code} is not in the SICAR ({layer})")
        return CarRead(
            properties=records,
            provenance=self._provenance(layer, page.stored_at),
            source=CarSource.WFS,
            warnings=warnings,
        )

    def municipality(self, unit: Municipality, region: Polygonal) -> CarRead:
        """Every registration of ``unit`` (see :class:`~geosuite.ports.CarRepository`).

        Raises:
            DataSourceError: If a page cannot be read.
        """
        del region
        layer = layer_of(unit.uf.value)
        cql = f"cod_municipio_ibge={int(unit.geocode)}"
        what = f"SICAR WFS {layer} of {unit.label}"
        size = self._page_size
        first = self._pages.page(self._url, self.params(layer, cql, 0, size), f"{what} [page 1]")
        pages = math.ceil(first.matched / size) if first.matched is not None else None
        if pages is not None and pages > 1:
            log.info(
                "SICAR: %s has %d propert(ies), read in %d pages", unit.label, first.matched, pages
            )
        features = list(first.features)
        returned, start, number = len(first.features), len(first.features), 1
        while returned >= size and (first.matched is None or start < first.matched):
            number += 1
            total = f"/{pages}" if pages is not None else ""
            page: Page = self._pages.page(
                self._url, self.params(layer, cql, start, size), f"{what} [page {number}{total}]"
            )
            returned = len(page.features)
            features += page.features
            start += returned
        records, warnings = unique_properties(records_of(features, property_record), what)
        for warning in warnings:
            log.warning("%s", warning)
        return CarRead(
            properties=records,
            provenance=self._provenance(layer, first.stored_at),
            source=CarSource.WFS,
            warnings=warnings,
        )
