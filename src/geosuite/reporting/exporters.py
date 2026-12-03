"""Vector export of areas of interest: GeoPackage, GeoJSON, FlatGeobuf, Shapefile, KML or KMZ.

The format follows the file extension. Every file gets one feature per AOI with
the same attribute table, short enough for the 10-character Shapefile limit:

========  ==========================================================
kind      ``region``, ``state``, ``municipality``, ``custom``...
code      IBGE code (or the slug for custom areas)
name      Official name
uf        State acronym, empty for regions and national areas
label     Display label, e.g. ``Juiz de Fora/MG``
area_ha   Geodesic area in hectares (GRS80 ellipsoid)
source    One-line citation of the boundary
accessed  Date the boundary was downloaded (ISO 8601)
========  ==========================================================

GeoPandas and GDAL are imported only when a file is written, so commands that
never export do not pay their start-up time. KML and KMZ are written by
:mod:`geosuite.reporting.kml` without GDAL, whose KMZ support depends on how it
was built.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from geosuite.domain.aoi import AOI
from geosuite.exceptions import ExportError
from geosuite.log import get_logger

log = get_logger(__name__)

VECTOR_DRIVERS: Final[dict[str, str]] = {
    ".gpkg": "GPKG",
    ".geojson": "GeoJSON",
    ".json": "GeoJSON",
    ".fgb": "FlatGeobuf",
    ".shp": "ESRI Shapefile",
    ".kml": "KML",
    ".kmz": "KMZ",
}
"""Supported extensions and the driver that writes each one (GDAL, or geosuite for KML/KMZ)."""

KML_DRIVERS: Final = frozenset({"KML", "KMZ"})

AREA_DECIMALS: Final = 4


def vector_driver(path: Path) -> str:
    """Return the GDAL driver for ``path`` from its extension.

    Raises:
        ExportError: If the extension is not one of :data:`VECTOR_DRIVERS`.
    """
    try:
        return VECTOR_DRIVERS[path.suffix.lower()]
    except KeyError:
        supported = ", ".join(sorted(VECTOR_DRIVERS))
        raise ExportError(
            f"Cannot write {path.name!r}: unsupported extension {path.suffix or '(none)'}; "
            f"use one of {supported}"
        ) from None


def aoi_attributes(aoi: AOI) -> dict[str, Any]:
    """Return the attribute row written for ``aoi`` (see the module docstring)."""
    unit = aoi.unit
    provenance = aoi.provenance
    return {
        "kind": unit.kind,
        "code": unit.code,
        "name": unit.name,
        "uf": unit.uf.value if unit.uf is not None else "",
        "label": unit.label,
        "area_ha": round(aoi.area_ha(), AREA_DECIMALS),
        "source": provenance.citation() if provenance is not None else "",
        "accessed": provenance.accessed_at.date().isoformat() if provenance is not None else "",
    }


def write_aois(aois: Sequence[AOI], path: Path) -> Path:
    """Write one feature per AOI to a vector file, replacing it if it exists.

    All AOIs must share a CRS; the file is written in that CRS, except KML and
    KMZ, which are always longitude/latitude on WGS 84. In a GeoPackage the
    layer is named after the first AOI (e.g. ``mg-3136702-juiz-de-fora``).

    Args:
        aois: Areas of interest to write, at least one.
        path: Output file; the extension selects the format.

    Returns:
        The path written.

    Raises:
        ExportError: For an unsupported extension, mixed CRSs, or a write failure
            (missing folder permissions, file locked by another program...).
    """
    if not aois:
        raise ExportError("Nothing to write: no area of interest was given")
    driver = vector_driver(path)
    if driver in KML_DRIVERS:
        from geosuite.reporting import kml  # noqa: PLC0415 - kml imports this module

        return kml.write_kmz(aois, path) if driver == "KMZ" else kml.write_kml(aois, path)
    crs_values = {aoi.crs for aoi in aois}
    if len(crs_values) > 1:
        raise ExportError(f"Cannot write AOIs in different CRSs to one file: {sorted(crs_values)}")

    import geopandas as gpd  # noqa: PLC0415 - heavy import, only when exporting

    frame = gpd.GeoDataFrame(
        [aoi_attributes(aoi) for aoi in aois],
        geometry=[aoi.geometry for aoi in aois],
        crs=aois[0].crs,
    )
    options: dict[str, Any] = {"driver": driver, "engine": "pyogrio"}
    if driver == "GPKG":
        options["layer"] = aois[0].unit.slug
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _remove_existing(path, driver)
        frame.to_file(path, **options)
    except Exception as exc:  # pyogrio raises its own DataSourceError, OSError...
        raise ExportError(f"Could not write {path}: {type(exc).__name__}: {exc}") from exc
    log.debug("Wrote %d feature(s) to %s (%s)", len(aois), path, driver)
    return path


def _remove_existing(path: Path, driver: str) -> None:
    """Delete an existing output (and Shapefile sidecars) so the file holds only this run."""
    if driver == "ESRI Shapefile":
        for sidecar in path.parent.glob(f"{path.stem}.*"):
            if sidecar.suffix.lower() in {".shp", ".shx", ".dbf", ".prj", ".cpg", ".qix"}:
                sidecar.unlink()
    else:
        path.unlink(missing_ok=True)
