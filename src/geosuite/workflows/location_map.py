"""Use case: the location map of a territorial unit, as PDF, PNG, JSON and KMZ.

The sheet follows the v1 IEF-TR layout: the unit over a satellite basemap in a
metric CRS, with a measured graticule, scale bar, nominal scale and true-north
arrow; beside it, situation maps (Brazil, and the state for a municipality),
a statistics table, the legend and a technical stamp that cites every source.

Statistics are computed from the boundary itself (geodesic area and perimeter
on GRS80, area-weighted centroid) and match the JSON summary written next to
the PDF, so the numbers on paper can be checked by a script.

The situation maps use the 27 state meshes at ``qualidade=minima`` (a few
kilobytes each, cached for the configured lifetime). When they cannot be
fetched the map is still drawn, with simpler insets and an ``[AVISO]``.

Example:
    >>> from geosuite.config import load_settings  # doctest: +SKIP
    >>> with open_location_service(load_settings()) as service:  # doctest: +SKIP
    ...     unit = service.aois.municipality("Juiz de Fora", uf="MG")
    ...     result = service.build(service.aois.boundary(unit))
    ...     export_location_map(result, Path("outputs/jf_localizacao.pdf"))
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Final

from pydantic import AwareDatetime, BaseModel, ConfigDict
from pyproj import CRS
from shapely.geometry import box

from geosuite import __version__
from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.config import Settings
from geosuite.core.cartography import format_angle, geodesic_extent_m
from geosuite.core.crs import BRAZIL_ALBERS, SIRGAS2000_GEOGRAPHIC, crs_label, select_metric_crs
from geosuite.core.geometry import Polygonal, area_m2, centroid_lonlat, perimeter_m
from geosuite.core.legal_amazon import legal_amazon_share
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, Municipality, Region, State, TerritorialUnit
from geosuite.exceptions import DataSourceError
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider, CachePolicy
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import (
    Language,
    cite,
    format_date,
    format_number,
    hemispheres,
    label,
)
from geosuite.rendering.layout import (
    MainMap,
    MapFrame,
    MapSheet,
    RenderedSheet,
    SidePanel,
    scale_text,
)
from geosuite.rendering.panels import (
    InsetMap,
    LegendItem,
    LegendPanel,
    LocatorPanel,
    Symbol,
    TablePanel,
    TitlePanel,
)
from geosuite.rendering.styles import IEF_TR, PaperSize
from geosuite.reporting.documents import pdf_metadata, write_json, write_pdf, write_png
from geosuite.reporting.kml import write_kmz
from geosuite.workflows.aoi import LEGAL_AMAZON_NAME, AOIService

log = get_logger(__name__)

CONTEXT_QUALITY: Final = MeshQuality.MINIMA
CONTEXT_REACH: Final = 0.5
"""States within this fraction of the AOI's size around it are drawn as context lines."""
FULL_SHARE: Final = 0.9995
NO_SHARE: Final = 0.0005
M2_PER_HA: Final = 10_000.0
M2_PER_KM2: Final = 1_000_000.0
M_PER_KM: Final = 1_000.0


