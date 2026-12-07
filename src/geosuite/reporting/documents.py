"""Write finished figures and summaries: multi-page PDF, PNG, JSON and CSV.

Files are written to a temporary name next to the target and then renamed, so
an interrupted run (or a PDF open in a viewer on Windows) never leaves a
half-written file under the final name. Every failure becomes an
:class:`~geosuite.exceptions.ExportError` naming the file.

Pages keep their exact paper size: nothing here crops to the drawn content
(``bbox_inches="tight"``), which would change the printed scale. PDF text uses
embedded TrueType fonts (``pdf.fonttype`` 42), so it stays selectable and
editable in Inkscape, Illustrator or QGIS layouts.

PDFs are compacted after matplotlib writes them (:func:`compact_pdf`): an image
repeated on several pages is stored once and satellite basemaps are stored as
JPEG, so a five-year land cover report is a few megabytes instead of seventy.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import secrets
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Final

import pikepdf
from matplotlib import rc_context
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from pydantic import BaseModel

from geosuite.exceptions import ExportError
from geosuite.log import get_logger

log = get_logger(__name__)

PDF_DPI: Final = 300
"""Resolution of raster content (basemap tiles) inside PDFs."""
PNG_DPI: Final = 200
PDF_METADATA_KEYS: Final = frozenset({"Title", "Author", "Subject", "Keywords", "Creator"})
PHOTO_JPEG_QUALITY: Final = 85
"""JPEG quality of photographic images in PDFs: no visible change at print resolution."""
MIN_PHOTO_PIXELS: Final = 1_000_000
"""Smaller opaque images (logos, small charts) stay lossless."""
PHOTO_BITS: Final = 8
MEGABYTE: Final = 1_000_000
_NOT_HASHED: Final = frozenset({"/Length", "/SMask"})


@contextmanager
def _atomic_path(path: Path) -> Iterator[Path]:
    """Yield a fresh temporary path beside ``path``; move it into place if the block succeeds.

    The temporary file is created by the writer itself, so the final file gets
    the usual permissions (``tempfile.mkstemp`` would leave it readable by its
    owner only on Linux and macOS).
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ExportError(f"Could not write {path}: {type(exc).__name__}: {exc}") from exc
    temporary = path.with_name(f".{path.stem}-{secrets.token_hex(6)}{path.suffix}")
    try:
        yield temporary
        temporary.replace(path)
    except Exception as exc:  # matplotlib, PIL and the OS raise many types
        raise ExportError(f"Could not write {path}: {type(exc).__name__}: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _write(path: Path, writer: Callable[[Path], None], kind: str) -> Path:
    with _atomic_path(path) as temporary:
        writer(temporary)
    log.debug("Wrote %s %s", kind, path)
    return path


def pdf_metadata(
    title: str, *, author: str | None = None, subject: str | None = None, creator: str
) -> dict[str, Any]:
    """Build the PDF information dictionary, leaving out empty entries.

    Example:
        >>> pdf_metadata("Mapa de localização", creator="geosuite 0.4.0")
        {'Title': 'Mapa de localização', 'Creator': 'geosuite 0.4.0'}
    """
    entries = {"Title": title, "Author": author, "Subject": subject, "Creator": creator}
    return {key: value for key, value in entries.items() if value}


@dataclass(frozen=True, slots=True)
class CompactedPdf:
    """What :func:`compact_pdf` did to a file.

    Attributes:
        size_before: Bytes before compaction.
        size_after: Bytes after compaction.
        shared: Image references that now point to an identical image on another page.
        photos: Images re-encoded as JPEG.
    """

    size_before: int
    size_after: int
    shared: int
    photos: int

    def describe(self) -> str:
        """One line for the log, sizes in megabytes.

        Example:
            >>> CompactedPdf(70_400_000, 3_800_000, 4, 1).describe()
            '70.4 MB -> 3.8 MB (4 repeated image(s) shared, 1 photo(s) as JPEG)'
        """
        return (
            f"{self.size_before / MEGABYTE:.1f} MB -> {self.size_after / MEGABYTE:.1f} MB "
            f"({self.shared} repeated image(s) shared, {self.photos} photo(s) as JPEG)"
        )


def _image_key(image: pikepdf.Stream) -> str:
    """Digest of an image: its encoded bytes, its dictionary and its transparency mask."""
    digest = hashlib.sha256(image.read_raw_bytes())
    for key in sorted(map(str, image.keys())):  # a pikepdf stream is not iterable
        if key not in _NOT_HASHED:
            digest.update(f"{key}={image[key]!r}".encode())
    mask = image.get(pikepdf.Name.SMask)
    if mask is not None:
        digest.update(b"/SMask" + mask.read_raw_bytes())
    return digest.hexdigest()


def _is_photo(image: pikepdf.Stream) -> bool:
    """Large, opaque, 8-bit RGB and losslessly compressed: a basemap photo, not a class map."""
    return (
        image.get(pikepdf.Name.ColorSpace) == pikepdf.Name.DeviceRGB
        and image.get(pikepdf.Name.BitsPerComponent) == PHOTO_BITS
        and image.get(pikepdf.Name.Filter) == pikepdf.Name.FlateDecode
        and pikepdf.Name.SMask not in image
        and pikepdf.Name.Mask not in image
        and int(image.Width) * int(image.Height) >= MIN_PHOTO_PIXELS
    )


def _to_jpeg(image: pikepdf.Stream, quality: int) -> None:
    picture = pikepdf.PdfImage(image).as_pil_image().convert("RGB")
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=quality, optimize=True)
    image.write(buffer.getvalue(), filter=pikepdf.Name.DCTDecode)  # drops /DecodeParms too


