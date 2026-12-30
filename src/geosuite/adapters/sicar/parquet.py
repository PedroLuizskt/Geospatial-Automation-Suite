"""Property perimeters from the GeoParquet copy of the CAR on Source Cooperative, read with DuckDB.

WRI publishes a copy of every CAR perimeter as one GeoParquet file (WKB in
WGS 84, a ``bbox`` covering column, sorted in space). DuckDB reads it over
HTTP with range requests, so a municipality costs the few row groups whose
boxes meet it, not the whole file: the probe of 2026-12-30 read 3 of 212 row
groups (43.6 MiB, about 5 s) for Buritizeiro/MG (ADR 0001).

The copy is a fallback, never the default: it is a third party's snapshot
(older than the SICAR for the probed property), licensed "other", and it has
no IBGE code, so a municipality is selected by the ``bbox`` column and by the
prefix ``<UF>-<geocode>-`` of the CAR code, which is the municipality of
registration. Its provenance says all of that in the stamp.

DuckDB is the optional extra ``parquet``
(``python -m pip install -e ".[parquet]"``); answers are cached as GeoJSON, so
a second run needs neither DuckDB nor the network.
"""

from __future__ import annotations

import contextlib
import importlib
import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, Protocol

import shapely
from shapely.errors import ShapelyError
from shapely.geometry import mapping

from geosuite.adapters.geojson import checked_collection, compress, decompress
from geosuite.adapters.sicar.records import CACHE_VERSION, records_of, unique_properties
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
from geosuite.domain.features import request_box
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality
from geosuite.exceptions import AOINotFoundError, ConfigurationError, DataSourceError
from geosuite.log import get_logger
from geosuite.ports import Cache, CacheKey, CachePolicy

log = get_logger(__name__)

SOURCE_COOPERATIVE_URL: Final = (
    "https://data.source.coop/tristangruppwri/cadastral/brazil-car-area-imovel/"
    "brazil_car_area_imovel.parquet"
)
DATASET_PAGE: Final = "https://source.coop/tristangruppwri/cadastral"
PUBLISHER: Final = "WRI no Source Cooperative (cópia do SICAR)"
DATASET: Final = "Perímetros do CAR (brazil_car_area_imovel, GeoParquet)"
LICENSE: Final = f"other ({DATASET_PAGE})"
COLUMNS: Final = (
    "cod_imovel",
    "ind_status",
    "ind_tipo",
    "des_condic",
    "num_area",
    "mod_fiscal",
    "municipio",
    "dat_criaca",
    "dat_atuali",
)
INSTALL_HINT: Final = 'the GeoParquet source needs DuckDB: python -m pip install -e ".[parquet]"'


class Connection(Protocol):
    """The part of a DuckDB connection used here."""

    def execute(self, query: str, parameters: object = None) -> Any:
        """Run ``query`` with ``parameters`` and return the connection."""
        ...

    def fetchall(self) -> list[tuple[Any, ...]]:
        """Rows of the last query."""
        ...

    def close(self) -> None:
        """Release the connection."""
        ...


def duckdb_connection() -> Connection:
    """An in-memory DuckDB connection.

    Raises:
        ConfigurationError: If DuckDB is not installed (the ``parquet`` extra).
    """
    try:
        duckdb = importlib.import_module("duckdb")
    except ModuleNotFoundError:
        raise ConfigurationError(INSTALL_HINT) from None
    connection: Connection = duckdb.connect()
    return connection


def _raw_geometries(connection: Connection) -> None:
    """Ask DuckDB for the geometry column as WKB, not as its own GEOMETRY type.

    Releases that do not know the setting already return WKB, so an error is ignored.
    """
    with contextlib.suppress(Exception):  # an older DuckDB, without the setting
        connection.execute("SET enable_geoparquet_conversion = false")


def sql_literal(value: str) -> str:
    """``value`` as an SQL string literal.

    Example:
        >>> sql_literal("s3://bucket/it's.parquet")
        "'s3://bucket/it''s.parquet'"
    """
    return "'" + value.replace("'", "''") + "'"


def parquet_record(properties: Mapping[str, Any], geometry: Polygonal) -> CarProperty:
    """A record from the columns of the copy (names and texts without accents)."""
    code = str(properties["cod_imovel"]).strip().upper()
    return CarProperty(
        code=code,
        geometry=geometry,
        status=CarStatus.parse(properties.get("ind_status")),
        kind=CarKind.parse(properties.get("ind_tipo")),
        condition=clean_text(properties.get("des_condic")),
        area_ha=parse_number(properties.get("num_area")),
        fiscal_modules=parse_number(properties.get("mod_fiscal")),
        municipality=clean_text(properties.get("municipio")),
        municipality_code=code[3:10] if code[3:10].isdigit() else None,
        created_on=parse_date(properties.get("dat_criaca")),
        updated_on=parse_date(properties.get("dat_atuali")),
    )


