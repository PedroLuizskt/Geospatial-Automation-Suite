"""Disk cache for downloaded payloads, addressed by the request that produced them.

Layout inside the cache directory::

    <root>/<namespace>/<digest[:2]>/<digest><suffix>       payload, byte for byte
    <root>/<namespace>/<digest[:2]>/<digest>.meta.json     key, time, size, SHA-256

The digest comes from :attr:`geosuite.ports.CacheKey.digest`, so the same
request always lands on the same file and different requests never collide.
Writes go to a temporary file first and are moved into place, so an interrupted
run never leaves a half-written entry; a payload whose SHA-256 no longer matches
its metadata is treated as missing and downloaded again.

Threads that ask for the same entry at once (themes of a dossier measured in
parallel that share a source) wait for the first one: the payload is
downloaded once and the others read it from the cache. On Windows a file being
read cannot be replaced, so a write that finds the entry open retries briefly.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from geosuite.exceptions import DataSourceError
from geosuite.log import get_logger
from geosuite.ports import CachedPayload, CacheKey, CachePolicy

log = get_logger(__name__)

META_SUFFIX = ".meta.json"
BYTES_PER_KIB = 1024
REPLACE_ATTEMPTS = 5
REPLACE_WAIT_S = 0.05
"""First wait before replacing a file again; it grows with each attempt."""

_ENTRY_LOCKS: dict[Path, threading.RLock] = {}
_REGISTRY = threading.Lock()


def _entry_lock(path: Path) -> threading.RLock:
    """The lock of one cache entry, shared by every :class:`DiskCache` of the process."""
    with _REGISTRY:
        return _ENTRY_LOCKS.setdefault(path, threading.RLock())


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _human_size(size: int) -> str:
    """Format a byte count as B, KiB or MiB."""
    if size < BYTES_PER_KIB:
        return f"{size} B"
    if size < BYTES_PER_KIB**2:
        return f"{size / BYTES_PER_KIB:.1f} KiB"
    return f"{size / BYTES_PER_KIB**2:.1f} MiB"


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to a temporary file next to ``path``, then move it into place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        _replace(Path(temporary), path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _replace(source: Path, target: Path) -> None:
    """Move ``source`` onto ``target``, retrying while Windows holds ``target`` open."""
    for attempt in range(1, REPLACE_ATTEMPTS):
        try:
            source.replace(target)
        except PermissionError:
            time.sleep(REPLACE_WAIT_S * attempt)
        else:
            return
    source.replace(target)  # the last attempt: a refusal now is final


@dataclass(frozen=True, slots=True)
class _Entry:
    data: bytes
    stored_at: datetime


class DiskCache:
    """File-system implementation of :class:`geosuite.ports.Cache`."""

    def __init__(
        self,
        root: Path,
        *,
        ttl: timedelta | None = timedelta(days=30),
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        """Create a cache rooted at ``root``.

        Args:
            root: Cache directory; created on the first write.
            ttl: Age after which an entry is downloaded again; ``None`` never expires.
            clock: Returns the current UTC time (tests pass a fixed clock).
        """
        self._root = root
        self._ttl = ttl
        self._clock = clock

    @property
    def root(self) -> Path:
        """The cache directory."""
        return self._root

    def path_for(self, key: CacheKey) -> Path:
        """Return where the payload of ``key`` is (or would be) stored."""
        digest = key.digest
        return self._root.joinpath(*key.namespace.split("/"), digest[:2], f"{digest}{key.suffix}")

    def put(self, key: CacheKey, data: bytes) -> CachedPayload:
        """Store ``data`` under ``key`` and return it as a fresh download."""
        stored_at = self._clock()
        payload_path = self.path_for(key)
        meta = {
            "namespace": key.namespace,
            "params": dict(key.params),
            "version": key.version,
            "stored_at": stored_at.isoformat(),
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        _atomic_write(payload_path, data)
        _atomic_write(_meta_path(payload_path), json.dumps(meta, indent=2).encode("utf-8"))
        return CachedPayload(data=data, stored_at=stored_at, from_cache=False)

    def get(self, key: CacheKey, *, allow_expired: bool = False) -> CachedPayload | None:
        """Return the entry for ``key``, or ``None`` if it is missing, corrupted or expired.

        Args:
            key: Identity of the payload.
            allow_expired: Return an expired entry (flagged ``stale``) instead of ``None``.
        """
        entry = self._read(key)
        if entry is None:
            return None
        expired = self._is_expired(entry.stored_at)
        if expired and not allow_expired:
            return None
        return CachedPayload(
            data=entry.data, stored_at=entry.stored_at, from_cache=True, stale=expired
        )

    def fetch(
        self,
        key: CacheKey,
        loader: Callable[[], bytes],
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        label: str | None = None,
    ) -> CachedPayload:
        """Return the payload for ``key``, downloading it with ``loader`` when needed.

        Args:
            key: Identity of the payload.
            loader: Downloads the payload; called at most once.
            policy: ``DEFAULT``, ``REFRESH`` (always download) or ``OFFLINE`` (never).
            label: Description used in log lines; defaults to the namespace.

        Returns:
            The payload with its download time and cache status.

        Raises:
            DataSourceError: Offline with no entry, or the download failed and no
                copy exists (with ``REFRESH``, even if a copy exists).
        """
        with _entry_lock(self.path_for(key)):
            return self._fetch(key, loader, policy, label or key.namespace)

    def _fetch(
        self, key: CacheKey, loader: Callable[[], bytes], policy: CachePolicy, name: str
    ) -> CachedPayload:
        if policy is CachePolicy.OFFLINE:
            cached = self.get(key, allow_expired=True)
            if cached is None:
                raise DataSourceError(
                    f"{name} is not in the cache ({self._root}) and offline mode forbids "
                    "downloading it; run once without --offline"
                )
            self._log_hit(name, cached)
            return cached
        if policy is CachePolicy.DEFAULT:
            cached = self.get(key)
            if cached is not None:
                self._log_hit(name, cached)
                return cached
        try:
            data = loader()
        except DataSourceError:
            fallback = self.get(key, allow_expired=True)
            if policy is CachePolicy.REFRESH or fallback is None:
                raise
            log.warning(
                "%s: download failed; using the cached copy from %s",
                name,
                _when(fallback.stored_at),
            )
            return fallback
        payload = self.put(key, data)
        log.info("%s: downloaded %s", name, _human_size(len(data)))
        return payload

    def clear(self, namespace: str | None = None) -> int:
        """Delete cached entries and return how many were removed.

        Args:
            namespace: Only this namespace (and its sub-namespaces); ``None`` clears all.
        """
        base = self._root.joinpath(*namespace.split("/")) if namespace else self._root
        if not base.exists():
            return 0
        removed = 0
        for meta in sorted(base.rglob(f"*{META_SUFFIX}")):
            for path in _payload_candidates(meta):
                path.unlink(missing_ok=True)
            meta.unlink(missing_ok=True)
            removed += 1
        return removed

    def _read(self, key: CacheKey) -> _Entry | None:
        payload_path = self.path_for(key)
        meta_path = _meta_path(payload_path)
        if not payload_path.is_file() or not meta_path.is_file():
            return None
        try:
            meta: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
            stored_at = datetime.fromisoformat(str(meta["stored_at"]))
            expected_sha = str(meta["sha256"])
            data = payload_path.read_bytes()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("Ignoring unreadable cache entry %s (%s)", payload_path, exc)
            return None
        if hashlib.sha256(data).hexdigest() != expected_sha:
            log.warning("Ignoring corrupted cache entry %s (checksum mismatch)", payload_path)
            payload_path.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            return None
        if stored_at.tzinfo is None:
            stored_at = stored_at.replace(tzinfo=UTC)
        return _Entry(data=data, stored_at=stored_at)

    def _is_expired(self, stored_at: datetime) -> bool:
        return self._ttl is not None and self._clock() - stored_at > self._ttl

    def _log_hit(self, name: str, payload: CachedPayload) -> None:
        if payload.stale:
            log.warning("%s: using an expired cached copy from %s", name, _when(payload.stored_at))
        else:
            log.info("%s: cache hit (downloaded %s)", name, _when(payload.stored_at))


def _meta_path(payload_path: Path) -> Path:
    return payload_path.with_name(payload_path.name.split(".", 1)[0] + META_SUFFIX)


def _payload_candidates(meta_path: Path) -> list[Path]:
    stem = meta_path.name.removesuffix(META_SUFFIX)
    return [path for path in meta_path.parent.glob(f"{stem}.*") if path != meta_path]


def _when(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
