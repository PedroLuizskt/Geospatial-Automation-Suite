from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from geosuite.adapters.cache import REPLACE_ATTEMPTS, REPLACE_WAIT_S, DiskCache, _human_size
from geosuite.exceptions import DataSourceError
from geosuite.ports import CacheKey, CachePolicy

KEY = CacheKey("ibge/malhas", {"resource": "municipios", "code": "3136702"}, suffix=".geojson")
START = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


class Clock:
    def __init__(self, now: datetime = START) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Loader:
    def __init__(self, data: bytes = b'{"type":"FeatureCollection"}') -> None:
        self.data = data
        self.calls = 0

    def __call__(self) -> bytes:
        self.calls += 1
        return self.data


class FailingLoader:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> bytes:
        self.calls += 1
        raise DataSourceError("IBGE is down")


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def cache(tmp_path: Path, clock: Clock) -> DiskCache:
    return DiskCache(tmp_path / "cache", ttl=timedelta(days=30), clock=clock)


def test_entry_lives_under_namespace_and_digest(cache: DiskCache, tmp_path: Path) -> None:
    path = cache.path_for(KEY)
    assert path == tmp_path / "cache" / "ibge" / "malhas" / KEY.digest[:2] / f"{KEY.digest}.geojson"
    assert cache.root == tmp_path / "cache"