def _as_geojson(rows: Sequence[tuple[Any, ...]]) -> bytes:
    """Rows of ``COLUMNS`` plus a WKB geometry as a GeoJSON FeatureCollection."""
    features: list[dict[str, Any]] = []
    for row in rows:
        *values, wkb = row
        try:
            geometry: dict[str, Any] | None = dict(mapping(shapely.from_wkb(bytes(wkb))))
        except (ShapelyError, TypeError, ValueError):
            geometry = None
        properties = {
            name: value if value is None or isinstance(value, int | float | str) else str(value)
            for name, value in zip(COLUMNS, values, strict=True)
        }
        features.append({"type": "Feature", "geometry": geometry, "properties": properties})
    return json.dumps({"type": "FeatureCollection", "features": features}).encode()


class ParquetCar:
    """:class:`~geosuite.ports.CarRepository` over the GeoParquet copy, flagged as a copy."""

    def __init__(
        self,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        url: str = SOURCE_COOPERATIVE_URL,
        connect: Callable[[], Connection] = duckdb_connection,
    ) -> None:
        """Prepare the repository.

        Args:
            cache: Stores each answer as compressed GeoJSON, with the regular lifetime.
            policy: Cache behaviour (default, refresh or offline).
            url: The GeoParquet file (HTTP(S) or a local path).
            connect: Opens a DuckDB connection (tests pass a fake).
        """
        self._cache = cache
        self._policy = policy
        self._url = url
        self._connect = connect

    def _select(self, where: str) -> str:
        columns = ", ".join(COLUMNS)
        source = f"read_parquet({sql_literal(self._url)})"
        return f"SELECT {columns}, geometry FROM {source} WHERE {where}"  # noqa: S608

    def _query(self, sql: str, parameters: Sequence[object], what: str) -> bytes:
        connection = self._connect()
        try:
            if self._url.startswith(("http://", "https://", "s3://")):
                connection.execute("INSTALL httpfs")
                connection.execute("LOAD httpfs")
            _raw_geometries(connection)
            log.info("%s: querying %s with DuckDB", what, self._url)
            rows = connection.execute(sql, list(parameters)).fetchall()
        except Exception as exc:  # every DuckDB error (IO, HTTP, parser) is a failed source
            raise DataSourceError(f"{what}: DuckDB failed: {exc}") from exc
        finally:
            connection.close()
        return _as_geojson(rows)

    def _read(
        self, params: Mapping[str, str | float], sql: str, args: Sequence[object], what: str
    ) -> CarRead:
        key = CacheKey(
            "sicar/parquet",
            {"url": self._url, **params},
            version=CACHE_VERSION,
            suffix=".gz",
        )
        payload = self._cache.fetch(
            key, lambda: compress(self._query(sql, args, what)), policy=self._policy, label=what
        )
        collection = checked_collection(decompress(payload.data), what)
        records, warnings = unique_properties(
            records_of(collection["features"], parquet_record), what
        )
        for warning in warnings:
            log.warning("%s", warning)
        return CarRead(
            properties=records,
            provenance=Provenance(
                source=PUBLISHER,
                dataset=DATASET,
                uri=self._url,
                license=LICENSE,
                accessed_at=payload.stored_at,
            ),
            source=CarSource.PARQUET,
            warnings=warnings,
        )

    def property(self, code: str) -> CarRead:
        """The registration of ``code`` in the copy.

        Raises:
            AOINotFoundError: If the code is invalid or not in the copy.
            ConfigurationError: If DuckDB is not installed.
            DataSourceError: If the query fails.
        """
        unit = car_unit(code)
        what = f"GeoParquet CAR {unit.car_code}"
        read = self._read(
            {"code": unit.car_code}, self._select("cod_imovel = ?"), [unit.car_code], what
        )
        if not read.properties:
            raise AOINotFoundError(f"CAR code {unit.car_code} is not in the GeoParquet copy")
        return read

    def municipality(self, unit: Municipality, region: Polygonal) -> CarRead:
        """Every registration whose code starts with ``<UF>-<geocode>-`` near ``region``.

        Raises:
            ConfigurationError: If DuckDB is not installed.
            DataSourceError: If the query fails.
        """
        minx, miny, maxx, maxy = request_box(region.bounds)
        prefix = f"{unit.uf.value}-{unit.geocode}-"
        where = (
            "bbox.xmin <= ? AND bbox.xmax >= ? AND bbox.ymin <= ? AND bbox.ymax >= ? "
            "AND starts_with(cod_imovel, ?)"
        )
        return self._read(
            {"prefix": prefix, "box": f"{minx},{miny},{maxx},{maxy}"},
            self._select(where),
            [maxx, minx, maxy, miny, prefix],
            f"GeoParquet CAR of {unit.label}",
        )
