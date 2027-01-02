"""The integrated dossier as one PDF: pages written as they are drawn, front pages first.

A dossier has dozens of map pages, each with a basemap photo and a classified
image; holding them all in memory to write the PDF at the end would take
gigabytes. :class:`DossierPdf` writes each page as soon as it is drawn, so the
drawing can let it go, and keeps only the count. The front pages (contents)
are drawn last, once every page number is known, and come first in the
finished document, which also gets:

* one bookmark per section, with one entry per page under it, and opens with
  the bookmarks pane;
* the metadata of the dossier (title, author, subject);
* the compaction of every other PDF of ``geosuite``
  (:func:`~geosuite.reporting.documents.compact_pdf`), which keeps one copy of
  the basemap that every map of the unit shares.

Pages are written to a temporary folder beside the target, and the PDF is
moved into place only when it is complete: a run that fails or is interrupted
leaves no half-written dossier. Text is embedded as TrueType (``pdf.fonttype``
42) for the whole life of the document: matplotlib decides the font type when
a page is drawn and embeds the fonts when the file is closed, and both must
agree.

Example:
    >>> with DossierPdf(Path("outputs/jf_dossie.pdf")) as pdf:  # doctest: +SKIP
    ...     first = pdf.add(location_page)
    ...     pdf.finish([contents_page], [Bookmark("Localização", first)])
"""

from __future__ import annotations

import secrets
import shutil
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import pikepdf
from matplotlib import rc_context
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from geosuite.exceptions import ExportError
from geosuite.log import get_logger
from geosuite.reporting.documents import PDF_DPI, PDF_METADATA_KEYS, compact_pdf

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Bookmark:
    """An entry of the PDF outline.

    Attributes:
        title: Text shown in the bookmarks pane.
        page: Page it opens, counted from 0 among the body pages (or among the
            front pages when ``front`` is set).
        children: Entries nested under it (the pages of a section).
        front: ``page`` counts the front pages instead of the body.
    """

    title: str
    page: int
    children: tuple[Bookmark, ...] = ()
    front: bool = False


