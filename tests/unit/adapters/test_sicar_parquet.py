"""The GeoParquet copy of the CAR, read with DuckDB from a small file written here.

The file has the columns of ``brazil_car_area_imovel.parquet`` (probed on
2026-12-30): attributes without accents, dates as ``dd/mm/yyyy``, a ``bbox``
struct and the geometry as WKB.
"""

from __future__ import annotations

import importlib
import logging
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import pytest
import shapely
from shapely.geometry import box

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.sicar import parquet
from geosuite.adapters.sicar.parquet import (
    COLUMNS,
    LICENSE,
    SOURCE_COOPERATIVE_URL,
    ParquetCar,
    duckdb_connection,
    sql_literal,
)
from geosuite.domain.car import CarKind, CarSource, CarStatus
from geosuite.domain.territory import UF, Municipality
from geosuite.exceptions import AOINotFoundError, ConfigurationError, DataSourceError
from geosuite.ports import CachePolicy

CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
BURITIZEIRO = Municipality(geocode="3109402", name="Buritizeiro", uf=UF.MG)
REGION = box(-45.5618, -17.9917, -44.7895, -16.5654)


def row(code: str, geometry: Any, **extra: Any) -> tuple[Any, ...]:
    values = {
        "cod_tema": "AREA_IMOVEL",
        "cod_imovel": code,
        "mod_fiscal": 888.3844,
        "num_area": 35535.1827,
        "ind_status": "AT",
        "ind_tipo": "IRU",
        "des_condic": "Aguardando analise",
        "municipio": "Diamantina",
        "cod_estado": "MG",
        "dat_criaca": "09/01/2020",
        "dat_atuali": "09/01/2020",
        **extra,
    }
    minx, miny, maxx, maxy = geometry.bounds
    return (*values.values(), minx, miny, maxx, maxy, shapely.to_wkb(geometry))


def write(path: Path, rows: list[tuple[Any, ...]]) -> Path:
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE t (cod_tema VARCHAR, cod_imovel VARCHAR, mod_fiscal DOUBLE, "
        "num_area DOUBLE, ind_status VARCHAR, ind_tipo VARCHAR, des_condic VARCHAR, "
        "municipio VARCHAR, cod_estado VARCHAR, dat_criaca VARCHAR, dat_atuali VARCHAR, "
        "bbox STRUCT(xmin DOUBLE, ymin DOUBLE, xmax DOUBLE, ymax DOUBLE), geometry BLOB)"
    )
    connection.executemany(
        "INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
        "struct_pack(xmin := ?, ymin := ?, xmax := ?, ymax := ?), ?)",
        rows,
    )
    connection.execute(f"COPY t TO {sql_literal(str(path))} (FORMAT parquet)")
    connection.close()
    return path


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    inside = box(-45.0, -17.0, -44.99, -16.99)
    return write(
        tmp_path / "car.parquet",
        [
            row(CODE, box(-43.9351, -18.3027, -43.7121, -18.0376)),
            row("MG-3109402-" + "A" * 32, inside, municipio="Buritizeiro"),
            row("MG-3109402-" + "A" * 32, inside, municipio="Buritizeiro"),
            row("MG-3109402-" + "B" * 32, inside, ind_status="CA", ind_tipo="AST"),
            row("MG-3151206-" + "C" * 32, inside, municipio="Pirapora"),
            row("MG-3109402-" + "D" * 32, box(-40, -10, -39.9, -9.9)),
        ],
    )


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


def test_a_property_is_read_from_the_copy_and_flagged_as_a_copy(
    copy: Path, cache: DiskCache
) -> None:
    read = ParquetCar(cache, url=str(copy)).property(CODE)
    (record,) = read.properties
    assert record.code == CODE
    assert record.status is CarStatus.ACTIVE
    assert record.kind is CarKind.RURAL
    assert record.condition == "Aguardando analise"
    assert record.area_ha == 35535.1827
    assert record.fiscal_modules == 888.3844
    assert record.municipality_code == "3121605"
    assert record.created_on == date(2020, 1, 9)
    assert record.geometry.bounds == pytest.approx((-43.9351, -18.3027, -43.7121, -18.0376))
    assert read.source is CarSource.PARQUET
    assert read.provenance.license == LICENSE
    assert "cópia do SICAR" in read.provenance.source


def test_a_code_missing_from_the_copy_is_not_found(copy: Path, cache: DiskCache) -> None:
    with pytest.raises(AOINotFoundError, match="is not in the GeoParquet copy"):
        ParquetCar(cache, url=str(copy)).property("MG-3121605-" + "F" * 32)