class LocationSummary(BaseModel):
    """The numbers printed on the location map, saved as JSON next to it.

    Attributes:
        unit: The territorial unit mapped.
        area_ha: Geodesic area on GRS80, in hectares.
        area_km2: The same area in square kilometers.
        perimeter_km: Geodesic perimeter of every ring, in kilometers.
        centroid: Area-weighted centroid ``(lon, lat)`` in SIRGAS 2000 degrees.
        bounds: ``(min_lon, min_lat, max_lon, max_lat)`` in SIRGAS 2000 degrees.
        extent_km: East-west and north-south size of the bounding box, in km.
        legal_amazon_share: Fraction inside the Legal Amazon, ``None`` when not computed.
        map_crs: CRS of the main map, as ``AUTHORITY:CODE``.
        scale_denominator: N of the nominal scale ``1:N`` on the chosen paper.
        paper: Paper format name.
        basemap: Attribution of the basemap drawn, ``None`` without one.
        sources: Provenance of the boundary and of the situation maps.
        created_at: When the map was made.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit: TerritorialUnit
    area_ha: float
    area_km2: float
    perimeter_km: float
    centroid: tuple[float, float]
    bounds: tuple[float, float, float, float]
    extent_km: tuple[float, float]
    legal_amazon_share: float | None
    map_crs: str
    scale_denominator: int
    paper: str
    basemap: str | None
    sources: tuple[Provenance, ...]
    created_at: AwareDatetime


@dataclass(frozen=True, slots=True)
class LocationMapOptions:
    """How the sheet is printed.

    Attributes:
        paper: Page format (A3 by default; ``IEF_TR`` is the 24 x 17 inch v1 sheet).
        basemap: Background tiles of the main map.
        lang: Language of every text on the sheet.
        author: Name printed in the stamp (``GEOSUITE_AUTHOR``).
        organization: Organization printed in the stamp (``GEOSUITE_ORGANIZATION``).
        tile_cache: Folder where basemap tiles are kept between runs.
        today: Date printed in the stamp (today by default; fixed in tests).
    """

    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    author: str | None = None
    organization: str | None = None
    tile_cache: Path | None = None
    today: date | None = None


@dataclass(frozen=True, slots=True)
class LocationMap:
    """A rendered location map with the data behind it."""

    aoi: AOI
    sheet: RenderedSheet
    summary: LocationSummary
    options: LocationMapOptions = field(default_factory=LocationMapOptions)


@dataclass(frozen=True, slots=True)
class _Measures:
    area_m2: float
    perimeter_m: float
    centroid: tuple[float, float]
    bounds: tuple[float, float, float, float]
    extent_m: tuple[float, float]
    legal_amazon_share: float | None


class LocationMapService:
    """Build location maps from official boundaries and the state meshes."""

    def __init__(self, aois: AOIService, context: BoundaryProvider) -> None:
        """Combine the AOI service with a provider of state boundaries for the insets.

        Args:
            aois: Resolves units and fetches the boundary that is mapped.
            context: Fetches the 27 state boundaries (a coarse mesh is enough).
        """
        self.aois = aois
        self._context = context
        self._states: dict[UF, AOI] | None = None

    def context_states(self) -> dict[UF, AOI]:
        """Return every state boundary, fetched once; empty if any download fails."""
        if self._states is None:
            log.info("Loading the 27 state boundaries for the situation maps")
            try:
                self._states = {uf: self._context.boundary(State(uf=uf)) for uf in UF}
            except DataSourceError as exc:
                log.warning("Situation maps drawn without state context: %s", exc)
                self._states = {}
        return self._states

    def build(self, aoi: AOI, options: LocationMapOptions | None = None) -> LocationMap:
        """Render the location map of ``aoi``.

        Args:
            aoi: The unit and its boundary, in any CRS.
            options: Paper, basemap, language and stamp fields.

        Returns:
            The rendered sheet and its summary; nothing is written yet
            (see :func:`export_location_map`).
        """
        options = options or LocationMapOptions()
        lang = options.lang
        states = self.context_states()
        geographic = aoi.to_crs(SIRGAS2000_GEOGRAPHIC)
        measures = _measure(geographic, states)
        metric_crs = aoi.metric_crs()
        projected = aoi.to_crs(metric_crs)
        context_lines = _context_lines(geographic, states, metric_crs)
        main = MainMap(
            crs=metric_crs,
            outlines=(projected.geometry,),
            context_lines=context_lines,
            basemap=options.basemap,
            tile_cache=options.tile_cache,
        )
        today = options.today or date.today()
        sources = tuple(
            item for item in (aoi.provenance, _first_provenance(states)) if item is not None
        )

        def panels(frame: MapFrame) -> list[SidePanel]:
            return [
                SidePanel(_title_panel(aoi.unit, lang), grow=1.0),
                SidePanel(_locator_panel(geographic, states, lang), grow=4.0),
                SidePanel(_statistics_panel(aoi.unit, measures, frame, lang), grow=1.0),
                SidePanel(_legend_panel(aoi.unit, frame, options, bool(context_lines)), grow=1.0),
                SidePanel(_stamp_panel(aoi, states, frame, options, today), grow=1.0),
            ]

        log.info("Drawing the %s location map of %s", options.paper.display_name, aoi.label)
        sheet = MapSheet(options.paper, style=IEF_TR, lang=lang).render(main, panels)
        frame = sheet.frame
        summary = LocationSummary(
            unit=aoi.unit,
            area_ha=round(measures.area_m2 / M2_PER_HA, 4),
            area_km2=round(measures.area_m2 / M2_PER_KM2, 6),
            perimeter_km=round(measures.perimeter_m / M_PER_KM, 4),
            centroid=(round(measures.centroid[0], 7), round(measures.centroid[1], 7)),
            bounds=tuple(round(value, 7) for value in measures.bounds),  # type: ignore[arg-type]
            extent_km=(
                round(measures.extent_m[0] / M_PER_KM, 3),
                round(measures.extent_m[1] / M_PER_KM, 3),
            ),
            legal_amazon_share=(
                None
                if measures.legal_amazon_share is None
                else round(measures.legal_amazon_share, 6)
            ),
            map_crs=crs_label(metric_crs),
            scale_denominator=frame.scale_denominator,
            paper=options.paper.display_name,
            basemap=frame.attribution,
            sources=sources,
            created_at=datetime.now().astimezone(),
        )
        return LocationMap(aoi=aoi, sheet=sheet, summary=summary, options=options)


def _first_provenance(states: dict[UF, AOI]) -> Provenance | None:
    return next((aoi.provenance for aoi in states.values() if aoi.provenance), None)


def _region_share(region: Region, states: dict[UF, AOI]) -> float | None:
    members = [uf for uf in UF if uf.region is region.region]
    if not states or any(uf not in states for uf in members):
        return None
    areas = {uf: area_m2(states[uf].geometry, states[uf].crs) for uf in members}
    inside = sum(
        areas[uf] * legal_amazon_share(uf, states[uf].geometry, states[uf].crs) for uf in members
    )
    return inside / sum(areas.values())


def _legal_amazon(aoi: AOI, states: dict[UF, AOI]) -> float | None:
    unit = aoi.unit
    if unit.uf is not None:
        return legal_amazon_share(unit.uf, aoi.geometry, aoi.crs)
    if isinstance(unit, Region):
        return _region_share(unit, states)
    if isinstance(unit, CustomArea) and unit.name == LEGAL_AMAZON_NAME:
        return 1.0
    return None


def _measure(geographic: AOI, states: dict[UF, AOI]) -> _Measures:
    bounds = geographic.geographic_bounds
    return _Measures(
        area_m2=area_m2(geographic.geometry, geographic.crs),
        perimeter_m=perimeter_m(geographic.geometry, geographic.crs),
        centroid=centroid_lonlat(geographic.geometry, geographic.crs),
        bounds=bounds,
        extent_m=geodesic_extent_m(bounds),
        legal_amazon_share=_legal_amazon(geographic, states),
    )


def _context_lines(geographic: AOI, states: dict[UF, AOI], crs: CRS) -> tuple[Polygonal, ...]:
    """State limits around the AOI, for every map except a municipality's.

    The coarse state mesh does not follow the detailed municipal boundary,
    so it would draw a second, slightly different limit at municipal scale.
    """
    if isinstance(geographic.unit, Municipality) or not states:
        return ()
    min_lon, min_lat, max_lon, max_lat = geographic.geographic_bounds
    reach = CONTEXT_REACH * max(max_lon - min_lon, max_lat - min_lat)
    window = box(min_lon - reach, min_lat - reach, max_lon + reach, max_lat + reach)
    nearby = [aoi for aoi in states.values() if aoi.geometry.intersects(window)]
    return tuple(aoi.to_crs(crs).geometry for aoi in nearby)


def _kind(unit: TerritorialUnit, lang: Language) -> str:
    return label(f"kind_{unit.kind}", lang)


def _has_official_code(unit: TerritorialUnit) -> bool:
    return isinstance(unit, Region | State | Municipality)


def _title_panel(unit: TerritorialUnit, lang: Language) -> TitlePanel:
    detail = _kind(unit, lang)
    if _has_official_code(unit):
        detail += f" | {label('code', lang)} {unit.code}"
    return TitlePanel(title=label("location_map", lang), subtitles=(unit.label, detail))


def _locator_panel(geographic: AOI, states: dict[UF, AOI], lang: Language) -> LocatorPanel:
    unit = geographic.unit
    brazil_crs = CRS.from_user_input(BRAZIL_ALBERS)
    context = tuple(aoi.geometry for aoi in states.values())
    uf = unit.uf
    maps: tuple[InsetMap, ...]
    if uf is not None and not isinstance(unit, State) and uf in states:
        state = states[uf].geometry
        maps = (
            InsetMap(label("brazil", lang), brazil_crs, context, (state,)),
            InsetMap(
                uf.state_name,
                select_metric_crs(states[uf].geographic_bounds),
                (state,),
                (geographic.geometry,),
                frame=(state,),
            ),
        )
    else:
        maps = (InsetMap(label("brazil", lang), brazil_crs, context, (geographic.geometry,)),)
    return LocatorPanel(heading=label("situation", lang), maps=maps)


def _share_text(share: float, lang: Language) -> str:
    if share >= FULL_SHARE:
        return label("legal_amazon_full", lang)
    if share <= NO_SHARE:
        return label("legal_amazon_none", lang)
    return f"{label('legal_amazon_partial', lang)} ({format_number(share * 100, lang, 1)}%)"


def _statistics_panel(
    unit: TerritorialUnit, measures: _Measures, frame: MapFrame, lang: Language
) -> TablePanel:
    letters = hemispheres(lang)
    lon, lat = measures.centroid
    area_ha = format_number(measures.area_m2 / M2_PER_HA, lang, 1)
    area_km2 = format_number(measures.area_m2 / M2_PER_KM2, lang, 2)
    width_km, height_km = (format_number(v / M_PER_KM, lang, 1) for v in measures.extent_m)
    east_west = f"{letters[0]}-{letters[1]}"
    rows: list[tuple[str, str]] = [
        (label("unit", lang), unit.label),
        (label("kind", lang), _kind(unit, lang)),
    ]
    if _has_official_code(unit):
        rows.append((label("code", lang), unit.code))
    if unit.uf is not None:
        rows.append((label("region", lang), unit.uf.region.display_name))
    rows += [
        (label("area", lang), f"{area_ha} ha ({area_km2} km²)"),
        (label("perimeter", lang), f"{format_number(measures.perimeter_m / M_PER_KM, lang, 1)} km"),
        (
            label("centroid", lang),
            f"{format_angle(lat, 'lat', letters)} {format_angle(lon, 'lon', letters)}",
        ),
        (label("extent", lang), f"{width_km} km ({east_west}) x {height_km} km (N-S)"),
    ]
    if measures.legal_amazon_share is not None:
        rows.append((label("legal_amazon", lang), _share_text(measures.legal_amazon_share, lang)))
    rows.append((label("map_crs", lang), crs_label(frame.crs)))
    return TablePanel(heading=label("statistics", lang), rows=tuple(rows))


def _legend_panel(
    unit: TerritorialUnit, frame: MapFrame, options: LocationMapOptions, state_lines: bool
) -> LegendPanel:
    lang, style = options.lang, IEF_TR
    items = [LegendItem(f"{label('aoi_boundary', lang)} - {unit.label}", Symbol.OUTLINE)]
    if state_lines:
        items.append(
            LegendItem(
                label("state_boundaries", lang), Symbol.LINE, edgecolor=style.context_line_color
            )
        )
    items += [
        LegendItem(label("graticule", lang), Symbol.DOTTED),
        LegendItem(
            label("context_states", lang),
            Symbol.FILL,
            facecolor=style.context_fill,
            edgecolor=style.context_edge,
        ),
        LegendItem(
            label("highlight", lang),
            Symbol.FILL,
            facecolor=style.highlight_fill,
            edgecolor=style.highlight_edge,
        ),
    ]
    basemap = options.basemap if frame.attribution is not None else Basemap.NONE
    return LegendPanel(
        heading=label("legend", lang), items=tuple(items), note=label(basemap.label_key, lang)
    )


def _stamp_panel(
    aoi: AOI,
    states: dict[UF, AOI],
    frame: MapFrame,
    options: LocationMapOptions,
    today: date,
) -> TablePanel:
    lang = options.lang
    crs = frame.crs
    geodetic = crs.geodetic_crs.name if crs.geodetic_crs is not None else crs.name
    rows: list[tuple[str, str]] = [(label("product", lang), label("location_map_product", lang))]
    if aoi.provenance is not None:
        rows.append((label("boundaries", lang), cite(aoi.provenance, lang)))
    context = _first_provenance(states)
    if context is not None:
        rows.append((label("situation_source", lang), cite(context, lang)))
    rows += [
        (label("basemap", lang), frame.attribution or label("basemap_none", lang)),
        (label("projection", lang), f"{crs.name} ({crs_label(crs)})"),
        (label("datum", lang), geodetic),
        (label("scale", lang), scale_text(frame, options.paper, lang)),
    ]
    if options.author:
        rows.append((label("author", lang), options.author))
    if options.organization:
        rows.append((label("organization", lang), options.organization))
    rows += [
        (label("date", lang), format_date(today, lang)),
        (label("generated_with", lang), f"geosuite {__version__}"),
    ]
    return TablePanel(heading=label("stamp", lang), rows=tuple(rows))


def output_paths(pdf: Path, *, png: bool, json: bool, kmz: bool) -> list[Path]:
    """Return the files :func:`export_location_map` writes, the PDF first.

    Example:
        >>> [p.name for p in output_paths(Path("jf.pdf"), png=True, json=False, kmz=True)]
        ['jf.pdf', 'jf.png', 'jf.kmz']
    """
    wanted = [(True, ".pdf"), (png, ".png"), (json, ".json"), (kmz, ".kmz")]
    return [pdf.with_suffix(suffix) for enabled, suffix in wanted if enabled]


def export_location_map(
    result: LocationMap, pdf: Path, *, png: bool = True, json: bool = True, kmz: bool = False
) -> list[Path]:
    """Write the map as PDF (300 dpi) and, next to it, PNG (200 dpi), JSON and KMZ.

    Args:
        result: A map from :meth:`LocationMapService.build`.
        pdf: Path of the PDF; the other files share its name with their own suffix.
        png: Also write a PNG preview.
        json: Also write the :class:`LocationSummary`.
        kmz: Also write the boundary for Google Earth.

    Returns:
        The paths written, PDF first.

    Raises:
        ExportError: If a file cannot be written.
    """
    lang = result.options.lang
    figure = result.sheet.figure
    title = f"{label('location_map_product', lang)} - {result.aoi.label}"
    metadata = pdf_metadata(
        title,
        author=result.options.author,
        subject=result.aoi.label,
        creator=f"geosuite {__version__}",
    )
    written = [write_pdf([figure], pdf.with_suffix(".pdf"), metadata=metadata)]
    if png:
        written.append(write_png(figure, pdf.with_suffix(".png")))
    if json:
        written.append(write_json(result.summary, pdf.with_suffix(".json")))
    if kmz:
        written.append(write_kmz([result.aoi], pdf.with_suffix(".kmz")))
    return written


@contextmanager
def open_location_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
) -> Iterator[LocationMapService]:
    """Build a :class:`LocationMapService` on the IBGE adapters and close it afterwards.

    Args:
        settings: Cache directory, cache lifetime, HTTP timeout and retries.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: Mesh detail of the mapped boundary; the insets always use ``minima``.

    Yields:
        The service; its HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry) as http:
        aois = AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
        context = IbgeMalhas(http, cache, quality=CONTEXT_QUALITY, policy=policy)
        yield LocationMapService(aois, context)