class DossierPdf:
    """A PDF written page by page, finished with front pages, bookmarks and metadata."""

    def __init__(
        self,
        path: Path,
        *,
        metadata: Mapping[str, str] | None = None,
        dpi: int = PDF_DPI,
        compact: bool = True,
    ) -> None:
        """Prepare the dossier; nothing is written before the ``with`` block starts.

        Args:
            path: The ``.pdf`` to write, replaced when :meth:`finish` succeeds.
            metadata: Title, Author, Subject, Keywords and Creator entries.
            dpi: Resolution of raster content (basemaps, classified images).
            compact: Store repeated images once and photos as JPEG.

        Raises:
            ExportError: If a metadata key is unknown.
        """
        info: dict[str, Any] = dict(metadata or {})
        unknown = set(info) - PDF_METADATA_KEYS
        if unknown:
            raise ExportError(f"Unknown PDF metadata keys: {sorted(unknown)}")
        info.setdefault("CreationDate", datetime.now().astimezone())
        self.path = path
        self._metadata = info
        self._dpi = dpi
        self._compact = compact
        self._folder: Path | None = None
        self._body: PdfPages | None = None
        self._fonts = ExitStack()
        self._pages = 0
        self._finished = False

    @property
    def pages(self) -> int:
        """Body pages written so far."""
        return self._pages

    def __enter__(self) -> Self:
        """Open the temporary folder and the body document beside the target."""
        folder = self.path.with_name(f".{self.path.stem}-{secrets.token_hex(6)}")
        try:
            folder.mkdir(parents=True)
        except OSError as exc:
            raise self._error(exc) from exc
        self._fonts.enter_context(rc_context({"pdf.fonttype": 42}))
        self._body = PdfPages(folder / "body.pdf", metadata=self._metadata)
        self._folder = folder
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Remove the temporary folder; without :meth:`finish` nothing is left behind."""
        del kind, error, trace
        self._close_body()
        self._fonts.close()
        if self._folder is not None:
            shutil.rmtree(self._folder, ignore_errors=True)
            self._folder = None

    def add(self, figure: Figure) -> int:
        """Write ``figure`` as the next body page and return its index (from 0).

        Raises:
            ExportError: If the page cannot be written, or the dossier is not
                open or already finished.
        """
        body, _ = self._open_body()
        try:
            body.savefig(  # type: ignore[no-untyped-call]  # untyped in matplotlib
                figure, dpi=self._dpi, facecolor=figure.get_facecolor()
            )
        except Exception as exc:  # matplotlib, PIL and the OS raise many types
            raise self._error(exc) from exc
        self._pages += 1
        return self._pages - 1

    def finish(self, front: Sequence[Figure], bookmarks: Sequence[Bookmark]) -> Path:
        """Put the front pages first, add the bookmarks and move the PDF into place.

        Args:
            front: Pages printed before the body (the contents), in order.
            bookmarks: Outline entries, top level first.

        Returns:
            The path of the dossier.

        Raises:
            ExportError: If there is no page at all, a bookmark points past the
                document, or the file cannot be written.
        """
        _, folder = self._open_body()
        self._close_body()
        total = len(front) + self._pages
        if total == 0:
            raise ExportError(f"Nothing to write to {self.path.name}: no page was given")
        staged = folder / "dossier.pdf"
        try:
            self._merge(folder, front, bookmarks, staged)
            if self._compact:
                log.info("Compacted %s: %s", self.path.name, compact_pdf(staged).describe())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staged.replace(self.path)
        except ExportError:
            raise
        except Exception as exc:  # pikepdf, matplotlib and the OS raise many types
            raise self._error(exc) from exc
        self._finished = True
        log.debug("Wrote %d-page dossier %s", total, self.path)
        return self.path

    def _merge(
        self, folder: Path, front: Sequence[Figure], bookmarks: Sequence[Bookmark], target: Path
    ) -> None:
        front_count = len(front)
        body_path = folder / "body.pdf"
        if front:
            first = folder / "front.pdf"
            with PdfPages(first, metadata=self._metadata) as pdf:
                for figure in front:
                    pdf.savefig(figure, dpi=self._dpi, facecolor=figure.get_facecolor())
        else:
            first = body_path
        with ExitStack() as stack:
            merged = stack.enter_context(pikepdf.open(first))
            if front and self._pages:  # the body stays open until the merged file is saved
                merged.pages.extend(stack.enter_context(pikepdf.open(body_path)).pages)
            total = len(merged.pages)
            with merged.open_outline() as outline:
                outline.root.extend(
                    _outline_item(mark, front_count, total, self.path.name) for mark in bookmarks
                )
            merged.Root.PageMode = pikepdf.Name.UseOutlines
            merged.save(target)

    def _open_body(self) -> tuple[PdfPages, Path]:
        if self._finished:
            raise ExportError(f"{self.path.name} is already finished")
        if self._body is None or self._folder is None:
            raise ExportError(f"{self.path.name} is not open: use DossierPdf in a with block")
        return self._body, self._folder

    def _close_body(self) -> None:
        if self._body is not None:
            body, self._body = self._body, None
            body.close()  # type: ignore[no-untyped-call]  # untyped in matplotlib

    def _error(self, exc: BaseException) -> ExportError:
        return ExportError(f"Could not write {self.path}: {type(exc).__name__}: {exc}")


def _outline_item(mark: Bookmark, front: int, total: int, name: str) -> pikepdf.OutlineItem:
    """The outline entry of ``mark`` (and its children) at its page of the finished PDF."""
    page = mark.page if mark.front else front + mark.page
    if not 0 <= page < total:
        raise ExportError(f"Bookmark {mark.title!r} points past the {total} page(s) of {name}")
    item = pikepdf.OutlineItem(mark.title, page)
    item.children.extend(_outline_item(child, front, total, name) for child in mark.children)
    return item
