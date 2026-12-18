"""Geomorphology, vegetation and biomes of the IBGE BDiA: layers, class names and colors."""

from __future__ import annotations

import pytest
from shapely.geometry import Point

from geosuite.domain.features import Feature
from geosuite.domain.vector_themes.base import WATER_COLOR, VectorTheme
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.domain.vector_themes.vegetation import BIOMES, VEGETATION

WATER_BODY = "Corpo d\u00b4água continental"


def feature(**properties: object) -> Feature:
    return Feature(Point(-43.3, -21.7), properties)


@pytest.mark.parametrize(
    ("theme", "name", "color"),
    [
        (GEOMORPHOLOGY, WATER_BODY, WATER_COLOR),
        (VEGETATION, "Ap - Pecuária (pastagens)", "#f2e394"),
        (VEGETATION, "Fm - Floresta Estacional Semidecidual Montana", "#41ab5d"),
        (VEGETATION, "Re - Florestamento/Reflorestamento com Eucaliptos", "#8c6bb1"),
        (VEGETATION, "Iu - Influência urbana", "#d7301f"),
        (VEGETATION, WATER_BODY, WATER_COLOR),
        (BIOMES, "Mata Atlântica", "#5cb85c"),
        (BIOMES, "Cerrado", "#d8c25a"),
    ],
)
def test_theme_colors_follow_the_ibge_names(theme: VectorTheme, name: str, color: str) -> None:
    assert theme.colors_for([name])[name] == color


def test_vegetation_names_come_from_the_composite_legend() -> None:
    probe = feature(
        legenda="1Fm - Floresta Estacional Semidecidual Montana",
        leg_sup="Vegetação Natural Dominante",
        nm_pretet="Floresta Estacional Semidecidual",
    )
    assert VEGETATION.classes.name_of(probe) == "Fm - Floresta Estacional Semidecidual Montana"
    assert VEGETATION.secondary is not None
    assert VEGETATION.secondary.name_of(probe) == "Floresta Estacional Semidecidual"
    assert VEGETATION.source.edition == "1:250.000, 2017"


def test_geomorphology_names_units_and_landforms() -> None:
    unit = feature(leg_sup="Patamares de Juiz de Fora", categoria="Homogênea convexa")
    water = feature(leg_sup=WATER_BODY, categoria=None)
    nameless = feature(leg_sup=None, nm_unidade="Serra da Mantiqueira")
    assert GEOMORPHOLOGY.classes.name_of(unit) == "Patamares de Juiz de Fora"
    assert GEOMORPHOLOGY.classes.name_of(nameless) == "Serra da Mantiqueira"
    assert GEOMORPHOLOGY.secondary is not None
    assert GEOMORPHOLOGY.secondary.name_of(water) == "Corpo d'água ou sem modelado"


def test_only_the_biomes_are_read_whole() -> None:
    whole = [theme.key for theme in (SOILS, GEOMORPHOLOGY, VEGETATION, BIOMES) if theme.layer.whole]
    assert whole == ["biomes"]
    assert BIOMES.layer.name == "CREN:lm_bioma_250"
