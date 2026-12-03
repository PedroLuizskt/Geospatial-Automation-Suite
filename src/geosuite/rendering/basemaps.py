"""Background tiles (satellite imagery or streets) under the main map.

Tiles come from web services through contextily, which warps them into the
map CRS and caches them on disk. A basemap is decoration: when the tiles cannot
be fetched (offline, provider down, blocked network) the map is drawn without
them and a ``[AVISO]`` line says so, as the v1 scripts did.

Every request names geosuite in its ``User-Agent`` (:data:`TILE_USER_AGENT`).
The OpenStreetMap tile usage policy requires an agent that identifies the
application; contextily's default (``contextily-`` plus a random hex string)
is refused with an "Access blocked" picture served as a normal tile, which
would end up printed as the basemap. The agent carries no version, so the
tile cache, keyed by the request headers, survives upgrades.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Final

from matplotlib.axes import Axes
from pyproj import CRS

from geosuite.log import get_logger

log = get_logger(__name__)

ATTRIBUTION_SIZE: Final = 5.5
TILE_USER_AGENT: Final = "geosuite (+https://github.com/PedroLuizskt/Geospatial-Automation-Suite)"
TILE_TIMEOUT_S: Final = (10.0, 30.0)
"""Connect and read timeouts of each tile request, in seconds."""


class Basemap(StrEnum):
    """Tile services available for the main map; the value is the CLI name."""

    ESRI = "esri"
    OSM = "osm"
    NONE = "none"

    @property
    def provider_name(self) -> str | None:
        """Name of the provider in xyzservices, ``None`` for no basemap."""
        return _PROVIDERS.get(self)

    @property
    def label_key(self) -> str:
        """Key of the legend text in :mod:`geosuite.rendering.labels`."""
        return f"basemap_{self.value}"


_PROVIDERS: Final[dict[Basemap, str]] = {
    Basemap.ESRI: "Esri.WorldImagery",
    Basemap.OSM: "OpenStreetMap.Mapnik",
}


def add_basemap(
    ax: Axes,
    crs: CRS,
    basemap: Basemap,
    *,
    zoom: int | None = None,
    cache_dir: Path | None = None,
) -> str | None:
    """Draw tiles under everything else in ``ax``, whose limits must already be set.

    Args:
        ax: Map axes in ``crs`` coordinates.
        crs: Projected CRS of the axes; tiles are warped into it.
        basemap: Tile service, or :attr:`Basemap.NONE`.
        zoom: Tile zoom level (see :func:`geosuite.core.cartography.tile_zoom`);
            ``None`` lets contextily choose from the extent.
        cache_dir: Folder for downloaded tiles (shared between runs).

    Returns:
        The provider attribution (also printed on the map), or ``None`` when no
        tiles were drawn.
    """
    name = basemap.provider_name
    if name is None:
        return None
    try:
        import contextily  # type: ignore[import-untyped]  # noqa: PLC0415 - optional, slow
    except ImportError as exc:  # pragma: no cover - contextily is a required dependency
        log.warning("Basemap %s skipped: contextily is not installed (%s)", basemap.value, exc)
        return None
    provider = contextily.providers.query_name(name)
    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
        contextily.set_cache_dir(str(cache_dir))
    xlim, ylim = ax.get_xlim(), ax.get_ylim()
    try:
        contextily.add_basemap(
            ax,
            crs=crs.to_wkt(),
            source=provider,
            zoom="auto" if zoom is None else zoom,
            headers={"user-agent": TILE_USER_AGENT},  # contextily's key, so it is replaced
            timeout=TILE_TIMEOUT_S,
            attribution_size=ATTRIBUTION_SIZE,
            zorder=1,
        )
    except Exception as exc:  # any tile failure only costs the background
        log.warning(
            "Basemap %s unavailable (%s: %s); the map is drawn without it",
            basemap.value,
            type(exc).__name__,
            exc,
        )
        return None
    finally:
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)
    attribution = provider.get("attribution")
    return str(attribution) if attribution else name
