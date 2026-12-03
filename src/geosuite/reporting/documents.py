"""Write finished figures and summaries: multi-page PDF, PNG and JSON.

Files are written to a temporary name next to the target and then renamed, so
an interrupted run (or a PDF open in a viewer on Windows) never leaves a
half-written file under the final name. Every failure becomes an
:class:`~geosuite.exceptions.ExportError` naming the file.

Pages keep their exact paper size: nothing here crops to the drawn content
(``bbox_inches="tight"``), which would change the printed scale. PDF text uses
embedded TrueType fonts (``pdf.fonttype`` 42), so it stays selectable and
editable in Inkscape, Illustrator or QGIS layouts.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Final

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


def write_pdf(
    figures: Sequence[Figure],
    path: Path,
    *,
    metadata: Mapping[str, str] | None = None,
    dpi: int = PDF_DPI,
) -> Path:
    """Write one page per figure to a PDF, each at the figure's own size.

    Args:
        figures: Pages in order, at least one.
        path: Output ``.pdf`` file, replaced if it exists.
        metadata: Title, Author, Subject, Keywords and Creator entries.
        dpi: Resolution of raster content such as basemap tiles.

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
