"""Ports: the interfaces the application depends on (hexagonal architecture).

Adapters in :mod:`geosuite.adapters` implement these protocols; workflows and
analyses receive them as constructor arguments. Tests therefore pass small fakes,
and no analysis ever imports an HTTP client, a cache directory or Earth Engine.

The cache vocabulary (:class:`CacheKey`, :class:`CachePolicy`,
:class:`CachedPayload`) lives here too, because adapters of different services
share one cache and must agree on what a key is.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from geosuite.domain.aoi import AOI
from geosuite.domain.gazetteer import Gazetteer
from geosuite.domain.territory import Municipality, Region, State

type CacheParam = str | int | float | bool | None
type BoundaryUnit = Region | State | Municipality

_NAMESPACE: Final = re.compile(r"^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*$")
_SUFFIX: Final = re.compile(r"^\.[a-z0-9]+$")


class CachePolicy(StrEnum):
    """How a cached read behaves; one policy per run, chosen by the CLI flags.

    Attributes:
        DEFAULT: Use a fresh entry; download when it is missing or expired. If
            the download fails and an expired copy exists, use the copy.
        REFRESH: Always download and overwrite the entry (``--refresh``).
        OFFLINE: Never download; use any entry, expired or not (``--offline``).
    """

    DEFAULT = "default"
    REFRESH = "refresh"
    OFFLINE = "offline"


@dataclass(frozen=True, slots=True)
class CacheKey:
    """Identity of one cached payload: the request that produced it, not its bytes.

    Two keys with the same namespace, parameters and version address the same
    file, whatever the order of the parameters.

    Attributes:
        namespace: Source of the data, as slash-separated lowercase tokens,
            e.g. ``"ibge/malhas"``. It becomes the folder inside the cache.
        params: Request parameters (JSON scalars only).
        version: Bumped when the meaning of the stored bytes changes.
        suffix: File extension of the payload, e.g. ``".geojson"``.
    """

    namespace: str
    params: Mapping[str, CacheParam] = field(default_factory=dict)
    version: str = "1"
    suffix: str = ".bin"

    def __post_init__(self) -> None:
        """Validate the namespace and suffix, which become path components."""
        if not _NAMESPACE.fullmatch(self.namespace):
            raise ValueError(
                f"Invalid cache namespace {self.namespace!r}: use lowercase tokens "
                "separated by '/' (letters, digits, '-' and '_')"
            )
        if not _SUFFIX.fullmatch(self.suffix):
            raise ValueError(f"Invalid cache suffix {self.suffix!r}: expected e.g. '.json'")

    @property
    def digest(self) -> str:
        """SHA-256 of the canonical JSON form of namespace, parameters and version."""
        canonical = json.dumps(
            {"namespace": self.namespace, "params": dict(self.params), "version": self.version},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CachedPayload:
    """Bytes returned by :meth:`Cache.fetch`, with where they came from.

    Attributes:
        data: The payload.
        stored_at: When the payload was downloaded (UTC), also for cache hits.
        from_cache: ``False`` when it was downloaded during this call.
        stale: ``True`` when an expired entry was used (offline, or the source failed).
    """

    data: bytes
    stored_at: datetime
    from_cache: bool
    stale: bool = False


class Cache(Protocol):
    """Read-through cache for downloaded payloads."""

    def fetch(
        self,
        key: CacheKey,
        loader: Callable[[], bytes],
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        label: str | None = None,
    ) -> CachedPayload:
        """Return the payload for ``key``, calling ``loader`` when it must be downloaded.

        Args:
            key: Identity of the payload.
            loader: Downloads the payload; called at most once.
            policy: Cache behaviour for this call.
            label: Human-readable description for log lines.
        """
        ...


class MunicipalityDirectory(Protocol):
    """Source of the official list of municipalities."""

    def gazetteer(self) -> Gazetteer:
        """Return an index of every municipality, for name and code lookups."""
        ...


class BoundaryProvider(Protocol):
    """Source of official boundaries for regions, states and municipalities."""

    def boundary(self, unit: BoundaryUnit) -> AOI:
        """Return the unit with its boundary, CRS and provenance."""
        ...
