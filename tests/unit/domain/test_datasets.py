from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from geosuite.domain.datasets import (
    ClassificationDataset,
    ClassLegend,
    LegendClass,
    legend_from_rows,
)

LEGEND = legend_from_rows(
    "Test legend",
    {
        3: ("Formação Florestal", "Forest Formation", "#1f8d49", 1),
        15: ("Pastagem", "Pasture", "#edde8e", 14),
    },
    {1: ("Floresta", "Forest", "#1f8d49"), 14: ("Agropecuária", "Farming", "#ffefc3")},
)


def dataset(**changes: object) -> ClassificationDataset:
    fields: dict[str, object] = {
        "key": "test-lulc",
        "publisher": "Publisher",
        "title": "Land cover",
        "edition": "Edition 1",
        "asset_id": "projects/test/assets/lulc",
        "band_template": "classification_{year}",
        "first_year": 1985,
        "last_year": 2025,
        "scale_m": 30.0,
        "legend": LEGEND,
        "license": "CC BY 4.0",
    }
    fields.update(changes)
    return ClassificationDataset.model_validate(fields)


def test_legend_lookups() -> None:
    assert 3 in LEGEND
    assert 1 not in LEGEND  # a level-1 group, not a pixel class
    assert "3" not in LEGEND
    assert LEGEND.name(15, "pt") == "Pastagem"
    assert LEGEND.name(15, "en") == "Pasture"
    assert LEGEND.name(1, "en") == "Forest"
    assert LEGEND.name(99, "pt") == "Classe 99"
    assert LEGEND.name(99, "en") == "Class 99"
    assert LEGEND.color(3) == "#1f8d49"
    assert LEGEND.color(99) == "#bdbdbd"
    assert LEGEND.color(99, "#000000") == "#000000"
    group = LEGEND.group_of(15)
    assert group is not None
    assert group.id == 14
    assert LEGEND.group_of(99) is None
    assert LEGEND.get(99) is None
    assert LEGEND.palette() == {3: "#1f8d49", 15: "#edde8e"}
    assert LEGEND.names("en") == {3: "Forest Formation", 15: "Pasture"}


def test_legend_rejects_repeated_ids_and_orphans() -> None:
    forest = LegendClass(id=1, name_pt="Floresta", name_en="Forest", color="#1f8d49", group=1)
    item = LegendClass(id=3, name_pt="A", name_en="A", color="#000000", group=1)
    with pytest.raises(ValidationError, match="unique"):
        ClassLegend(title="x", classes=(item, item), groups=(forest,))
    orphan = LegendClass(id=4, name_pt="B", name_en="B", color="#000000", group=7)
    with pytest.raises(ValidationError, match=r"without a level-1 group: \[4\]"):
        ClassLegend(title="x", classes=(item, orphan), groups=(forest,))
    with pytest.raises(ValidationError):
        LegendClass(id=3, name_pt="A", name_en="A", color="green", group=1)


def test_dataset_years_and_bands() -> None:
    edition = dataset()
    assert list(edition.years) == list(range(1985, 2026))
    assert edition.band(2000) == "classification_2000"
    with pytest.raises(ValueError, match="maps 1985-2025, not 1984"):
        edition.band(1984)
    assert edition.default_years() == (1985, 1995, 2005, 2015, 2025)
    assert dataset(last_year=2015).default_years() == (1985, 1995, 2005, 2015)
    assert dataset(last_year=2020).default_years() == (1985, 1995, 2005, 2015, 2020)
    with pytest.raises(ValidationError, match="first_year"):
        dataset(first_year=2030)
    with pytest.raises(ValidationError):
        dataset(band_template="classification")


@pytest.mark.parametrize(
    ("spec", "years"),
    [
        ("2020", (2020,)),
        ("1985, 2000 ,2025", (1985, 2000, 2025)),
        ("2015-2018", (2015, 2016, 2017, 2018)),
        ("1985-2025:20", (1985, 2005, 2025)),
        ("1985 - 1995 : 5", (1985, 1990, 1995)),
        ("last", (2025,)),
        ("default", (1985, 1995, 2005, 2015, 2025)),
        ("DEFAULT,2020", (1985, 1995, 2005, 2015, 2020, 2025)),
        ("2025,,2025", (2025,)),
    ],
)
def test_parse_years(spec: str, years: tuple[int, ...]) -> None:
    assert dataset().parse_years(spec) == years


def test_parse_all_years() -> None:
    assert len(dataset().parse_years("all")) == 41


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("", "No year given"),
        (" , ", "No year given"),
        ("20x0", "Invalid year '20x0'"),
        ("2020-2010", "Invalid year range '2020-2010'"),
        ("2010-2020:0", "Invalid year range"),
        ("1980,2030", "not available: 1980, 2030"),
    ],
)
def test_parse_years_rejects_bad_specs(spec: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        dataset().parse_years(spec)


def test_provenance_cites_the_asset() -> None:
    accessed = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    provenance = dataset().provenance(accessed)
    assert provenance.source == "Publisher"
    assert provenance.dataset == "Land cover"
    assert provenance.version == "Edition 1"
    assert provenance.uri == "projects/test/assets/lulc"
    assert provenance.license == "CC BY 4.0"
    assert provenance.accessed_at == accessed
    assert dataset().provenance().accessed_at.tzinfo is not None
