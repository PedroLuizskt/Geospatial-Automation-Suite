"""Pieces shared by every map sheet: state context, situation insets, title and stamp.

Every report page of ``geosuite`` follows the same IEF-TR layout, so the parts
that do not depend on the theme live here: the 27 state boundaries used for
context (fetched once per run), the situation insets, the state limits drawn
around large units, the title lines and the technical stamp.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from pyproj import CRS
from shapely.geometry import box

from geosuite import __version__
from geosuite.core.crs import BRAZIL_ALBERS, crs_label, select_metric_crs
from geosuite.core.geometry import Polygonal
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, Municipality, Region, State, TerritorialUnit
from geosuite.exceptions import DataSourceError
from geosuite.log import get_logger
from geosuite.ports import BoundaryProvider
from geosuite.rendering.labels import Language, cite, format_date, label
from geosuite.rendering.layout import MapFrame, SidePanel, scale_text
from geosuite.rendering.panels import InsetMap, LocatorPanel, TablePanel, TitlePanel
from geosuite.rendering.styles import PaperSize

log = get_logger(__name__)

CONTEXT_REACH: Final = 0.5
"""States within this fraction of the AOI's size around it are drawn as context lines."""


class StateContext:
    """The 27 state boundaries, fetched once, for situation insets and context lines."""

    def __init__(self, provider: BoundaryProvider) -> None:
        """Use ``provider`` (a coarse mesh is enough) on the first call to :meth:`states`."""
        self.provider = provider
        self._states: dict[UF, AOI] | None = None

    def states(self) -> dict[UF, AOI]:
        """Every state boundary; empty (with an ``[AVISO]``) if any download fails."""
        if self._states is None:
            log.info("Loading the 27 state boundaries for the situation maps")
            try:
                self._states = {uf: self.provider.boundary(State(uf=uf)) for uf in UF}
            except DataSourceError as exc:
                log.warning("Situation maps drawn without state context: %s", exc)
                self._states = {}
        return self._states

    def provenance(self) -> Provenance | None:
        """Provenance of the state meshes, ``None`` when none was loaded."""
        return first_provenance(self.states())


def first_provenance(states: dict[UF, AOI]) -> Provenance | None:
    """Provenance of the first state boundary that has one."""
    return next((aoi.provenance for aoi in states.values() if aoi.provenance), None)


def context_lines(geographic: AOI, states: dict[UF, AOI], crs: CRS) -> tuple[Polygonal, ...]:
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


def kind_text(unit: TerritorialUnit, lang: Language) -> str:
    """Kind of unit in words (``Município``, ``State``...)."""
    return label(f"kind_{unit.kind}", lang)


def has_official_code(unit: TerritorialUnit) -> bool:
    """Whether the unit code is an IBGE code worth printing."""
    return isinstance(unit, Region | State | Municipality)


def title_panel(title: str, unit: TerritorialUnit, lang: Language, extra: str = "") -> TitlePanel:
    """Title over the unit label, its kind and IBGE code, and ``extra`` on its own line."""
    detail = kind_text(unit, lang)
    if has_official_code(unit):
        detail += f" | {label('code', lang)} {unit.code}"
    subtitles = (unit.label, detail, extra) if extra else (unit.label, detail)
    return TitlePanel(title=title, subtitles=subtitles)


def locator_panel(geographic: AOI, states: dict[UF, AOI], lang: Language) -> LocatorPanel:
    """Situation maps: Brazil with the state (or the unit), and the state with a municipality."""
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


def stamp_panel(  # noqa: PLR0913 - every row of the stamp is an input
    product: str,
    sources: Sequence[tuple[str, Provenance]],
    frame: MapFrame | None,
    paper: PaperSize,
    lang: Language,
    *,
    author: str | None,
    organization: str | None,
    today: date,
) -> TablePanel:
    """Technical stamp: product, every source cited, basemap, projection, scale, author, date.

    Args:
        product: Name of the product.
        sources: ``(row label, provenance)`` for each data source, in order.
        frame: The measured main map; ``None`` on pages without a map (no
            basemap, projection or scale rows).
        paper: Paper the scale is valid for.
        lang: Language of the sheet.
        author: Printed when given.
        organization: Printed when given.
        today: Date printed.
    """
    rows: list[tuple[str, str]] = [(label("product", lang), product)]
    rows += [(row_label, cite(provenance, lang)) for row_label, provenance in sources]
    if frame is not None:
        crs = frame.crs
        geodetic = crs.geodetic_crs.name if crs.geodetic_crs is not None else crs.name
        rows += [
            (label("basemap", lang), frame.attribution or label("basemap_none", lang)),
            (label("projection", lang), f"{crs.name} ({crs_label(crs)})"),
            (label("datum", lang), geodetic),
            (label("scale", lang), scale_text(frame, paper, lang)),
        ]
    if author:
        rows.append((label("author", lang), author))
    if organization:
        rows.append((label("organization", lang), organization))
    rows += [
        (label("date", lang), format_date(today, lang)),
        (label("generated_with", lang), f"geosuite {__version__}"),
    ]
    return TablePanel(heading=label("stamp", lang), rows=tuple(rows))


def sources_of(
    aoi: AOI, context: Provenance | None, lang: Language
) -> list[tuple[str, Provenance]]:
    """Stamp rows for the boundary of ``aoi`` and the state meshes of the insets."""
    sources: list[tuple[str, Provenance]] = []
    if aoi.provenance is not None:
        sources.append((label("boundaries", lang), aoi.provenance))
    if context is not None:
        sources.append((label("situation_source", lang), context))
    return sources


@dataclass(frozen=True, slots=True)
class PageContext:
    """What every page of one report shares: the unit, the context states and the stamp fields.

    Attributes:
        aoi: The unit and its boundary, in any CRS.
        geographic: The same in SIRGAS 2000 longitude/latitude.
        states: State boundaries for the situation maps and context lines.
        sources: ``(row label, provenance)`` cited in the stamp.
        paper: Page format.
        lang: Language of the report.
        author: Printed in the stamp when given.
        organization: Printed in the stamp when given.
        today: Date in the stamp.
    """

    aoi: AOI
    geographic: AOI
    states: dict[UF, AOI]
    sources: tuple[tuple[str, Provenance], ...]
    paper: PaperSize
    lang: Language
    author: str | None
    organization: str | None
    today: date

    def stamp(self, product: str, frame: MapFrame | None) -> SidePanel:
        """Technical stamp of a page (``frame`` is ``None`` on pages without a map)."""
        panel = stamp_panel(
            product,
            self.sources,
            frame,
            self.paper,
            self.lang,
            author=self.author,
            organization=self.organization,
            today=self.today,
        )
        return SidePanel(panel, grow=1.0)
