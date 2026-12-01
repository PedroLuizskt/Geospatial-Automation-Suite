from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import ValidationError

from geosuite.domain.provenance import Provenance
from geosuite.domain.results import AnalysisResult, ClassArea, ClassAreaTable, ZonalStats

MAPBIOMAS = Provenance(
    source="MapBiomas",
    dataset="Land use and land cover",
    version="Coleção 10",
    uri="projects/mapbiomas-public/assets/brazil/lulc/v1",
    accessed_at=datetime(2026, 11, 30, 23, 30, tzinfo=timezone(timedelta(hours=-3))),
)


# --- provenance -----------------------------------------------------------------
def test_citation_uses_utc_date() -> None:
    assert MAPBIOMAS.citation() == (
        "MapBiomas, Land use and land cover (Coleção 10). "
        "projects/mapbiomas-public/assets/brazil/lulc/v1, accessed 2026-12-01"
    )


def test_citation_without_version_and_default_timestamp() -> None:
    source = Provenance(source="IBGE", dataset="Biomas", uri="https://ibge.gov.br")
    assert source.citation().startswith("IBGE, Biomas. https://ibge.gov.br, accessed ")
    assert source.accessed_at.tzinfo is not None
    assert datetime.now(UTC) - source.accessed_at < timedelta(minutes=1)


def test_provenance_requires_timezone_and_non_empty_fields() -> None:
    with pytest.raises(ValidationError, match="timezone"):
        Provenance(source="IBGE", dataset="Biomas", uri="x", accessed_at=datetime(2026, 1, 1))
    with pytest.raises(ValidationError):
        Provenance(source="  ", dataset="Biomas", uri="x")


# --- class areas ----------------------------------------------------------------
def _table() -> ClassAreaTable:
    return ClassAreaTable.from_areas(
        "Land cover 2024",
        {15: 3_000_000.0, 3: 6_000_000.0, 33: 1_000_000.0},
        labels={3: "Formação Florestal", 15: "Pastagem"},
        colors={3: "#1f8d49", 15: "#edde8e"},
    )


def test_from_areas_converts_m2_to_ha_and_keeps_unlabeled_classes() -> None:
    table = _table()
    assert [(r.class_id, r.label, r.area_ha, r.color) for r in table.rows] == [
        (3, "Formação Florestal", 600.0, "#1f8d49"),
        (15, "Pastagem", 300.0, "#edde8e"),
        (33, "Class 33", 100.0, None),
    ]
    assert table.total_area_ha == pytest.approx(1000.0)


def test_fraction_and_sorting() -> None:
    table = _table()
    assert table.fraction(3) == pytest.approx(0.6)
    assert [r.class_id for r in table.sorted_by_area().rows] == [3, 15, 33]
    with pytest.raises(KeyError):
        table.fraction(99)


def test_fraction_of_an_all_zero_table_is_zero() -> None:
    table = ClassAreaTable(title="Empty", rows=(ClassArea(class_id=1, label="a", area_ha=0.0),))
    assert table.fraction(1) == 0.0


@pytest.mark.parametrize(
    "row",
    [
        {"class_id": 1, "label": "a", "area_ha": -1.0},
        {"class_id": 1, "label": "a", "area_ha": float("nan")},
        {"class_id": 1, "label": "", "area_ha": 1.0},
        {"class_id": 1, "label": "a", "area_ha": 1.0, "color": "green"},
    ],
)
def test_class_area_validation(row: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClassArea.model_validate(row)


def test_table_rejects_duplicated_classes() -> None:
    row = ClassArea(class_id=3, label="Formação Florestal", area_ha=1.0)
    with pytest.raises(ValidationError, match="Duplicated class_id"):
        ClassAreaTable(title="t", rows=(row, row))


# --- zonal statistics -------------------------------------------------------------
def _stats(**changes: float) -> dict[str, Any]:
    values: dict[str, Any] = {
        "variable": "slope",
        "unit": "%",
        "count": 1200,
        "minimum": 0.0,
        "p25": 3.1,
        "median": 7.9,
        "p75": 15.2,
        "maximum": 61.0,
        "mean": 10.4,
        "std": 8.7,
    }
    values.update(changes)
    return values


def test_zonal_stats_accepts_ordered_values() -> None:
    assert ZonalStats.model_validate(_stats()).median == 7.9


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"p25": 9.0}, "p25"),
        ({"mean": 70.0}, "mean"),
        ({"std": -1.0}, "greater than or equal"),
        ({"count": 0}, "greater than or equal"),
    ],
)
def test_zonal_stats_rejects_inconsistent_values(changes: dict[str, float], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ZonalStats.model_validate(_stats(**changes))


# --- analysis result ----------------------------------------------------------------
def test_analysis_result_round_trip() -> None:
    result = AnalysisResult(
        analysis="land_cover",
        unit_label="Juiz de Fora/MG",
        tables={"2024": _table()},
        stats={"slope": ZonalStats.model_validate(_stats())},
        provenance=(MAPBIOMAS,),
        warnings=("Collection 11 asset not confirmed; used Collection 10.",),
    )
    restored = AnalysisResult.model_validate_json(result.model_dump_json())
    assert restored == result
    assert restored.tables["2024"].total_area_ha == pytest.approx(1000.0)
