"""A plausible world for the vector themes, for examples, previews and tests.

:func:`demo_features` returns a :class:`~geosuite.testing.FakeFeatureService`
whose layers cover a box with the classes of a hilly unit of the Atlantic
Forest in Minas Gerais, named as the IBGE names them (Latossolos and
Argissolos; plateaus and hills; pastures, secondary forest and eucalyptus),
and a small drainage network: a main river crossing the box, tributaries
from both sides and their headwaters, coded like the BHO (code, stretch
downstream, Strahler order, length). Every vector report runs on it without
network.

Example:
    >>> from shapely.geometry import box
    >>> from geosuite.domain.vector_themes.soils import SOILS
    >>> fake = demo_features((-43.7, -22.0, -43.1, -21.5))
    >>> soils = fake.features(SOILS.layer, box(-43.7, -22, -43.1, -21.5))
    >>> sorted({feature.text("legenda") for feature in soils})
    ['Argissolo', 'Cambissolo', 'Latossolo', "Massa d'água", 'Neossolo']
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from pyproj import Geod
from shapely.geometry import LineString, box

from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.drainage import BHO_5K, BHO_50K
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY_UNITS
from geosuite.domain.vector_themes.soils import SOIL_ORDERS
from geosuite.domain.vector_themes.vegetation import BIOME_LIMITS, VEGETATION_TYPES
from geosuite.testing import FakeFeatureService

__all__ = ["demo_features", "demo_network"]

type Bounds = tuple[float, float, float, float]
type Strip = tuple[float, dict[str, object]]
"""``(share of the width, attributes)`` of one strip of a layer."""

MARGIN: Final = 0.1
"""The first and last strips extend this share of the box beyond it, as real layers do."""
GEOD: Final = Geod(ellps="GRS80")
WATER_BODY: Final = "Corpo d\u00b4água continental"
"""How the IBGE writes it, with an acute accent for the apostrophe."""

SOIL_STRIPS: Final[tuple[Strip, ...]] = (
    (0.45, {"legenda": "Latossolo"}),
    (0.30, {"legenda": "Argissolo"}),
    (0.15, {"legenda": "Cambissolo"}),
    (0.07, {"legenda": "Neossolo"}),
    (0.03, {"legenda": "Massa d'água"}),
)
GEOMORPHOLOGY_STRIPS: Final[tuple[Strip, ...]] = (
    (0.40, {"leg_sup": "Patamares de Juiz de Fora", "categoria": "Homogênea convexa"}),
    (0.30, {"leg_sup": "Serranias da Zona da Mata Mineira", "categoria": "Homogênea aguçada"}),
    (0.20, {"leg_sup": "Depressão dos Rios Pomba e Muriaé", "categoria": "Homogênea convexa"}),
    (0.08, {"leg_sup": "Planícies do rio Paraíba do Sul", "categoria": "Planície fluvial"}),
    (0.02, {"leg_sup": WATER_BODY, "categoria": None}),
)
SEMIDECIDUOUS: Final = "Floresta Estacional Semidecidual"
VEGETATION_STRIPS: Final[tuple[Strip, ...]] = (
    (0.45, {"legenda": "3Ap - Pecuária (pastagens)", "nm_pretet": SEMIDECIDUOUS}),
    (0.25, {"legenda": "3Vss - Vegetação Secundária sem palmeiras", "nm_pretet": SEMIDECIDUOUS}),
    (
        0.15,
        {
            "legenda": "1Fm - Floresta Estacional Semidecidual Montana",
            "nm_pretet": "Contato Floresta Ombrófila/Floresta Estacional",
        },
    ),
    (
        0.08,
        {
            "legenda": "3Re - Florestamento/Reflorestamento com Eucaliptos",
            "nm_pretet": SEMIDECIDUOUS,
        },
    ),
    (0.05, {"legenda": "3Iu - Influência urbana", "nm_pretet": SEMIDECIDUOUS}),
    (0.02, {"legenda": f"5{WATER_BODY}", "nm_pretet": None}),
)
BIOME_STRIPS: Final[tuple[Strip, ...]] = (
    (0.85, {"bioma": "Mata Atlântica"}),
    (0.15, {"bioma": "Cerrado"}),
)


def _strips(bounds: Bounds, strips: Sequence[Strip]) -> list[Feature]:
    """Vertical strips across ``bounds``, as wide as their shares; the outer ones run past it."""
    minx, miny, maxx, maxy = bounds
    width, height = maxx - minx, maxy - miny
    total = sum(share for share, _ in strips)
    features: list[Feature] = []
    left = minx
    for position, (share, attributes) in enumerate(strips):
        right = left + width * share / total
        west = left - width * MARGIN if position == 0 else left
        east = right + width * MARGIN if position == len(strips) - 1 else right
        features.append(
            Feature(
                box(west, miny - height * MARGIN, east, maxy + height * MARGIN), dict(attributes)
            )
        )
        left = right
    return features


def _stretch(  # noqa: PLR0913 - one argument per BHO attribute
    code: int,
    coords: Sequence[tuple[float, float]],
    *,
    downstream: int | None,
    order: int,
    name: str | None = None,
    domain: str = "Estadual",
) -> Feature:
    line = LineString(coords)
    return Feature(
        line,
        {
            "COTRECHO": code,
            "NUTRJUS": downstream,
            "NORIOCOMP": name,
            "NUSTRAHLER": order,
            "NUCOMPTREC": round(GEOD.geometry_length(line) / 1000.0, 3),
            "DEDOMINIAL": domain,
        },
    )


def demo_network(bounds: Bounds) -> list[Feature]:
    """A main river west to east across ``bounds``, three tributaries and their heads.

    The main river enters at the west and leaves at the east (its last
    stretch has no stretch downstream). Each tributary has two headwaters,
    placed well inside the box so that they fall inside irregular units too;
    one more stream is born north of the box and crosses in, so its spring is
    outside and not counted. Codes follow the flow: the tributary ``20``
    drains ``21`` and ``22`` into the main river ``11``.
    """
    minx, miny, maxx, maxy = bounds
    width, height = maxx - minx, maxy - miny

    def at(x: float, y: float) -> tuple[float, float]:
        return (minx + width * x, miny + height * y)

    river = {"name": "Rio Paraibuna", "domain": "Federal"}
    main = 0.45
    stretches = [
        _stretch(10, [at(-0.05, main), at(0.3, main)], downstream=11, order=3, **river),
        _stretch(11, [at(0.3, main), at(0.65, main)], downstream=12, order=3, **river),
        _stretch(12, [at(0.65, main), at(1.05, main)], downstream=None, order=4, **river),
    ]
    tributaries = (
        (20, (0.3, 0.68), 11, "Ribeirão do Espírito Santo", ((0.15, 0.8), (0.42, 0.88))),
        (30, (0.25, 0.28), 10, "Córrego São Pedro", ((0.2, 0.2), (0.27, 0.12))),
        (50, (0.65, 0.62), 12, "Rio do Peixe", ((0.55, 0.75), (0.72, 0.66))),
    )
    for code, (x, fork), mouth, name, heads in tributaries:
        stretches.append(
            _stretch(code, [at(x, fork), at(x, main)], downstream=mouth, order=2, name=name)
        )
        for number, (head_x, head_y) in enumerate(heads, start=1):
            stretches.append(
                _stretch(code + number, [at(head_x, head_y), at(x, fork)], downstream=code, order=1)
            )
    stretches.append(_stretch(40, [at(0.9, 1.2), at(0.9, main)], downstream=12, order=1))
    return stretches


def demo_features(bounds: Bounds) -> FakeFeatureService:
    """Every vector layer of the catalog over ``bounds`` (lon/lat), plus a margin."""
    network = demo_network(bounds)
    return FakeFeatureService(
        {
            SOIL_ORDERS.name: _strips(bounds, SOIL_STRIPS),
            GEOMORPHOLOGY_UNITS.name: _strips(bounds, GEOMORPHOLOGY_STRIPS),
            VEGETATION_TYPES.name: _strips(bounds, VEGETATION_STRIPS),
            BIOME_LIMITS.name: _strips(bounds, BIOME_STRIPS),
            BHO_5K.name: network,
            BHO_50K.name: network,
        }
    )
