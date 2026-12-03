"""KML and KMZ export of areas of interest, for Google Earth and field apps.

KML coordinates are always longitude/latitude on WGS 84 (OGC KML 2.2,
section 6.2), so AOIs are reprojected to EPSG:4326 on the way out; from
SIRGAS 2000 that shift is below a meter. Outer rings are written
counter-clockwise and holes clockwise, as the specification asks.

Each placemark carries the same attributes as the vector exports
(:func:`geosuite.reporting.exporters.aoi_attributes`) as ``ExtendedData``,
and a style that draws the outline only, so imagery stays visible.
A KMZ is the same document zipped as ``doc.kml``.
"""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Final
from xml.etree import ElementTree as ET

from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient

from geosuite.domain.aoi import AOI
from geosuite.exceptions import ExportError
from geosuite.log import get_logger
from geosuite.reporting.exporters import aoi_attributes

log = get_logger(__name__)

KML_NAMESPACE: Final = "http://www.opengis.net/kml/2.2"
KML_CRS: Final = "EPSG:4326"
COORDINATE_DECIMALS: Final = 7
"""About one centimeter; more digits only grow the file."""
STYLE_ID: Final = "aoi"
OUTLINE_COLOR: Final = "ff1e27d4"
"""KML colors are aabbggrr: opaque red (#d4271e)."""


def _ring_text(coordinates: Sequence[tuple[float, ...]]) -> str:
    return " ".join(
        f"{x:.{COORDINATE_DECIMALS}f},{y:.{COORDINATE_DECIMALS}f}" for x, y, *_ in coordinates
    )


def _polygon(parent: ET.Element, polygon: Polygon) -> None:
    oriented = orient(polygon, sign=1.0)
    element = ET.SubElement(parent, "Polygon")
    ET.SubElement(element, "tessellate").text = "1"
    rings = [("outerBoundaryIs", oriented.exterior)]
    rings += [("innerBoundaryIs", ring) for ring in oriented.interiors]
    for tag, ring in rings:
        boundary = ET.SubElement(element, tag)
        linear = ET.SubElement(boundary, "LinearRing")
        ET.SubElement(linear, "coordinates").text = _ring_text(list(ring.coords))


def _placemark(document: ET.Element, aoi: AOI) -> None:
    geographic = aoi.to_crs(KML_CRS)
    placemark = ET.SubElement(document, "Placemark")
    ET.SubElement(placemark, "name").text = aoi.unit.label
    ET.SubElement(placemark, "styleUrl").text = f"#{STYLE_ID}"
    extended = ET.SubElement(placemark, "ExtendedData")
    for key, value in aoi_attributes(aoi).items():
        data = ET.SubElement(extended, "Data", name=key)
        ET.SubElement(data, "value").text = str(value)
    geometry = geographic.geometry
    polygons = list(geometry.geoms) if isinstance(geometry, MultiPolygon) else [geometry]
    if len(polygons) == 1:
        _polygon(placemark, polygons[0])
    else:
        multi = ET.SubElement(placemark, "MultiGeometry")
        for polygon in polygons:
            _polygon(multi, polygon)


def kml_document(aois: Sequence[AOI], name: str | None = None) -> bytes:
    """Build a KML 2.2 document with one placemark per AOI.

    Args:
        aois: Areas of interest, in any CRS.
        name: Document name shown in Google Earth (the first label by default).

    Returns:
        UTF-8 encoded XML, with declaration.

    Raises:
        ExportError: If no AOI is given.
    """
    if not aois:
        raise ExportError("Nothing to write: no area of interest was given")
    root = ET.Element("kml", xmlns=KML_NAMESPACE)
    document = ET.SubElement(root, "Document")
    ET.SubElement(document, "name").text = name or aois[0].unit.label
    style = ET.SubElement(document, "Style", id=STYLE_ID)
    line = ET.SubElement(style, "LineStyle")
    ET.SubElement(line, "color").text = OUTLINE_COLOR
    ET.SubElement(line, "width").text = "2.5"
    poly = ET.SubElement(style, "PolyStyle")
    ET.SubElement(poly, "fill").text = "0"
    for aoi in aois:
        _placemark(document, aoi)
    ET.indent(root, space="  ")
    payload: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return payload


def write_kml(aois: Sequence[AOI], path: Path) -> Path:
    """Write AOIs to a ``.kml`` file, replacing it if it exists.

    Raises:
        ExportError: If no AOI is given or the file cannot be written.
    """
    payload = kml_document(aois)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    except OSError as exc:
        raise ExportError(f"Could not write {path}: {type(exc).__name__}: {exc}") from exc
    log.debug("Wrote %d placemark(s) to %s", len(aois), path)
    return path


def write_kmz(aois: Sequence[AOI], path: Path) -> Path:
    """Write AOIs to a ``.kmz`` file (a zip holding ``doc.kml``), replacing it if it exists.

    Raises:
        ExportError: If no AOI is given or the file cannot be written.
    """
    payload = kml_document(aois)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("doc.kml", payload)
    except OSError as exc:
        raise ExportError(f"Could not write {path}: {type(exc).__name__}: {exc}") from exc
    log.debug("Wrote %d placemark(s) to %s", len(aois), path)
    return path