def test_a_municipality_is_its_code_prefix_inside_its_box(
    copy: Path, cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        read = ParquetCar(cache, url=str(copy)).municipality(BURITIZEIRO, REGION)
    codes = sorted(record.code for record in read.properties)
    assert codes == ["MG-3109402-" + "A" * 32, "MG-3109402-" + "B" * 32]
    assert read.warnings == ("GeoParquet CAR of Buritizeiro/MG: 1 repeated CAR code(s) kept once",)
    assert "repeated CAR code" in caplog.text


def test_answers_are_cached_so_a_second_run_needs_no_duckdb(copy: Path, cache: DiskCache) -> None:
    ParquetCar(cache, url=str(copy)).property(CODE)

    def unavailable() -> parquet.Connection:
        raise ConfigurationError(parquet.INSTALL_HINT)

    offline = ParquetCar(cache, url=str(copy), connect=unavailable, policy=CachePolicy.OFFLINE)
    assert offline.property(CODE).properties[0].code == CODE


class FakeConnection:
    """Records the statements and answers the query with ``rows``."""

    def __init__(self, rows: list[tuple[Any, ...]], *, fail_on: str | None = None) -> None:
        self.rows = rows
        self.fail_on = fail_on
        self.statements: list[tuple[str, object]] = []
        self.closed = False

    def execute(self, query: str, parameters: object = None) -> FakeConnection:
        self.statements.append((query, parameters))
        if self.fail_on is not None and query.startswith(self.fail_on):
            raise RuntimeError(f"cannot run {self.fail_on}")
        return self

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows

    def close(self) -> None:
        self.closed = True


def test_a_remote_copy_loads_httpfs_and_queries_with_parameters(cache: DiskCache) -> None:
    connection = FakeConnection([])
    ParquetCar(cache, connect=lambda: connection).municipality(BURITIZEIRO, REGION)
    statements = [query for query, _ in connection.statements]
    assert statements[:3] == [
        "INSTALL httpfs",
        "LOAD httpfs",
        "SET enable_geoparquet_conversion = false",
    ]
    query, parameters = connection.statements[-1]
    assert f"read_parquet('{SOURCE_COOPERATIVE_URL}')" in query
    assert "starts_with(cod_imovel, ?)" in query
    assert parameters == [-44.7895, -45.5618, -16.5654, -17.9917, "MG-3109402-"]
    assert connection.closed


def test_a_duckdb_without_the_geoparquet_setting_still_works(cache: DiskCache) -> None:
    wkb = shapely.to_wkb(box(0, 0, 1, 1))
    values = [CODE, "AT", "IRU", None, 1.5, 0.2, "Diamantina", date(2020, 1, 9), None]
    connection = FakeConnection([(*values, wkb)], fail_on="SET")
    read = ParquetCar(cache, url="/data/car.parquet", connect=lambda: connection).property(CODE)
    assert read.properties[0].created_on == date(2020, 1, 9)
    assert read.properties[0].condition is None
    assert connection.statements[0][0].startswith("SET")


def test_unreadable_geometries_are_left_out_with_a_warning(cache: DiskCache) -> None:
    values = [None] * (len(COLUMNS) - 1)
    rows = [
        (f"MG-3109402-{'E' * 32}", *values, b"not wkb"),
        (f"MG-3109402-{'F' * 32}", *values, None),
    ]
    read = ParquetCar(cache, connect=lambda: FakeConnection(rows)).municipality(BURITIZEIRO, REGION)
    assert read.properties == ()
    assert read.warnings == (
        "GeoParquet CAR of Buritizeiro/MG: 2 feature(s) without a readable geometry or code "
        "left out",
    )


def test_a_failed_query_is_a_data_source_error(cache: DiskCache) -> None:
    connection = FakeConnection([], fail_on="SELECT")
    with pytest.raises(DataSourceError, match="DuckDB failed: cannot run SELECT"):
        ParquetCar(cache, connect=lambda: connection).property(CODE)
    assert connection.closed


def test_without_duckdb_the_error_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    real = importlib.import_module

    def missing(name: str, package: str | None = None) -> Any:
        if name == "duckdb":
            raise ModuleNotFoundError(name)
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", missing)
    with pytest.raises(ConfigurationError, match=r"\.\[parquet\]"):
        duckdb_connection()


def test_duckdb_connections_answer_queries() -> None:
    connection = duckdb_connection()
    assert connection.execute("SELECT 42").fetchall() == [(42,)]
    connection.close()
