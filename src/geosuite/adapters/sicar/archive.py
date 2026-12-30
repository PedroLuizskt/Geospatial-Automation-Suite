"""The perimeter and the themes of one CAR property from the zip of the public consultation portal.

A person downloads ``<CAR code>_Feições.zip`` from the portal (the download is
behind a captcha, which this code never touches, ADR 0001). The zip holds
one zip per group of themes (``Area_do_Imovel.zip``, ``Cobertura_do_Solo.zip``,
``Reserva_Legal.zip``, ``Area_de_Preservacao_Permanente.zip``...), each with a
shapefile in SIRGAS 2000 whose features name their theme in ``tema``, declare
their area in ``area`` and the CAR code in ``recibo``.

:class:`SicarArchive` reads that zip, a zip of the shapefiles themselves or the
folder they were unzipped into (as v1 used them). The ``.dbf`` files are UTF-8
without a ``.cpg``; GDAL would read them as ISO-8859-1 and garble every accent,
so they are read as UTF-8 first and as ISO-8859-1 only if that fails.
"""

from __future__ import annotations

import io
import tempfile
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path, PurePosixPath
from typing import Any, Final

import numpy as np
import shapely
from pyogrio import raw
from pyogrio.errors import DataSourceError as OgrDataSourceError
from shapely.errors import ShapelyError

from geosuite.adapters.sicar.records import CRS, SICAR_PUBLISHER
from geosuite.core.geometry import Polygonal, to_polygonal, transform_geometry
from geosuite.core.text import match_key
from geosuite.domain.car import (
    CarKind,
    CarProperty,
    CarRead,
    CarSource,
    CarStatus,
    CarThemeFeature,
    CarThemes,
    car_unit,
    clean_text,
    is_perimeter,
    parse_date,
    parse_number,
    theme_group,
)
from geosuite.domain.provenance import Provenance
from geosuite.exceptions import AOINotFoundError, DataSourceError, GeometryError
from geosuite.log import get_logger

log = get_logger(__name__)

DATASET: Final = "Feições do imóvel (arquivo da consulta pública)"
MAX_EXTRACTED_BYTES: Final = 512 * 1024 * 1024
"""Refuse archives that unpack to more than this (the zip of a property is kilobytes)."""
PERIMETER_LAYER: Final = "area do imovel"


@dataclass(frozen=True, slots=True)
class ArchiveFeature:
    """One feature of a shapefile of the archive: its layer, attributes and geometry."""

    layer: str
    properties: dict[str, Any]
    geometry: Polygonal


def _plain(value: Any) -> Any:
    """NumPy scalars (numbers of the ``.dbf``) as Python values."""
    return value.item() if isinstance(value, np.generic) else value


