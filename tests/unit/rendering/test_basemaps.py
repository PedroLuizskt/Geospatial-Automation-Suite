from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import contextily  # type: ignore[import-untyped]
import pytest
from matplotlib.axes import Axes
from matplotlib.figure import Figure
from pyproj import CRS

from geosuite.rendering.basemaps import TILE_TIMEOUT_S, TILE_USER_AGENT, Basemap, add_basemap

UTM_23S = CRS.from_epsg(31983)


@pytest.fixture
def ax() -> Axes:
    axes = Figure().add_subplot()
    axes.set_xlim(640_000, 700_000)
    axes.set_ylim(7_565_000, 7_610_000)
    return axes


def test_providers_and_legend_keys() -> None:
    assert Basemap.ESRI.provider_name == "Esri.WorldImagery"
    assert Basemap.OSM.provider_name == "OpenStreetMap.Mapnik"
    assert Basemap.NONE.provider_name is None
    assert Basemap.ESRI.label_key == "basemap_esri"


def test_user_agent_names_the_application_without_a_version() -> None:
    # OpenStreetMap refuses anonymous agents; no version keeps the tile cache across upgrades.
    assert TILE_USER_AGENT.startswith("geosuite (+https://github.com/")
    assert not any(character.isdigit() for character in TILE_USER_AGENT)


def test_no_basemap_draws_nothing(ax: Axes) -> None:
    assert add_basemap(ax, UTM_23S, Basemap.NONE) is None
    assert not ax.images


def test_tiles_are_requested_in_the_map_crs_and_limits_kept(
    ax: Axes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[dict[str, Any]] = []
    cache_dirs: list[str] = []

    def fake_add_basemap(axes: Axes, **options: Any) -> None:
        calls.append(options)
        axes.set_xlim(0, 1)  # contextily resets the view to the tile extent

    monkeypatch.setattr(contextily, "add_basemap", fake_add_basemap)
    monkeypatch.setattr(contextily, "set_cache_dir", cache_dirs.append)
    attribution = add_basemap(ax, UTM_23S, Basemap.ESRI, zoom=12, cache_dir=tmp_path / "tiles")
    assert attribution is not None
    assert "Esri" in attribution
    assert calls[0]["zoom"] == 12
    assert calls[0]["crs"] == UTM_23S.to_wkt()
    assert calls[0]["headers"] == {"user-agent": TILE_USER_AGENT}
    assert calls[0]["timeout"] == TILE_TIMEOUT_S
    assert calls[0]["source"]["name"] == "Esri.WorldImagery"
    assert cache_dirs == [str(tmp_path / "tiles")]
    assert (tmp_path / "tiles").is_dir()
    assert ax.get_xlim() == (640_000, 700_000)


def test_automatic_zoom_and_provider_without_attribution(
    ax: Axes, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(contextily, "add_basemap", lambda _ax, **options: calls.append(options))
    monkeypatch.setattr(contextily.providers, "query_name", lambda _name: {"url": "https://x"})
    assert add_basemap(ax, UTM_23S, Basemap.OSM) == "OpenStreetMap.Mapnik"
    assert calls[0]["zoom"] == "auto"


def test_failure_only_costs_the_background(
    ax: Axes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def offline(axes: Axes, **_options: Any) -> None:
        axes.set_ylim(0, 1)
        raise ConnectionError("no route to host")

    monkeypatch.setattr(contextily, "add_basemap", offline)
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        assert add_basemap(ax, UTM_23S, Basemap.ESRI) is None
    assert "Basemap esri unavailable (ConnectionError: no route to host)" in caplog.text
    assert ax.get_ylim() == (7_565_000, 7_610_000)
