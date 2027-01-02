from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.cache_inventory import (
    TILES_FOLDER,
    UNREADABLE,
    Pruned,
    prune,
    scan,
    usage,
)
from geosuite.ports import CacheKey

OLD = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
NEW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def clock_at(moment: datetime) -> Callable[[], datetime]:
    def clock() -> datetime:
        return moment

    return clock


def fill_tiles(root: Path) -> None:
    tiles = root / TILES_FOLDER / "joblib" / "fetch"
    tiles.mkdir(parents=True)
    (tiles / "a.pkl").write_bytes(b"t" * 40)
    (tiles / "b.pkl").write_bytes(b"t" * 60)


def fill(root: Path) -> None:
    """Two IBGE meshes, Earth Engine areas and pixels, a WFS page and some tiles."""
    for moment, namespace, code, size in (
        (OLD, "ibge/malhas", "31", 100),
        (NEW, "ibge/malhas", "3136702", 300),
        (OLD, "earthengine/areas", "slope", 50),
        (NEW, "earthengine/pixels/v2", "slope", 1000),
        (NEW, "wfs/cren-pd-ordem", "page-1", 10),
    ):
        cache = DiskCache(root, ttl=None, clock=clock_at(moment))
        cache.put(CacheKey(namespace, {"code": code}, suffix=".json"), b"x" * size)
    fill_tiles(root)


def test_usage_by_namespace_with_dates_and_tiles(tmp_path: Path) -> None:
    fill(tmp_path)
    found = usage(tmp_path)
    assert [item.namespace for item in found.namespaces] == [
        "earthengine/areas",
        "earthengine/pixels",
        "ibge/malhas",
        "wfs/cren-pd-ordem",
    ]
    meshes = found.namespaces[2]
    assert meshes.entries == 2
    assert meshes.oldest == OLD
    assert meshes.newest == NEW
    assert meshes.size > 400  # payloads plus their metadata
    assert found.entries == 5
    assert (found.tile_files, found.tile_size) == (2, 100)
    assert found.size == sum(item.size for item in found.namespaces) + 100
    assert found.root == tmp_path


def test_files_of_the_tile_cache_are_not_entries(tmp_path: Path) -> None:
    tiles = tmp_path / TILES_FOLDER
    tiles.mkdir()
    (tiles / "func.meta.json").write_text('{"namespace": "tiles"}', encoding="utf-8")
    assert list(scan(tmp_path)) == []
    assert usage(tmp_path).tile_files == 1


def test_an_empty_or_missing_cache(tmp_path: Path) -> None:
    assert list(scan(tmp_path / "missing")) == []
    empty = usage(tmp_path)
    assert (empty.entries, empty.size, empty.tile_files) == (0, 0, 0)
    assert prune(tmp_path / "missing") == Pruned()


def test_prune_a_namespace_and_its_children(tmp_path: Path) -> None:
    fill(tmp_path)
    pruned = prune(tmp_path, namespace="earthengine/")
    assert pruned.entries == 2
    assert pruned.tile_files == 0
    assert [item.namespace for item in usage(tmp_path).namespaces] == [
        "ibge/malhas",
        "wfs/cren-pd-ordem",
    ]
    assert not (tmp_path / "earthengine").exists()  # empty folders go too
    assert prune(tmp_path, namespace="ibge/mal").entries == 0  # whole tokens only


def test_prune_by_age_keeps_newer_and_unreadable_entries(tmp_path: Path) -> None:
    fill(tmp_path)
    broken = tmp_path / "ibge" / "zz" / "broken.meta.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{not json", encoding="utf-8")
    assert usage(tmp_path).namespaces[0].namespace == UNREADABLE
    pruned = prune(tmp_path, before=NEW - timedelta(days=1))
    assert pruned.entries == 2
    left = {entry.namespace for entry in scan(tmp_path)}
    assert left == {"ibge/malhas", "earthengine/pixels/v2", "wfs/cren-pd-ordem", UNREADABLE}
    only_tiles = prune(tmp_path, entries=False, tiles=True)
    assert (only_tiles.entries, only_tiles.tile_files, only_tiles.size) == (0, 2, 100)
    assert not (tmp_path / TILES_FOLDER).exists()
    fill_tiles(tmp_path)
    everything = prune(tmp_path, tiles=True)
    assert everything.entries == 4
    assert everything.tile_files == 2
    assert list(tmp_path.iterdir()) == []
    assert tmp_path.is_dir()


@pytest.mark.parametrize("stored", ["2026-01-10T12:00:00", "2026-01-10T12:00:00+00:00"])
def test_dates_without_a_zone_are_read_as_utc(tmp_path: Path, stored: str) -> None:
    meta = tmp_path / "ns" / "ab" / "abc.meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(f'{{"namespace": "ns", "stored_at": "{stored}"}}', encoding="utf-8")
    (meta.parent / "abc.json").write_bytes(b"{}")
    (entry,) = scan(tmp_path)
    assert entry.stored_at == OLD
    assert [path.name for path in entry.files] == ["abc.json", "abc.meta.json"]
