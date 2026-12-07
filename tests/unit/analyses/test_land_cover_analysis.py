from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from shapely.geometry import box

from geosuite.analyses.land_cover import LandCoverAnalysis
from geosuite.domain.aoi import AOI
from geosuite.domain.catalog import land_cover_dataset
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import CustomArea
from geosuite.exceptions import EarthEngineError
from geosuite.testing import FakeEarthEngineGateway

DATASET = land_cover_dataset()
GEOGRAPHIC = box(-43.5, -21.9, -43.4, -21.8)
BOUNDARY = Provenance(
    source="IBGE",
    dataset="Malha",
    uri="https://servicodados.ibge.gov.br",
    accessed_at=datetime(2026, 12, 4, tzinfo=UTC),
)

AOI_BOX = AOI(unit=CustomArea(name="Gleba"), geometry=GEOGRAPHIC, provenance=BOUNDARY)
TOTAL_M2 = AOI_BOX.area_ha() * 10_000  # the fake areas are shares of the box's geodesic area


def gateway(**changes: object) -> FakeEarthEngineGateway:
    areas = {
        "classification_1985": {3: 0.5 * TOTAL_M2, 15: 0.5 * TOTAL_M2},
        "classification_2025": {3: 0.4 * TOTAL_M2, 15: 0.5 * TOTAL_M2, 24: 0.1 * TOTAL_M2},
    }
    transitions = {
        ("classification_1985", "classification_2025"): {
            (3, 3): 0.4 * TOTAL_M2,
            (3, 24): 0.1 * TOTAL_M2,
            (15, 15): 0.5 * TOTAL_M2,
        }
    }
    fake = FakeEarthEngineGateway(areas, transitions)
    for name, value in changes.items():
        setattr(fake, name, value)
    return fake


def test_areas_transitions_and_provenance() -> None:
    fake = gateway()
    result = LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [2025, 1985, 2025])
    assert result.years == (1985, 2025)
    assert result.dataset == DATASET.key
    assert result.edition == "Coleção 11"
    assert result.area_ha(2025, 24) == pytest.approx(0.1 * AOI_BOX.area_ha())
    assert result.table(2025).rows[0].label == "Forest Formation"
    assert result.transition_years == (1985, 2025)
    assert [(t.from_id, t.to_id) for t in result.transitions] == [(15, 15), (3, 3), (3, 24)]
    assert result.changed_area_ha() == pytest.approx(0.1 * AOI_BOX.area_ha())
    assert result.region_area_ha == pytest.approx(AOI_BOX.area_ha())
    assert result.provenance[0] == BOUNDARY
    assert result.provenance[1].uri == DATASET.asset_id
    assert result.warnings == ()
    assert [call.method for call in fake.calls] == ["class_areas", "transition_areas"]
    assert fake.calls[0].bands == ("classification_1985", "classification_2025")
    assert fake.calls[0].label == "Gleba"
    assert LandCoverAnalysis(fake, DATASET).dataset is DATASET


def test_a_single_year_has_no_transitions() -> None:
    fake = gateway()
    result = LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [2025])
    assert result.transitions == ()
    assert result.transition_years is None
    assert [call.method for call in fake.calls] == ["class_areas"]


def test_transitions_can_be_skipped() -> None:
    fake = gateway()
    result = LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [1985, 2025], transitions=False)
    assert result.transition_years is None
    assert len(fake.calls) == 1


def test_missing_pairs_give_no_transitions() -> None:
    fake = gateway(transitions={})
    result = LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [1985, 2025])
    assert result.transitions == ()
    assert result.transition_years == (1985, 2025)


def test_gaps_and_unknown_classes_become_warnings(caplog: pytest.LogCaptureFixture) -> None:
    fake = gateway(areas={"classification_2025": {3: 0.9 * TOTAL_M2, 99: 0.01 * TOTAL_M2}})
    with caplog.at_level(logging.WARNING, logger="geosuite"):
        result = LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [2025])
    assert result.warnings == (
        "2025: only 91.0% of the area has a class (coast, borders or no valid observation)",
        "Classes not in the Coleção 11 legend: 99",
    )
    assert "Gleba: 2025: only 91.0%" in caplog.text


def test_years_outside_the_edition_and_empty_lists_are_rejected() -> None:
    analysis = LandCoverAnalysis(gateway(), DATASET)
    with pytest.raises(ValueError, match="maps 1985-2025, not 1984"):
        analysis.run(AOI_BOX, [1984])
    with pytest.raises(ValueError, match="at least one year"):
        analysis.run(AOI_BOX, [])


def test_gateway_errors_propagate() -> None:
    fake = gateway(error=EarthEngineError("quota"))
    with pytest.raises(EarthEngineError, match="quota"):
        LandCoverAnalysis(fake, DATASET).run(AOI_BOX, [2025])


def test_projected_boundaries_are_sent_in_geographic_coordinates() -> None:
    projected = AOI_BOX.to_crs("EPSG:31983")
    fake = gateway()
    LandCoverAnalysis(fake, DATASET).run(projected, [2025])
    bounds = fake.calls[0].bounds
    assert bounds == pytest.approx((-43.5, -21.9, -43.4, -21.8), abs=1e-6)