def test_miss_downloads_and_stores_payload_with_metadata(cache: DiskCache) -> None:
    loader = Loader()
    payload = cache.fetch(KEY, loader)
    assert (payload.data, payload.from_cache, payload.stale) == (loader.data, False, False)
    assert payload.stored_at == START
    assert cache.path_for(KEY).read_bytes() == loader.data
    meta_path = cache.path_for(KEY).with_name(f"{KEY.digest}.meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["params"] == {"resource": "municipios", "code": "3136702"}
    assert meta["size"] == len(loader.data)
    assert meta["stored_at"] == START.isoformat()


def test_hit_skips_the_loader_and_keeps_the_download_time(
    cache: DiskCache, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    clock.now = START + timedelta(days=3)
    with caplog.at_level(logging.INFO, logger="geosuite"):
        payload = cache.fetch(KEY, loader, label="IBGE boundary of Juiz de Fora/MG")
    assert loader.calls == 1
    assert payload.from_cache
    assert payload.stored_at == START
    assert "IBGE boundary of Juiz de Fora/MG: cache hit (downloaded 2026-12-02 12:00 UTC)" in (
        caplog.text
    )


def test_expired_entry_is_downloaded_again(cache: DiskCache, clock: Clock) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    clock.now = START + timedelta(days=31)
    payload = cache.fetch(KEY, loader)
    assert loader.calls == 2
    assert not payload.from_cache
    assert payload.stored_at == clock.now


def test_without_ttl_entries_never_expire(tmp_path: Path, clock: Clock) -> None:
    cache = DiskCache(tmp_path, ttl=None, clock=clock)
    loader = Loader()
    cache.fetch(KEY, loader)
    clock.now = START + timedelta(days=3650)
    assert cache.fetch(KEY, loader).from_cache
    assert loader.calls == 1


def test_refresh_always_downloads(cache: DiskCache) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    cache.fetch(KEY, loader, policy=CachePolicy.REFRESH)
    assert loader.calls == 2


def test_offline_without_entry_explains_how_to_fill_the_cache(cache: DiskCache) -> None:
    loader = Loader()
    with pytest.raises(DataSourceError, match="run once without --offline"):
        cache.fetch(KEY, loader, policy=CachePolicy.OFFLINE, label="IBGE municipality list")
    assert loader.calls == 0


def test_offline_uses_expired_entries_with_a_warning(
    cache: DiskCache, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    clock.now = START + timedelta(days=90)
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        payload = cache.fetch(KEY, loader, policy=CachePolicy.OFFLINE)
    assert (payload.from_cache, payload.stale) == (True, True)
    assert loader.calls == 1
    assert "expired cached copy from 2026-12-02 12:00 UTC" in caplog.text


def test_failed_download_falls_back_to_an_expired_copy(
    cache: DiskCache, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    cache.fetch(KEY, Loader())
    clock.now = START + timedelta(days=40)
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        payload = cache.fetch(KEY, FailingLoader())
    assert payload.stale
    assert "download failed; using the cached copy" in caplog.text


def test_failed_download_without_copy_raises(cache: DiskCache) -> None:
    with pytest.raises(DataSourceError, match="IBGE is down"):
        cache.fetch(KEY, FailingLoader())


def test_failed_refresh_raises_even_with_a_copy(cache: DiskCache) -> None:
    cache.fetch(KEY, Loader())
    with pytest.raises(DataSourceError, match="IBGE is down"):
        cache.fetch(KEY, FailingLoader(), policy=CachePolicy.REFRESH)


def test_corrupted_payload_is_discarded_and_downloaded_again(
    cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    cache.path_for(KEY).write_bytes(b"truncated")
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        payload = cache.fetch(KEY, loader)
    assert payload.data == loader.data
    assert loader.calls == 2
    assert "checksum mismatch" in caplog.text


@pytest.mark.parametrize("content", ["not json", "{}", '{"stored_at": "yesterday", "sha256": ""}'])
def test_unreadable_metadata_counts_as_a_miss(cache: DiskCache, content: str) -> None:
    loader = Loader()
    cache.fetch(KEY, loader)
    cache.path_for(KEY).with_name(f"{KEY.digest}.meta.json").write_text(content, encoding="utf-8")
    assert cache.get(KEY) is None
    cache.fetch(KEY, loader)
    assert loader.calls == 2


def test_naive_timestamps_in_old_metadata_are_read_as_utc(cache: DiskCache) -> None:
    cache.fetch(KEY, Loader())
    meta_path = cache.path_for(KEY).with_name(f"{KEY.digest}.meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["stored_at"] = "2026-12-02T12:00:00"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    payload = cache.get(KEY)
    assert payload is not None
    assert payload.stored_at == START


def test_clear_removes_one_namespace_or_everything(cache: DiskCache) -> None:
    other = CacheKey("ibge/localidades", {"resource": "municipios"}, suffix=".json")
    cache.fetch(KEY, Loader())
    cache.fetch(other, Loader())
    assert cache.clear("ibge/malhas") == 1
    assert cache.get(KEY) is None
    assert cache.get(other) is not None
    assert cache.clear() == 1
    assert cache.get(other) is None


def test_clear_on_an_empty_cache(cache: DiskCache) -> None:
    assert cache.clear() == 0
    assert cache.clear("ibge") == 0


def test_interrupted_write_leaves_no_temporary_file(
    cache: DiskCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    def explode(_self: Path, _target: Path) -> Path:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "replace", explode)
    with pytest.raises(OSError, match="disk full"):
        cache.put(KEY, b"data")
    assert list(cache.path_for(KEY).parent.glob(".tmp-*")) == []


def test_a_busy_file_is_replaced_once_it_is_free(
    cache: DiskCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    replace = Path.replace
    refusals = [PermissionError("in use"), PermissionError("in use")]
    waits: list[float] = []

    def busy(self: Path, target: Path) -> Path:
        if refusals:
            raise refusals.pop()
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", busy)
    monkeypatch.setattr(time, "sleep", waits.append)
    cache.put(KEY, b"data")
    assert cache.get(KEY) is not None
    assert waits == [REPLACE_WAIT_S, 2 * REPLACE_WAIT_S]


def test_a_file_that_stays_busy_gives_up(cache: DiskCache, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[Path] = []

    def busy(_self: Path, target: Path) -> Path:
        attempts.append(target)
        raise PermissionError("in use")

    monkeypatch.setattr(Path, "replace", busy)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    with pytest.raises(PermissionError, match="in use"):
        cache.put(KEY, b"data")
    assert len(attempts) == REPLACE_ATTEMPTS
    assert list(cache.path_for(KEY).parent.glob(".tmp-*")) == []


def test_threads_asking_for_one_entry_download_it_once(tmp_path: Path) -> None:
    first = DiskCache(tmp_path / "cache", ttl=None)
    second = DiskCache(tmp_path / "cache", ttl=timedelta(days=1))
    started = threading.Barrier(4)
    calls: list[int] = []

    def slow() -> bytes:
        calls.append(1)
        time.sleep(0.05)
        return b"payload"

    def ask(cache: DiskCache) -> bool:
        started.wait()
        return cache.fetch(KEY, slow).from_cache

    with ThreadPoolExecutor(max_workers=4) as pool:
        hits = list(pool.map(ask, [first, second, first, second]))
    assert calls == [1]
    assert sorted(hits) == [False, True, True, True]


def test_downloads_are_logged_with_their_size(
    cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="geosuite"):
        cache.fetch(KEY, Loader(b"x" * 2048), label="IBGE municipality list")
    assert "IBGE municipality list: downloaded 2.0 KiB" in caplog.text


@pytest.mark.parametrize(
    ("size", "text"), [(10, "10 B"), (1536, "1.5 KiB"), (3 * 1024**2, "3.0 MiB")]
)
def test_human_size(size: int, text: str) -> None:
    assert _human_size(size) == text
