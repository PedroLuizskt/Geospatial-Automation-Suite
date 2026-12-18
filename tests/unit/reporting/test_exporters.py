from __future__ import annotations

import zipfile
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import pyogrio
import pytest
import shapely
from shapely.geometry import box

from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, MacroRegion, Municipality, Region
from geosuite.exceptions import ExportError
from geosuite.reporting.exporters import (
    VECTOR_DRIVERS,
    FeatureTable,
    aoi_attributes,
    vector_driver,
    write_aois,
    write_feature_tables,
)

PROVENANCE = Provenance(
    source="IBGE - API de Malhas v3",
    dataset="Malha municipal",
    version="qualidade maxima",
    uri="https://servicodados.ibge.gov.br/api/v3/malhas/municipios/3136702",
    accessed_at=datetime(2026, 12, 2, 14, 0, tzinfo=UTC),
)


@pytest.fixture
def juiz_de_fora() -> AOI:
    return AOI(
        unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
        geometry=box(-43.6, -21.9, -43.2, -21.6),
        provenance=PROVENANCE,
    )


@pytest.mark.parametrize(
    ("name", "driver"),
    [
        ("jf.gpkg", "GPKG"),
        ("JF.GPKG", "GPKG"),
        ("jf.geojson", "GeoJSON"),
        ("jf.json", "GeoJSON"),
        ("jf.fgb", "FlatGeobuf"),
        ("jf.shp", "ESRI Shapefile"),
        ("jf.kml", "KML"),
        ("JF.KMZ", "KMZ"),
    ],
)
def test_driver_follows_the_extension(name: str, driver: str) -> None:
    assert vector_driver(Path(name)) == driver


@pytest.mark.parametrize("name", ["jf.gpx", "jf", "jf.csv"])
def test_unsupported_extension_lists_the_supported_ones(name: str) -> None:
    supported = r"use one of \.fgb, \.geojson, \.gpkg, \.json, \.kml, \.kmz, \.shp"
    with pytest.raises(ExportError, match=supported):
        vector_driver(Path(name))


def test_attributes_describe_unit_area_and_source(juiz_de_fora: AOI) -> None:
    attributes = aoi_attributes(juiz_de_fora)
    assert attributes["kind"] == "municipality"
    assert attributes["code"] == "3136702"
    assert attributes["name"] == "Juiz de Fora"
    assert attributes["uf"] == "MG"
    assert attributes["label"] == "Juiz de Fora/MG"
    assert attributes["area_ha"] == pytest.approx(juiz_de_fora.area_ha(), abs=1e-4)
    assert attributes["source"].startswith("IBGE - API de Malhas v3, Malha municipal")
    assert attributes["accessed"] == "2026-12-02"
    assert all(len(name) <= 10 for name in attributes)


def test_attributes_without_state_or_provenance() -> None:
    aoi = AOI(unit=Region(region=MacroRegion.SUL), geometry=box(-57, -33, -48, -22))
    attributes = aoi_attributes(aoi)
    assert (attributes["uf"], attributes["source"], attributes["accessed"]) == ("", "", "")


@pytest.mark.parametrize("suffix", sorted(set(VECTOR_DRIVERS) - {".json", ".kml", ".kmz"}))
def test_round_trip_in_every_gdal_format(juiz_de_fora: AOI, tmp_path: Path, suffix: str) -> None:
    path = write_aois([juiz_de_fora], tmp_path / "out" / f"jf{suffix}")
    frame = gpd.read_file(path)
    assert len(frame) == 1
    assert frame.crs.to_epsg() == 4674
    row = frame.iloc[0]
    assert row["code"] == "3136702"
    assert row["label"] == "Juiz de Fora/MG"
    assert row["area_ha"] == pytest.approx(juiz_de_fora.area_ha(), rel=1e-9)
    written = shapely.normalize(frame.geometry.iloc[0])  # Shapefile reverses ring orientation
    assert shapely.equals_exact(written, shapely.normalize(juiz_de_fora.geometry), tolerance=1e-9)


