"""The zip of a property from the public consultation portal, read offline.

``tests/fixtures/sicar/imovel_mg_3121605_feicoes.zip`` is the real download of
MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 (39 KB): four nested zips of
shapefiles with UTF-8 ``.dbf`` files and no ``.cpg``.
"""

from __future__ import annotations

import io
import logging
import shutil
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import box

from geosuite.adapters.sicar import archive
from geosuite.adapters.sicar.archive import SicarArchive
from geosuite.core.geometry import area_m2
from geosuite.domain.car import CarKind, CarSource, CarStatus, ThemeGroup
from geosuite.exceptions import AOINotFoundError, DataSourceError

FIXTURE = (
    Path(__file__).resolve().parents[2] / "fixtures" / "sicar" / "imovel_mg_3121605_feicoes.zip"
)
CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"


@pytest.fixture
def portal_zip(tmp_path: Path) -> Path:
    """The fixture under the name the portal gives it, accents included."""
    target = tmp_path / f"{CODE}_Feições.zip"
    shutil.copyfile(FIXTURE, target)
    return target


def shapefile(folder: Path, name: str, rows: list[dict[str, Any]], **options: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    geometries = [row.pop("geometry") for row in rows]
    crs = options.pop("crs", "EPSG:4674")
    frame = gpd.GeoDataFrame(rows, geometry=geometries, crs=crs)
    path = folder / f"{name}.shp"
    frame.to_file(path, **options)
    path.with_suffix(".cpg").unlink(missing_ok=True)
    return path


def zipped(folder: Path, target: Path) -> Path:
    with zipfile.ZipFile(target, "w") as bundle:
        for path in sorted(folder.iterdir()):
            bundle.write(path, f"inner/{path.name}")
    return target


def test_the_portal_zip_gives_the_perimeter_with_its_attributes(portal_zip: Path) -> None:
    read = SicarArchive(portal_zip).property(CODE.lower())
    (record,) = read.properties
    assert record.code == CODE
    assert record.status is CarStatus.ACTIVE
    assert record.kind is CarKind.RURAL
    assert record.area_ha == 35535.1827
    assert record.fiscal_modules == 888.3844
    assert record.municipality == "Diamantina"
    assert record.municipality_code == "3121605"
    assert record.created_on is None
    assert area_m2(record.geometry, "EPSG:4674") > 0
    assert read.source is CarSource.ARCHIVE
    assert read.provenance.uri == portal_zip.name
    assert read.provenance.dataset == "Feições do imóvel (arquivo da consulta pública)"


def test_the_portal_zip_gives_the_declared_themes_with_their_accents(portal_zip: Path) -> None:
    themes = SicarArchive(portal_zip).themes(CODE)
    found = sorted((item.name, item.group, item.declared_ha) for item in themes.features)
    assert found == [
        ("Curso d'água natural de até 10 metros", ThemeGroup.WATER, 1.2544),
        ("Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION, 35534.5556),
        ("Reserva Legal Proposta", ThemeGroup.LEGAL_RESERVE, 7364.7226),
        ("Área de Preservação Permanente de Rios até 10 metros", ThemeGroup.APP, 18.9711),
    ]
    assert themes.code == CODE
    assert themes.source is CarSource.ARCHIVE


def test_the_archive_is_unpacked_once(portal_zip: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Path] = []
    real = archive._features

    def counted(path: Path) -> Any:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(archive, "_features", counted)
    source = SicarArchive(portal_zip)
    source.property(CODE)
    source.themes(CODE)
    assert len(calls) == 4


def test_another_code_is_not_in_the_archive(portal_zip: Path) -> None:
    other = "MG-3121605-" + "A" * 32
    with pytest.raises(AOINotFoundError, match=rf"holds the property {CODE}, not {other}"):
        SicarArchive(portal_zip).themes(other)


def test_a_folder_of_latin1_shapefiles_in_utm_is_read(tmp_path: Path) -> None:
    folder = tmp_path / "imovel"
    perimeter = box(600000, 7990000, 601000, 7991000)
    shapefile(
        folder,
        "Area_do_Imovel",
        [
            {
                "recibo": CODE,
                "tema": "Área do Imóvel",
                "area": 100.0,
                "status": "PE",
                "inscricao": "2020-01-09",
                "geometry": perimeter,
            }
        ],
        crs="EPSG:31983",
        encoding="ISO-8859-1",
    )
    shapefile(
        folder,
        "Cobertura_do_Solo",
        [
            {
                "recibo": CODE,
                "tema": "Área Consolidada",
                "area": 40.0,
                "geometry": box(600000, 7990000, 600400, 7991000),
            },
            {
                "recibo": CODE,
                "tema": None,
                "area": 1.0,
                "geometry": box(600500, 7990000, 600600, 7990100),
            },
        ],
        crs="EPSG:31983",
        encoding="ISO-8859-1",
    )
    source = SicarArchive(folder)
    record = source.property(CODE).properties[0]
    assert record.status is CarStatus.PENDING
    assert record.created_on == date(2020, 1, 9)
    assert record.geometry.bounds[0] == pytest.approx(-44.0545, abs=1e-3)
    themes = source.themes(CODE).features
    assert [(item.name, item.group) for item in themes] == [
        ("Área Consolidada", ThemeGroup.CONSOLIDATED)
    ]


def test_a_zip_of_plain_shapefiles_without_theme_names_uses_the_layer_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    folder = tmp_path / "plain"
    shapefile(folder, "Area_do_Imovel", [{"recibo": CODE, "geometry": box(-44, -18, -43.9, -17.9)}])
    shapefile(
        folder,
        "Reserva_Legal",
        [{"recibo": CODE, "area": 2.0, "geometry": box(-44, -18, -43.95, -17.95)}],
    )
    bundle = zipped(folder, tmp_path / "plain.zip")
    source = SicarArchive(bundle)
    assert source.property(CODE).properties[0].code == CODE
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        assert source.themes(CODE).features == ()
    assert "1 polygon(s) without a theme name left out" in caplog.text


def test_an_archive_without_a_perimeter_is_rejected(tmp_path: Path) -> None:
    folder = tmp_path / "only_themes"
    shapefile(
        folder,
        "Reserva_Legal",
        [
            {
                "recibo": CODE,
                "tema": "Reserva Legal Proposta",
                "geometry": box(-44, -18, -43.9, -17.9),
            }
        ],
    )
    with pytest.raises(DataSourceError, match="no perimeter of a property"):
        SicarArchive(folder).property(CODE)


def test_missing_bad_and_empty_archives_are_data_source_errors(tmp_path: Path) -> None:
    with pytest.raises(DataSourceError, match="Cannot read the CAR archive"):
        SicarArchive(tmp_path / "missing.zip").property(CODE)
    bad = tmp_path / "bad.zip"
    bad.write_bytes(b"not a zip")
    with pytest.raises(DataSourceError, match="is not a zip archive"):
        SicarArchive(bad).property(CODE)
    empty = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty, "w") as bundle:
        bundle.writestr("folder/", "")
        bundle.writestr("readme.txt", "nothing here")
    with pytest.raises(DataSourceError, match="no shapefile in the CAR archive"):
        SicarArchive(empty).property(CODE)


def test_a_broken_shapefile_is_a_data_source_error(tmp_path: Path) -> None:
    folder = tmp_path / "broken"
    folder.mkdir()
    (folder / "Area_do_Imovel.shp").write_bytes(b"\x00" * 120)
    with pytest.raises(DataSourceError, match=r"cannot read Area_do_Imovel\.shp"):
        SicarArchive(folder).property(CODE)


def test_archives_that_unpack_to_too_much_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(archive, "MAX_EXTRACTED_BYTES", 10)
    big = tmp_path / "big.zip"
    with zipfile.ZipFile(big, "w") as bundle:
        bundle.writestr("a.shp", b"x" * 100)
    with pytest.raises(DataSourceError, match="unpacks to too much data"):
        SicarArchive(big).property(CODE)


def test_features_without_a_usable_geometry_are_skipped(tmp_path: Path) -> None:
    folder = tmp_path / "lines"
    path = shapefile(
        folder,
        "Area_do_Imovel",
        [{"recibo": CODE, "tema": "Área do Imóvel", "geometry": box(-44, -18, -43.9, -17.9)}],
    )
    meta, fields, geometries = archive._read_layer(path)
    assert meta["fields"].tolist() == ["recibo", "tema"]
    broken = [None, b"\x00\x01", *geometries]

    def fake(_: Path) -> tuple[dict[str, Any], list[list[Any]], Any]:
        return meta, [values * 3 for values in fields], broken

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(archive, "_read_layer", fake)
        found = list(archive._features(path))
    assert len(found) == 1


def test_numpy_values_become_python_values() -> None:
    value = archive._plain(np.float64(1.5))
    assert value == 1.5
    assert type(value) is float
    assert archive._plain("text") == "text"


def test_nested_zips_are_unpacked_into_their_own_folders(tmp_path: Path) -> None:
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as bundle:
        bundle.writestr("Area_do_Imovel.shp", b"shp")
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as bundle:
        bundle.writestr("Area_do_Imovel.zip", inner.getvalue())
        bundle.writestr("notes/readme.txt", b"hello")
    archive._unpack(outer.getvalue(), tmp_path, [1000])
    assert (tmp_path / "000_Area_do_Imovel" / "Area_do_Imovel.shp").read_bytes() == b"shp"
    assert (tmp_path / "readme.txt").read_bytes() == b"hello"