def _unpack(data: bytes, folder: Path, budget: list[int]) -> None:
    """Write the members of a zip into ``folder``, unpacking nested zips into subfolders."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for number, member in enumerate(archive.infolist()):
            name = PurePosixPath(member.filename).name
            if member.is_dir() or not name:
                continue
            budget[0] -= member.file_size
            if budget[0] < 0:
                raise DataSourceError(f"{folder.name}: the archive unpacks to too much data")
            content = archive.read(member)
            if name.lower().endswith(".zip"):
                inner = folder / f"{number:03d}_{Path(name).stem}"
                inner.mkdir()
                _unpack(content, inner, budget)
            else:
                (folder / name).write_bytes(content)


def _read_layer(path: Path) -> tuple[dict[str, Any], list[list[Any]], Any]:
    """Attributes and WKB geometries of a shapefile, its text read as UTF-8 or ISO-8859-1."""
    try:
        meta, _, geometries, fields = raw.read(str(path), encoding="UTF-8", datetime_as_string=True)
    except UnicodeDecodeError:
        meta, _, geometries, fields = raw.read(
            str(path), encoding="ISO-8859-1", datetime_as_string=True
        )
    return meta, [list(values) for values in fields], geometries


def _features(path: Path) -> Iterator[ArchiveFeature]:
    meta, fields, geometries = _read_layer(path)
    names = [str(name) for name in meta["fields"]]
    crs = meta.get("crs") or CRS
    for index, wkb in enumerate(geometries):
        if wkb is None:
            continue
        try:
            geometry = shapely.from_wkb(wkb)
            if crs != CRS:
                geometry = transform_geometry(geometry, crs, CRS)
            polygon = to_polygonal(geometry)
        except (ShapelyError, GeometryError):
            continue
        properties = {
            name: _plain(values[index]) for name, values in zip(names, fields, strict=True)
        }
        yield ArchiveFeature(path.stem, properties, polygon)


def _when(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


class SicarArchive:
    """:class:`~geosuite.ports.CarPropertySource` and :class:`~geosuite.ports.CarThemeSource`."""

    def __init__(self, path: Path) -> None:
        """Read nothing yet; the archive is unpacked on first use.

        Args:
            path: The zip from the portal, a zip of shapefiles or a folder of them.
        """
        self.path = path

    @cached_property
    def features(self) -> tuple[ArchiveFeature, ...]:
        """Every polygon of every shapefile in the archive.

        Raises:
            DataSourceError: If the path is missing, is not a zip or holds no shapefile.
        """
        if self.path.is_dir():
            return self._read_folder(self.path)
        try:
            data = self.path.read_bytes()
        except OSError as exc:
            raise DataSourceError(f"Cannot read the CAR archive {self.path}: {exc}") from exc
        with tempfile.TemporaryDirectory(prefix="geosuite-car-") as folder:
            try:
                _unpack(data, Path(folder), [MAX_EXTRACTED_BYTES])
            except zipfile.BadZipFile as exc:
                raise DataSourceError(f"{self.path.name} is not a zip archive: {exc}") from exc
            return self._read_folder(Path(folder))

    def _read_folder(self, folder: Path) -> tuple[ArchiveFeature, ...]:
        shapefiles = sorted(folder.rglob("*.shp"), key=lambda item: item.stem.lower())
        if not shapefiles:
            raise DataSourceError(f"{self.path.name}: no shapefile in the CAR archive")
        found: list[ArchiveFeature] = []
        for shapefile in shapefiles:
            try:
                found += _features(shapefile)
            except OgrDataSourceError as exc:
                raise DataSourceError(
                    f"{self.path.name}: cannot read {shapefile.name}: {exc}"
                ) from exc
        log.info(
            "%s: %d polygon(s) in %d shapefile(s)", self.path.name, len(found), len(shapefiles)
        )
        return tuple(found)

    @cached_property
    def code(self) -> str:
        """The CAR code of the property (``recibo`` of its perimeter).

        Raises:
            DataSourceError: If the archive has no perimeter of a property.
        """
        return self.perimeter.properties.get("recibo") or ""

    @cached_property
    def perimeter(self) -> ArchiveFeature:
        """The feature of the perimeter: theme ``"Área do Imóvel"``, else the layer of that name."""
        candidates = [
            item for item in self.features if is_perimeter(str(item.properties.get("tema") or ""))
        ]
        if not candidates:
            candidates = [
                item
                for item in self.features
                if match_key(item.layer) == PERIMETER_LAYER and not item.properties.get("tema")
            ]
        if not candidates:
            raise DataSourceError(
                f"{self.path.name}: no perimeter of a property (theme 'Área do Imóvel')"
            )
        return candidates[0]

    def _check(self, code: str) -> str:
        unit = car_unit(code)
        found = str(self.code).strip().upper()
        if found != unit.car_code:
            raise AOINotFoundError(
                f"{self.path.name} holds the property {found or '(no code)'}, not {unit.car_code}"
            )
        return unit.car_code

    def _provenance(self) -> Provenance:
        return Provenance(
            source=SICAR_PUBLISHER,
            dataset=DATASET,
            uri=self.path.name,
            accessed_at=_when(self.path),
        )

    def property(self, code: str) -> CarRead:
        """The perimeter of the property in the archive.

        Raises:
            AOINotFoundError: If ``code`` is invalid or not the property of the archive.
            DataSourceError: If the archive cannot be read.
        """
        checked = self._check(code)
        attributes = self.perimeter.properties
        record = CarProperty(
            code=checked,
            geometry=self.perimeter.geometry,
            status=CarStatus.parse(attributes.get("status")),
            kind=CarKind.parse(attributes.get("tipo")),
            area_ha=parse_number(attributes.get("area")),
            fiscal_modules=parse_number(attributes.get("modfiscais")),
            municipality=clean_text(attributes.get("municipio")),
            municipality_code=checked[3:10],
            created_on=parse_date(attributes.get("inscricao")),
        )
        return CarRead(
            properties=(record,), provenance=self._provenance(), source=CarSource.ARCHIVE
        )

    def themes(self, code: str) -> CarThemes:
        """Every declared theme of the property in the archive, derived themes left out.

        Raises:
            AOINotFoundError: If ``code`` is invalid or not the property of the archive.
            DataSourceError: If the archive cannot be read.
        """
        checked = self._check(code)
        found: list[CarThemeFeature] = []
        unnamed = 0
        for item in self.features:
            name = clean_text(item.properties.get("tema"))
            if name is None:
                if item is not self.perimeter:
                    unnamed += 1
                continue
            group = theme_group(name)
            if group is not None:
                found.append(
                    CarThemeFeature(
                        name=name,
                        group=group,
                        geometry=item.geometry,
                        declared_ha=parse_number(item.properties.get("area")),
                    )
                )
        if unnamed:
            log.warning("%s: %d polygon(s) without a theme name left out", self.path.name, unnamed)
        return CarThemes(
            code=checked,
            features=tuple(found),
            provenance=self._provenance(),
            source=CarSource.ARCHIVE,
        )