@pytest.mark.parametrize("suffix", [".kml", ".kmz"])
def test_kml_and_kmz_are_written_by_geosuite_in_longitude_latitude(
    juiz_de_fora: AOI, tmp_path: Path, suffix: str
) -> None:
    projected = juiz_de_fora.to_crs("EPSG:31983")  # mixed CRSs are fine: KML is always lon/lat
    path = write_aois([juiz_de_fora, projected], tmp_path / f"jf{suffix}")
    if suffix == ".kmz":
        with zipfile.ZipFile(path) as archive:
            document = archive.read("doc.kml")
    else:
        document = path.read_bytes()
    assert document.count(b"<Placemark>") == 2
    assert b"-43.6000000,-21.9000000" in document


def test_geopackage_layer_is_named_after_the_unit(juiz_de_fora: AOI, tmp_path: Path) -> None:
    import pyogrio  # noqa: PLC0415

    path = write_aois([juiz_de_fora], tmp_path / "jf.gpkg")
    assert [name for name, _ in pyogrio.list_layers(path)] == ["mg-3136702-juiz-de-fora"]


def test_existing_files_are_replaced_not_appended(juiz_de_fora: AOI, tmp_path: Path) -> None:
    other = AOI(unit=CustomArea(name="Talhão 1"), geometry=box(0, 0, 1, 1))
    for suffix in (".gpkg", ".shp"):
        path = tmp_path / f"area{suffix}"
        write_aois([juiz_de_fora], path)
        write_aois([other], path)
        frame = gpd.read_file(path)
        assert list(frame["label"]) == ["Talhão 1"]


def test_several_aois_in_one_file(juiz_de_fora: AOI, tmp_path: Path) -> None:
    other = AOI(unit=CustomArea(name="Talhão 1"), geometry=box(-43.5, -21.8, -43.4, -21.7))
    frame = gpd.read_file(write_aois([juiz_de_fora, other], tmp_path / "both.geojson"))
    assert list(frame["kind"]) == ["municipality", "custom"]


def test_nothing_to_write(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="no area of interest"):
        write_aois([], tmp_path / "empty.gpkg")


def test_mixed_crs_are_refused(juiz_de_fora: AOI, tmp_path: Path) -> None:
    projected = juiz_de_fora.to_crs("EPSG:31983")
    with pytest.raises(ExportError, match="different CRSs"):
        write_aois([juiz_de_fora, projected], tmp_path / "mixed.gpkg")


def test_write_failures_become_export_errors(juiz_de_fora: AOI, tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"):
        write_aois([juiz_de_fora], blocker / "jf.gpkg")


# --- layers of a vector theme report ------------------------------------------------------


def classes_table() -> FeatureTable:
    return FeatureTable(
        name="classes",
        rows=(
            {"class_id": 1, "class_name": "Latossolo"},
            {"class_id": 2, "class_name": "Argissolo"},
        ),
        geometries=(box(-43.6, -21.9, -43.4, -21.7), shapely.MultiPolygon([box(0, 0, 1, 1)])),
    )


def test_feature_tables_become_layers_of_one_geopackage(tmp_path: Path) -> None:
    springs = FeatureTable("springs", ({"spring": 1},), (shapely.Point(-43.5, -21.8),))
    empty = FeatureTable("stretches", (), ())
    path = write_feature_tables(
        [classes_table(), empty, springs], tmp_path / "out" / "jf.gpkg", "EPSG:4674"
    )
    assert {name for name, _ in pyogrio.list_layers(path)} == {"classes", "springs"}
    frame = gpd.read_file(path, layer="classes")
    assert list(frame["class_name"]) == ["Latossolo", "Argissolo"]
    assert frame.crs.to_epsg() == 4674
    again = write_feature_tables([springs], path, "EPSG:4674")
    assert [name for name, _ in pyogrio.list_layers(again)] == ["springs"]


def test_feature_tables_are_checked(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="'classes' has 1 row\\(s\\) and 0 geometries"):
        FeatureTable("classes", ({"class_id": 1},), ())
    with pytest.raises(ExportError, match=r"go to a \.gpkg file"):
        write_feature_tables([classes_table()], tmp_path / "jf.shp", "EPSG:4674")
    with pytest.raises(ExportError, match="every layer is empty"):
        write_feature_tables([FeatureTable("classes", (), ())], tmp_path / "jf.gpkg", "EPSG:4674")
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"):
        write_feature_tables([classes_table()], blocker / "jf.gpkg", "EPSG:4674")
