"""The ANA drainage theme: its two networks, the choice between them and its results."""

from __future__ import annotations

import pytest

from geosuite.domain.features import ServiceKind
from geosuite.domain.territory import UF, Municipality
from geosuite.domain.vector_themes.drainage import (
    BHO_5K,
    BHO_50K,
    FINE_MAX_AREA_KM2,
    HYDROGRAPHY,
    DrainageNetwork,
    DrainageTheme,
    choose_network,
)
from geosuite.domain.vector_themes.results import (
    DomainLength,
    DrainageResult,
    OrderLength,
    RiverLength,
)

JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)


def test_network_is_chosen_by_area() -> None:
    assert choose_network(FINE_MAX_AREA_KM2) is DrainageNetwork.FINE
    assert choose_network(FINE_MAX_AREA_KM2 + 1) is DrainageNetwork.COARSE
    assert HYDROGRAPHY.layer(DrainageNetwork.FINE) is BHO_5K
    assert HYDROGRAPHY.layer(DrainageNetwork.COARSE) is BHO_50K
    assert BHO_5K.service is ServiceKind.ARCGIS
    assert BHO_5K.max_offset_deg is None
    assert BHO_50K.max_offset_deg == pytest.approx(0.001)
    assert HYDROGRAPHY.source(DrainageNetwork.COARSE).edition == "BHO 2017 50k"
    fine, coarse = (HYDROGRAPHY.notes_for(network) for network in DrainageNetwork)
    assert fine[:-1] == coarse[:-1] == HYDROGRAPHY.notes
    assert "pelo menos 5 km²" in fine[-1][0]
    assert "at least 50 km²" in coarse[-1][1]


def test_drainage_theme_needs_every_network() -> None:
    with pytest.raises(ValueError, match="the 50k network needs a layer and a source"):
        DrainageTheme(
            key="x",
            title=("X", "X"),
            product=("X", "X"),
            data_label=("X", "X"),
            layers={DrainageNetwork.FINE: BHO_5K},
            sources={DrainageNetwork.FINE: HYDROGRAPHY.source(DrainageNetwork.FINE)},
            file_suffix=("x", "x"),
        )


def test_networks_without_notes_print_the_method_only() -> None:
    theme = DrainageTheme(
        key="x",
        title=("X", "X"),
        product=("X", "X"),
        data_label=("X", "X"),
        layers=HYDROGRAPHY.layers,
        sources=HYDROGRAPHY.sources,
        notes=HYDROGRAPHY.notes,
        file_suffix=("x", "x"),
    )
    assert theme.notes_for(DrainageNetwork.FINE) == HYDROGRAPHY.notes


def test_drainage_result_densities_and_orders() -> None:
    result = DrainageResult(
        unit=JUIZ_DE_FORA,
        theme="hydrography",
        edition="BHO 2017 5k",
        network="5k",
        length_km=150.0,
        springs=30,
        stretches=60,
        orders=(
            OrderLength(order=1, length_km=90.0, stretches=40),
            OrderLength(order=2, length_km=60.0, stretches=20),
            OrderLength(order=5, length_km=0.0, stretches=0),
        ),
        rivers=(RiverLength(name="Rio Paraibuna", length_km=40.0, order=2),),
        domains=(DomainLength(domain="Estadual", length_km=150.0),),
        region_area_ha=10_000.0,
    )
    assert result.area_km2 == pytest.approx(100.0)
    assert result.density_km_per_km2 == pytest.approx(1.5)
    assert result.springs_per_km2 == pytest.approx(0.3)
    assert result.max_order == 2
    assert result.order_share(1) == pytest.approx(0.6)
    assert result.order_share(7) == 0.0
    dry = result.model_copy(update={"length_km": 0.0, "orders": ()})
    assert dry.order_share(1) == 0.0
    assert dry.max_order == 0
    assert DrainageResult.model_validate_json(result.model_dump_json()) == result
