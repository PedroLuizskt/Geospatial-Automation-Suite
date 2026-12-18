"""Polygon themes measured over a unit: the soils, on a fake feature service."""

from __future__ import annotations

from dataclasses import replace

import pytest
from shapely.geometry import box

from geosuite.analyses.vectors import VectorThemeAnalysis, class_table
from geosuite.domain.aoi import AOI
from geosuite.domain.features import Feature
from geosuite.domain.territory import CustomArea
from geosuite.domain.vector_themes.soils import SOILS
from geosuite.testing import FakeFeatureService

UNIT = box(-43.6, -21.9, -43.4, -21.7)
GLEBA = AOI(unit=CustomArea(name="Gleba"), geometry=UNIT)


def polygon(geometry: object, **properties: object) -> Feature:
    return Feature(geometry, properties)  # type: ignore[arg-type]


def soils(*features: Feature) -> FakeFeatureService:
    return FakeFeatureService({SOILS.layer.name: list(features)})


def test_classes_are_summed_by_name_largest_first() -> None:
    west, east = box(-43.7, -22.0, -43.5, -21.6), box(-43.5, -22.0, -43.3, -21.6)
    service = soils(
        polygon(west, legenda="Argissolo"),
        polygon(east, legenda="Latossolo"),
        polygon(box(-43.55, -21.85, -43.45, -21.75), legenda="Massa d'água"),
        polygon(box(-43.0, -21.0, -42.9, -20.9), legenda="Cambissolo"),
        polygon(box(-43.4, -21.9, -43.3, -21.8), legenda="Neossolo"),
    )
    analysis = VectorThemeAnalysis(service, SOILS)
    outcome = analysis.run(GLEBA)
    result = outcome.result
    assert analysis.theme is SOILS
    assert [row.label for row in result.classes.rows] == ["Argissolo", "Latossolo", "Massa d'água"]
    assert [row.class_id for row in result.classes.rows] == [1, 2, 3]
    assert result.features_read == 4
    assert result.mapped_area_ha > result.region_area_ha
    assert result.warnings == (
        f"Classes cover {result.mapped_share:.1%} of the unit: the layer has overlapping polygons",
    )
    assert result.secondary is None
    assert outcome.pieces.secondary == ()
    assert len(outcome.pieces.geometries) == len(outcome.pieces.areas_ha) == 3
    assert {piece.bounds[0] for piece in outcome.pieces.geometries} >= {-43.6}
    assert service.calls[0].label == "Gleba"


def test_a_gap_in_the_layer_is_reported() -> None:
    outcome = VectorThemeAnalysis(
        soils(polygon(box(-43.6, -21.9, -43.5, -21.7), legenda="Latossolo")), SOILS
    ).run(GLEBA)
    assert outcome.result.mapped_share == pytest.approx(0.5, rel=0.01)
    assert "the layer has gaps" in outcome.result.warnings[0]
    partial = replace(SOILS, covers_unit=False)
    assert VectorThemeAnalysis(soils(*[]), partial).run(GLEBA).result.warnings == (
        "No soils data inside the unit",
    )
    covered = soils(polygon(box(-43.6, -21.9, -43.5, -21.7), legenda="Latossolo"))
    assert VectorThemeAnalysis(covered, partial).run(GLEBA).result.warnings == ()


def test_class_table_ties_are_ordered_by_name() -> None:
    table, ids = class_table(
        "t", ["B", "A"], [5.0, 5.0], lambda names: dict.fromkeys(names, "#000000")
    )
    assert [row.label for row in table.rows] == ["A", "B"]
    assert ids == {"A": 1, "B": 2}
