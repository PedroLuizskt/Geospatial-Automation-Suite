from __future__ import annotations

import itertools
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import defusedxml.ElementTree as SafeET
import pytest
from shapely.geometry import MultiPolygon, Polygon, box

from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, Municipality
from geosuite.exceptions import ExportError
from geosuite.reporting.kml import KML_NAMESPACE, kml_document, write_kml, write_kmz

NS = {"k": KML_NAMESPACE}
PROVENANCE = Provenance(
    source="IBGE - API de Malhas v3",
    dataset="Malha municipal",
    uri="https://servicodados.ibge.gov.br/api/v3/malhas/municipios/3136702",
    accessed_at=datetime(2026, 12, 2, 18, 0, tzinfo=UTC),
)
JUIZ_DE_FORA = AOI(
    unit=Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG),
    geometry=Polygon(
        box(-43.6, -21.9, -43.2, -21.6).exterior, [box(-43.45, -21.8, -43.35, -21.7).exterior]
    ),
    provenance=PROVENANCE,
)


def node(parent: Any, path: str) -> Any:
    found = parent.find(path, NS)
    assert found is not None, path
    return found


def text_of(parent: Any, path: str) -> str:
    value = node(parent, path).text
    assert isinstance(value, str), path
    return value


def coordinates(text: str) -> list[tuple[float, float]]:
    return [(float(x), float(y)) for x, y in (pair.split(",") for pair in text.split())]


def signed_area(points: list[tuple[float, float]]) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in itertools.pairwise(points))


def extended_data(element: Any) -> dict[str, str | None]:
    return {
        item.get("name"): node(item, "k:value").text
        for item in element.iter(f"{{{KML_NAMESPACE}}}Data")
    }


def test_placemark_with_attributes_and_oriented_rings() -> None:
    root = SafeET.fromstring(kml_document([JUIZ_DE_FORA]))
    assert text_of(root, "k:Document/k:name") == "Juiz de Fora/MG"
    placemark = node(root, "k:Document/k:Placemark")
    assert text_of(placemark, "k:name") == "Juiz de Fora/MG"
    data = {
        item.get("name"): item.find("k:value", NS).text
        for item in placemark.iter(f"{{{KML_NAMESPACE}}}Data")
    }
    assert data["code"] == "3136702"
    assert data["uf"] == "MG"
    outer_points = coordinates(
        text_of(placemark, "k:Polygon/k:outerBoundaryIs/k:LinearRing/k:coordinates")
    )
    inner_points = coordinates(
        text_of(placemark, "k:Polygon/k:innerBoundaryIs/k:LinearRing/k:coordinates")
    )
    assert signed_area(outer_points) > 0  # counter-clockwise
    assert signed_area(inner_points) < 0  # clockwise
    assert outer_points[0] == outer_points[-1]
    assert min(x for x, _ in outer_points) == pytest.approx(-43.6)


def test_projected_input_is_written_in_longitude_latitude() -> None:
    projected = JUIZ_DE_FORA.to_crs("EPSG:31983")
    root = SafeET.fromstring(kml_document([projected], name="JF"))
    assert text_of(root, "k:Document/k:name") == "JF"
    xs = [
        x for x, _ in coordinates(text_of(root, ".//k:outerBoundaryIs/k:LinearRing/k:coordinates"))
    ]
    assert min(xs) == pytest.approx(-43.6, abs=1e-6)


def test_multipolygon_becomes_a_multigeometry() -> None:
    area = AOI(
        unit=CustomArea(name="Duas glebas"),
        geometry=MultiPolygon([box(-44, -20, -43.9, -19.9), box(-43, -20, -42.9, -19.9)]),
    )
    root = SafeET.fromstring(kml_document([area]))
    polygons = root.findall(".//k:MultiGeometry/k:Polygon", NS)
    assert len(polygons) == 2
    assert extended_data(root)["source"] in {None, ""}


def test_needs_an_area() -> None:
    with pytest.raises(ExportError, match="no area of interest"):
        kml_document([])


def test_kml_and_kmz_files(tmp_path: Path) -> None:
    kml = write_kml([JUIZ_DE_FORA], tmp_path / "out" / "jf.kml")
    kmz = write_kmz([JUIZ_DE_FORA], tmp_path / "out" / "jf.kmz")
    assert kml.read_bytes().startswith(b"<?xml")
    with zipfile.ZipFile(kmz) as archive:
        assert archive.namelist() == ["doc.kml"]
        assert archive.read("doc.kml") == kml.read_bytes()


@pytest.mark.parametrize("writer", [write_kml, write_kmz])
def test_unwritable_folder(tmp_path: Path, writer: object) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(ExportError, match="Could not write"):
        writer([JUIZ_DE_FORA], blocker / "jf.kml")  # type: ignore[operator]


def test_polygon_type_is_kept() -> None:
    assert isinstance(JUIZ_DE_FORA.geometry, Polygon)