def compact_pdf(path: Path, *, quality: int = PHOTO_JPEG_QUALITY) -> CompactedPdf:
    """Shrink a PDF in place: each repeated image once, opaque photos as JPEG.

    Matplotlib embeds every image losslessly and once per page, so a report
    with the same satellite basemap behind five yearly maps carries five copies
    of a 10-megapixel photo. This keeps one copy, as JPEG. Images with
    transparency or a palette (the classified raster, overlays) are kept
    exactly as they are, and vectors and text are not touched.

    Args:
        path: PDF to rewrite.
        quality: JPEG quality of the photos (1-95).

    Returns:
        Sizes and counts, for the log.
    """
    before = path.stat().st_size
    shared = photos = 0
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        kept: dict[str, pikepdf.Stream] = {}
        walked: set[tuple[int, int]] = set()
        for page in pdf.pages:
            resources = page.obj.get(pikepdf.Name.Resources)
            xobjects = resources.get(pikepdf.Name.XObject) if resources is not None else None
            if not isinstance(xobjects, pikepdf.Dictionary):
                continue
            if xobjects.is_indirect:  # matplotlib shares one dictionary between all pages
                if xobjects.objgen in walked:
                    continue
                walked.add(xobjects.objgen)
            for name in list(xobjects.keys()):
                image = xobjects[name]
                if not isinstance(image, pikepdf.Stream):
                    continue
                if image.get(pikepdf.Name.Subtype) != pikepdf.Name.Image:
                    continue
                key = _image_key(image)
                first = kept.setdefault(key, image)
                if first.objgen != image.objgen:
                    xobjects[name] = first
                    shared += 1
                elif _is_photo(image):
                    _to_jpeg(image, quality)
                    photos += 1
        pdf.remove_unreferenced_resources()
        pdf.save(path)
    return CompactedPdf(before, path.stat().st_size, shared, photos)


def write_pdf(
    figures: Sequence[Figure],
    path: Path,
    *,
    metadata: Mapping[str, str] | None = None,
    dpi: int = PDF_DPI,
    compact: bool = True,
) -> Path:
    """Write one page per figure to a PDF, each at the figure's own size.

    Args:
        figures: Pages in order, at least one.
        path: Output ``.pdf`` file, replaced if it exists.
        metadata: Title, Author, Subject, Keywords and Creator entries.
        dpi: Resolution of raster content such as basemap tiles.
        compact: Store repeated images once and photos as JPEG (:func:`compact_pdf`).

    Returns:
        The path written.

    Raises:
        ExportError: If there is no page, a metadata key is unknown or the file
            cannot be written.
    """
    if not figures:
        raise ExportError(f"Nothing to write to {path.name}: no page was given")
    info: dict[str, Any] = dict(metadata or {})
    unknown = set(info) - PDF_METADATA_KEYS
    if unknown:
        raise ExportError(f"Unknown PDF metadata keys: {sorted(unknown)}")
    info.setdefault("CreationDate", datetime.now().astimezone())

    def save(target: Path) -> None:
        with rc_context({"pdf.fonttype": 42}), PdfPages(target, metadata=info) as pdf:
            for figure in figures:
                pdf.savefig(figure, dpi=dpi, facecolor=figure.get_facecolor())
        if compact:
            log.info("Compacted %s: %s", path.name, compact_pdf(target).describe())

    return _write(path, save, f"{len(figures)}-page PDF")


def write_png(figure: Figure, path: Path, *, dpi: int = PNG_DPI) -> Path:
    """Write a figure to a PNG of exactly ``size_in * dpi`` pixels.

    Raises:
        ExportError: If the file cannot be written.
    """

    def save(target: Path) -> None:
        figure.savefig(target, format="png", dpi=dpi, facecolor=figure.get_facecolor())

    return _write(path, save, "PNG")


def write_json(data: BaseModel | Mapping[str, Any], path: Path) -> Path:
    """Write a model or a mapping as indented UTF-8 JSON with a final newline.

    Accented text is kept as is (``"Amazônia"``), not escaped as ASCII.

    Raises:
        ExportError: If the data is not serializable or the file cannot be written.
    """
    try:
        payload = data.model_dump(mode="json") if isinstance(data, BaseModel) else dict(data)
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    except (TypeError, ValueError) as exc:
        raise ExportError(f"Could not serialize {path.name} as JSON: {exc}") from exc

    def save(target: Path) -> None:
        target.write_bytes(text.encode("utf-8"))

    return _write(path, save, "JSON")


def write_csv(header: Sequence[str], rows: Iterable[Sequence[object]], path: Path) -> Path:
    """Write a table as UTF-8 CSV: comma separators, dot decimals, Unix line ends.

    The format is for programs (pandas, R, QGIS), so numbers are not localized;
    floats keep up to 4 decimals.

    Raises:
        ExportError: If the file cannot be written.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([f"{value:.4f}" if isinstance(value, float) else value for value in row])
    data = buffer.getvalue().encode("utf-8")

    def save(target: Path) -> None:
        target.write_bytes(data)

    return _write(path, save, "CSV")
