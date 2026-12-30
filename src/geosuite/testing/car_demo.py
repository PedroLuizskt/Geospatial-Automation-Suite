"""A plausible CAR world for examples, previews and tests: fake repositories and demo properties.

* :class:`FakeCarRepository` and :class:`FakeCarThemes` answer the CAR ports
  from records given in advance, and record the calls;
* :func:`demo_property` draws one property over a box: native vegetation on
  the west, pasture (consolidated area) on the east, a stream with its APP
  across it, a Legal Reserve block, a transmission line easement and the part
  of the APP to restore in the pasture;
* :func:`demo_municipality` lays out a grid of properties over a municipality,
  with every status, type, condition and size class, as a dossier needs.

Example:
    >>> from geosuite.domain.car import ThemeGroup
    >>> record, themes = demo_property(DEMO_CODE, (-44.0, -18.0, -43.9, -17.9))
    >>> sorted({theme.group.value for theme in themes})[:3]
    ['app', 'app_to_restore', 'consolidated']
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Final

import shapely
from shapely.geometry import box

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal, area_ha
from geosuite.domain.car import (
    CarKind,
    CarProperty,
    CarRead,
    CarSource,
    CarStatus,
    CarThemeFeature,
    CarThemes,
    ThemeGroup,
)
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality
from geosuite.exceptions import AOINotFoundError

__all__ = [
    "DEMO_CODE",
    "FakeCarRepository",
    "FakeCarThemes",
    "demo_municipality",
    "demo_property",
]

type Bounds = tuple[float, float, float, float]

DEMO_CODE: Final = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
DEMO_ACCESS: Final = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
CONDITIONS: Final = (
    "Aguardando análise",
    "Analisado, aguardando atendimento a notificação",
    "Analisado, em conformidade com a Lei nº 12.651/2012",
    "Cancelado por decisão administrativa",
)
STATUS_CYCLE: Final = (
    CarStatus.ACTIVE,
    CarStatus.ACTIVE,
    CarStatus.ACTIVE,
    CarStatus.PENDING,
    CarStatus.ACTIVE,
    CarStatus.CANCELLED,
    CarStatus.ACTIVE,
    CarStatus.SUSPENDED,
)
MODULE_CYCLE: Final = (0.6, 2.5, 7.0, 40.0)
SEGMENTS: Final = 200


def demo_provenance(source: CarSource, dataset: str = "Imóveis do CAR (demo)") -> Provenance:
    """A provenance for demo reads (fixed date, so examples are reproducible)."""
    return Provenance(
        source=f"geosuite demo ({source.value})",
        dataset=dataset,
        uri=f"demo://{source.value}",
        accessed_at=DEMO_ACCESS,
    )


@dataclass
class FakeCarRepository:
    """In-memory :class:`~geosuite.ports.CarRepository`.

    Attributes:
        records: The registrations it knows.
        source: Kind of source it pretends to be.
        calls: ``("property", code)`` or ``("municipality", geocode)`` per call.
    """

    records: Sequence[CarProperty] = ()
    source: CarSource = CarSource.WFS
    calls: list[tuple[str, str]] = field(default_factory=list)

    def property(self, code: str) -> CarRead:
        """The record of ``code``.

        Raises:
            AOINotFoundError: If there is none.
        """
        self.calls.append(("property", code))
        found = tuple(record for record in self.records if record.code == code.strip().upper())
        if not found:
            raise AOINotFoundError(f"CAR code {code} is not in the demo registry")
        return CarRead(found[:1], demo_provenance(self.source), self.source)

    def municipality(self, unit: Municipality, region: Polygonal) -> CarRead:
        """Every record registered in ``unit`` (by IBGE code, else by the code prefix)."""
        del region
        self.calls.append(("municipality", unit.geocode))
        prefix = f"{unit.uf.value}-{unit.geocode}-"
        found = tuple(
            record
            for record in self.records
            if record.municipality_code == unit.geocode or record.code.startswith(prefix)
        )
        return CarRead(found, demo_provenance(self.source), self.source)


@dataclass
class FakeCarThemes:
    """In-memory :class:`~geosuite.ports.CarThemeSource`.

    Attributes:
        by_code: Declared themes by CAR code; unknown codes have none.
        source: Kind of source it pretends to be.
        calls: The codes asked for.
    """

    by_code: Mapping[str, Sequence[CarThemeFeature]] = field(default_factory=dict)
    source: CarSource = CarSource.WFS
    calls: list[str] = field(default_factory=list)

    def themes(self, code: str) -> CarThemes:
        """The declared themes of ``code``."""
        self.calls.append(code)
        return CarThemes(
            code=code,
            features=tuple(self.by_code.get(code, ())),
            provenance=demo_provenance(self.source, "Temas do imóvel (demo)"),
            source=self.source,
        )


def _part(bounds: Bounds, x0: float, y0: float, x1: float, y1: float) -> Polygonal:
    """The box between fractions ``(x0, y0)`` and ``(x1, y1)`` of ``bounds``.

    Edges get a vertex every 1/200 of the box, so neighbouring parts still
    share their edges once projected (a parallel is a curve in UTM).
    """
    minx, miny, maxx, maxy = bounds
    width, height = maxx - minx, maxy - miny
    part = box(minx + x0 * width, miny + y0 * height, minx + x1 * width, miny + y1 * height)
    densified: Polygonal = shapely.segmentize(part, min(width, height) / SEGMENTS)
    return densified


def demo_property(code: str, bounds: Bounds) -> tuple[CarProperty, list[CarThemeFeature]]:
    """A property filling ``bounds`` and its declared themes.

    Shares of the box: native vegetation 60% (west), consolidated area 38%
    (east), a stream 2% wide down the middle (water, not cover), its APP 10%
    wide, of which the part in the pasture is to restore; Legal Reserve on
    the south-west 25%; an easement along the north edge (5%).
    """
    record = CarProperty(
        code=code,
        geometry=_part(bounds, 0, 0, 1, 1),
        status=CarStatus.ACTIVE,
        kind=CarKind.RURAL,
        condition=CONDITIONS[0],
        fiscal_modules=12.5,
        municipality="Diamantina",
        municipality_code=code[3:10],
        created_on=date(2020, 1, 9),
        updated_on=date(2025, 3, 7),
    )

    def theme(name: str, group: ThemeGroup, *fractions: float) -> CarThemeFeature:
        return CarThemeFeature(name, group, _part(bounds, *fractions))

    themes = [
        theme("Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION, 0, 0, 0.59, 1),
        theme("Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION, 0, 0, 0.6, 1),
        theme("Área Consolidada", ThemeGroup.CONSOLIDATED, 0.62, 0, 1, 1),
        theme("Curso d'água natural de até 10 metros", ThemeGroup.WATER, 0.6, 0, 0.62, 1),
        theme(
            "Área de Preservação Permanente de Rios até 10 metros",
            ThemeGroup.APP,
            0.55,
            0,
            0.67,
            1,
        ),
        theme("APP a recompor de Rios até 10 metros", ThemeGroup.APP_TO_RESTORE, 0.62, 0, 0.67, 1),
        theme("Reserva Legal Proposta", ThemeGroup.LEGAL_RESERVE, 0, 0, 0.5, 0.5),
        theme("Infraestrutura Pública", ThemeGroup.EASEMENT, 0, 0.95, 1, 1),
        theme("Área de Topo de Morro", ThemeGroup.RELIEF, 0.1, 0.6, 0.3, 0.8),
    ]
    return record, themes


def demo_municipality(
    unit: Municipality, bounds: Bounds, *, columns: int = 4, rows: int = 4
) -> list[CarProperty]:
    """A grid of ``columns`` x ``rows`` properties over ``bounds``, registered in ``unit``.

    Statuses, conditions and sizes cycle, so every table of a dossier has rows;
    the last property of the grid is a settlement (AST), and one property
    overlaps its neighbour, as registrations do.
    """
    records: list[CarProperty] = []
    count = columns * rows
    for index in range(count):
        column, row = index % columns, index // columns
        x0, y0 = column / columns, row / rows
        overlap = 0.3 if index == 1 else 0.0
        status = STATUS_CYCLE[index % len(STATUS_CYCLE)]
        modules = MODULE_CYCLE[index % len(MODULE_CYCLE)]
        geometry = _part(bounds, x0 - overlap / columns, y0, x0 + 0.9 / columns, y0 + 0.9 / rows)
        records.append(
            CarProperty(
                code=f"{unit.uf.value}-{unit.geocode}-{index:032X}",
                geometry=geometry,
                status=status,
                kind=CarKind.SETTLEMENT if index == count - 1 else CarKind.RURAL,
                condition=(
                    CONDITIONS[3] if status is CarStatus.CANCELLED else CONDITIONS[index % 3]
                ),
                area_ha=round(area_ha(geometry, SIRGAS2000_GEOGRAPHIC), 4),
                fiscal_modules=modules,
                municipality=unit.name,
                municipality_code=unit.geocode,
                created_on=date(2015 + index % 10, 5, 14),
                updated_on=date(2024, 5, 14),
            )
        )
    return records
