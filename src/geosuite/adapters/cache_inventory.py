"""What the disk cache holds, and removing part of it (``geosuite cache``).

Every entry of :class:`~geosuite.adapters.cache.DiskCache` has a metadata file
that names its namespace and its download time, so the cache can be counted
and pruned without knowing which adapter wrote it:

* :func:`usage` adds up the entries and bytes of each namespace (``ibge/malhas``,
  ``earthengine/pixels``...) and the basemap tiles that contextily keeps in
  ``tiles/``;
* :func:`prune` removes the entries of a namespace, or those downloaded
  before a date, or the tiles, and the folders they leave empty.

A metadata file that cannot be read is counted under ``(unreadable)`` and
removed by a prune of the whole cache, so a damaged entry never blocks a
cleanup.

Example:
    >>> from pathlib import Path
    >>> usage(Path("cache-that-does-not-exist")).entries
    0
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from geosuite.adapters.cache import META_SUFFIX
from geosuite.log import get_logger

log = get_logger(__name__)

TILES_FOLDER: Final = "tiles"
"""Folder of the basemap tiles inside the cache (contextily's own cache)."""
UNREADABLE: Final = "(unreadable)"
GROUP_DEPTH: Final = 2
"""Namespaces are reported down to two levels (``earthengine/pixels``)."""


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """One cached payload.

    Attributes:
        namespace: Namespace of its key (``ibge/malhas``), or ``(unreadable)``.
        stored_at: When it was downloaded (``None`` when unreadable).
        size: Bytes on disk, payload and metadata.
        files: The payload and its metadata file.
    """

    namespace: str
    stored_at: datetime | None
    size: int
    files: tuple[Path, ...]


@dataclass(frozen=True, slots=True)
class NamespaceUsage:
    """Entries and bytes of one namespace.

    Attributes:
        namespace: The namespace, cut to two levels.
        entries: Number of payloads.
        size: Bytes on disk.
        oldest: Download time of the oldest entry.
        newest: Download time of the newest entry.
    """

    namespace: str
    entries: int
    size: int
    oldest: datetime | None
    newest: datetime | None


@dataclass(frozen=True, slots=True)
class CacheUsage:
    """What the cache holds.

    Attributes:
        root: The cache directory.
        namespaces: Usage of each namespace, by name.
        tile_files: Files of basemap tiles.
        tile_size: Bytes of basemap tiles.
    """

    root: Path
    namespaces: tuple[NamespaceUsage, ...] = ()
    tile_files: int = 0
    tile_size: int = 0

    @property
    def entries(self) -> int:
        """Payloads in every namespace."""
        return sum(item.entries for item in self.namespaces)

    @property
    def size(self) -> int:
        """Bytes of every payload and of the tiles."""
        return sum(item.size for item in self.namespaces) + self.tile_size


@dataclass(frozen=True, slots=True)
class Pruned:
    """What :func:`prune` removed.

    Attributes:
        entries: Payloads removed.
        size: Bytes freed, tiles included.
        tile_files: Tile files removed.
    """

    entries: int = 0
    size: int = 0
    tile_files: int = 0


def _group(namespace: str) -> str:
    """The namespace cut to :data:`GROUP_DEPTH` levels (``wfs/cren-pd-ordem`` stays whole)."""
    return "/".join(namespace.split("/")[:GROUP_DEPTH])


def _files_of(meta: Path) -> tuple[Path, ...]:
    """The metadata file and every payload stored beside it under the same digest."""
    stem = meta.name.removesuffix(META_SUFFIX)
    payloads = [path for path in meta.parent.glob(f"{stem}.*") if path != meta]
    return (*sorted(payloads), meta)


def _read(meta: Path) -> tuple[str, datetime | None]:
    try:
        content = json.loads(meta.read_text(encoding="utf-8"))
        namespace = str(content["namespace"])
        stored_at = datetime.fromisoformat(str(content["stored_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return UNREADABLE, None
    if stored_at.tzinfo is None:
        stored_at = stored_at.replace(tzinfo=UTC)
    return namespace, stored_at


def scan(root: Path) -> Iterator[CacheEntry]:
    """Every entry under ``root`` (the tiles are not entries), in a stable order."""
    if not root.is_dir():
        return
    tiles = root / TILES_FOLDER
    for meta in sorted(root.rglob(f"*{META_SUFFIX}")):
        if tiles in meta.parents:
            continue
        namespace, stored_at = _read(meta)
        files = _files_of(meta)
        size = sum(path.stat().st_size for path in files if path.is_file())
        yield CacheEntry(namespace=namespace, stored_at=stored_at, size=size, files=files)


def _tile_files(root: Path) -> list[Path]:
    tiles = root / TILES_FOLDER
    return [path for path in tiles.rglob("*") if path.is_file()] if tiles.is_dir() else []


def usage(root: Path) -> CacheUsage:
    """Entries and bytes of each namespace of the cache at ``root``, and of its tiles."""
    groups: dict[str, list[CacheEntry]] = {}
    for entry in scan(root):
        groups.setdefault(_group(entry.namespace), []).append(entry)
    namespaces = []
    for name in sorted(groups):
        entries = groups[name]
        dates = [entry.stored_at for entry in entries if entry.stored_at is not None]
        namespaces.append(
            NamespaceUsage(
                namespace=name,
                entries=len(entries),
                size=sum(entry.size for entry in entries),
                oldest=min(dates, default=None),
                newest=max(dates, default=None),
            )
        )
    tiles = _tile_files(root)
    return CacheUsage(
        root=root,
        namespaces=tuple(namespaces),
        tile_files=len(tiles),
        tile_size=sum(path.stat().st_size for path in tiles),
    )


def _selected(entry: CacheEntry, namespace: str | None, before: datetime | None) -> bool:
    if namespace is not None:
        name = namespace.strip("/")
        if entry.namespace != name and not entry.namespace.startswith(f"{name}/"):
            return False
    if before is not None:
        return entry.stored_at is not None and entry.stored_at < before
    return True


def prune(
    root: Path,
    *,
    namespace: str | None = None,
    before: datetime | None = None,
    entries: bool = True,
    tiles: bool = False,
) -> Pruned:
    """Remove cache entries, and the folders they leave empty.

    Args:
        root: The cache directory.
        namespace: Only this namespace and its sub-namespaces (``ibge``,
            ``earthengine/pixels``); ``None`` selects every namespace.
        before: Only entries downloaded before this moment (unreadable entries
            have no date and are kept).
        entries: Remove the selected entries; ``False`` with ``tiles`` removes
            the tiles only.
        tiles: Also remove the basemap tiles.

    Returns:
        What was removed.
    """
    removed = freed = 0
    for entry in list(scan(root)) if entries else []:
        if not _selected(entry, namespace, before):
            continue
        for path in entry.files:
            path.unlink(missing_ok=True)
        removed += 1
        freed += entry.size
    tile_files = 0
    if tiles:
        found = _tile_files(root)
        tile_files = len(found)
        freed += sum(path.stat().st_size for path in found)
        shutil.rmtree(root / TILES_FOLDER, ignore_errors=True)
    _remove_empty_folders(root)
    log.debug("Pruned %d cache entr(ies) and %d tile file(s) from %s", removed, tile_files, root)
    return Pruned(entries=removed, size=freed, tile_files=tile_files)


def _remove_empty_folders(root: Path) -> None:
    """Remove the folders under ``root`` that hold nothing, deepest first; keep ``root``."""
    if not root.is_dir():
        return
    folders = sorted((path for path in root.rglob("*") if path.is_dir()), reverse=True)
    for folder in folders:
        if not any(folder.iterdir()):
            folder.rmdir()
