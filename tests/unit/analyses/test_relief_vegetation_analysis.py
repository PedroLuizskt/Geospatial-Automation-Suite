"""Geomorphology, vegetation and biomes measured over a unit: second grouping and whole layers."""

from __future__ import annotations

import logging

import pytest
from shapely.geometry import box

from geosuite.analyses.vectors import VectorThemeAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.features import Feature
from geosuite.domain.territory import CustomArea
from geosuite.domain.vector_themes.base import QUALITATIVE
from geosuite.domain.vector_themes.geomorphology import GEOMORPHOLOGY
from geosuite.domain.vector_themes.vegetation import BIOMES
from geosuite.testing import FakeFeatureService

UNIT = box(-43.6, -21.9, -43.4, -21.7)
GLEBA = AOI(unit=CustomArea(name="Gleba"), geometry=UNIT)


def polygon(geometry: object, **properties: object) -> Feature:
    return Feature(geometry, properties)  # type: ignore[arg-type]


def test_second_grouping_and_its_pieces(caplog: pytest.LogCaptureFixture) -> None:
    service = FakeFeatureService(
        {
            GEOMORPHOLOGY.layer.name: [
                polygon(
                    box(-43.7, -22.0, -43.5, -21.6),
                    leg_sup="Patamares de Juiz de Fora",
                    categoria="Homogênea convexa",
                ),
                polygon(
                    box(-43.5, -22.0, -43.3, -21.6),
                    leg_sup="Corpo d\u00b4água continental",
                    categoria=None,
                ),
            ]
        }
    )
    with caplog.at_level(logging.INFO):
        outcome = VectorThemeAnalysis(service, GEOMORPHOLOGY).run(GLEBA)
    secondary = outcome.result.secondary
    assert secondary is not None
    assert {row.label for row in secondary.rows} == {
        "Homogênea convexa",
        "Corpo d'água ou sem modelado",
    }
    assert secondary.rows[0].color == QUALITATIVE[0]
    assert outcome.pieces.secondary == ("Homogênea convexa", "Corpo d'água ou sem modelado")
    assert "geomorphology of Gleba: 2 class(es) on 100.0% of the unit" in caplog.text


def test_whole_layers_are_read_without_a_box() -> None:
    service = FakeFeatureService(
        {BIOMES.layer.name: [polygon(box(-50, -25, -40, -15), bioma="Mata Atlântica")]}
    )
    result = VectorThemeAnalysis(service, BIOMES).run(GLEBA).result
    assert result.classes.rows[0].label == "Mata Atlântica"
    assert service.calls[0].bounds is None
