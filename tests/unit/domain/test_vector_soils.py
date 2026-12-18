"""What a polygon theme is, the BDiA layers of the IBGE GeoServer, the soils and their results."""

from __future__ import annotations

import pytest
from shapely.geometry import Point

from geosuite.domain.features import Feature, ServiceKind
from geosuite.domain.results import ClassArea, ClassAreaTable
from geosuite.domain.territory import UF, Municipality
from geosuite.domain.vector_themes.base import (
    MAX_MAP_CLASSES,
    OTHER_COLOR,
    QUALITATIVE,
    WATER_COLOR,
    ClassRule,
    ColorRule,
    VectorTheme,
    assign_colors,
)
from geosuite.domain.vector_themes.ibge import BDIA_URL, IBGE_CREN_WFS, bdia_source, cren_layer
from geosuite.domain.vector_themes.results import VectorThemeResult
from geosuite.domain.vector_themes.soils import SOILS

JUIZ_DE_FORA = Municipality(geocode="3136702", name="Juiz de Fora", uf=UF.MG)
WATER_BODY = "Corpo d\u00b4água continental"


def feature(**properties: object) -> Feature:
    return Feature(Point(-43.3, -21.7), properties)


def test_class_rule_tries_fields_in_order_and_strips_codes() -> None:
    rule = ClassRule(("legenda", "leg_sup"), strip=r"\d+")
    assert rule.name_of(feature(legenda="3Ap - Pecuária (pastagens)")) == (
        "Ap - Pecuária (pastagens)"
    )
    water = "Massa D\u00b4água"
    assert rule.name_of(feature(legenda="5", leg_sup=water)) == water
    assert rule.name_of(feature(legenda=None, leg_sup=None)) == "Sem informação"
    assert ClassRule(("x",), missing="Nada").name_of(feature()) == "Nada"
    with pytest.raises(ValueError, match="at least one attribute"):
        ClassRule(())


def test_palette_colors_go_only_to_unnamed_classes() -> None:
    water = ColorRule(r"\bagua\b", WATER_COLOR)
    names = [f"Classe {number}" for number in range(len(QUALITATIVE) + 1)]
    colors = assign_colors([*names[:2], "Massa d'água", *names[2:]], (water,))
    assert colors["Massa d'água"] == WATER_COLOR
    assert [colors[name] for name in names] == [*QUALITATIVE, QUALITATIVE[0]]
    assert water.matches(WATER_BODY)
    assert not water.matches("Aguaí")


@pytest.mark.parametrize(
    ("name", "color"),
    [
        ("Latossolo", "#d6604d"),
        ("Argissolo", "#f4a582"),
        ("Afloramentos Rochosos, Dunas e Áreas Urbanas", "#bdbdbd"),
        ("Massa d'água", WATER_COLOR),
    ],
)
def test_soil_colors_follow_the_sibcs_orders(name: str, color: str) -> None:
    assert SOILS.colors_for([name])[name] == color


def test_bdia_layers_and_sources() -> None:
    layer = cren_layer("CREN:lm_bioma_250", ("bioma",), page_size=10, whole=True)
    assert layer.service is ServiceKind.WFS
    assert layer.url == IBGE_CREN_WFS
    assert layer.whole
    source = bdia_source("Biomas do Brasil (BDiA)", layer)
    assert source.publisher == "IBGE"
    assert source.edition == "1:250.000"
    assert source.uri == f"{IBGE_CREN_WFS}?service=WFS&typeNames=CREN:lm_bioma_250"
    assert source.reference_url == BDIA_URL


def test_soils_read_the_orders_of_the_pedology() -> None:
    assert SOILS.layer.name == "CREN:PD_ORDEM"
    assert SOILS.layer.fields == ("legenda",)
    assert not SOILS.layer.whole
    assert SOILS.scale == 250_000
    assert SOILS.secondary is None
    assert any("1:5.000.000" in note[0] for note in SOILS.notes)


def test_secondary_needs_a_title() -> None:
    with pytest.raises(ValueError, match="secondary and secondary_title go together"):
        VectorTheme(
            key="x",
            title=("X", "X"),
            product=("X", "X"),
            classes_heading=("X", "X"),
            data_label=("X", "X"),
            source=SOILS.source,
            layer=SOILS.layer,
            classes=SOILS.classes,
            secondary=SOILS.classes,
            file_suffix=("x", "x"),
        )


def table(*areas: float) -> ClassAreaTable:
    return ClassAreaTable(
        title="soils",
        rows=tuple(
            ClassArea(class_id=number, label=f"Classe {number}", area_ha=area, color="#000000")
            for number, area in enumerate(areas, start=1)
        ),
    )


def test_vector_result_shares_and_dominant_class() -> None:
    result = VectorThemeResult(
        unit=JUIZ_DE_FORA,
        theme="soils",
        edition="1:250.000",
        scale=250_000,
        classes=table(600.0, 400.0),
        features_read=3,
        region_area_ha=1000.0,
    )
    assert result.mapped_area_ha == pytest.approx(1000.0)
    assert result.mapped_share == pytest.approx(1.0)
    dominant = result.dominant()
    assert dominant is not None
    assert dominant.label == "Classe 1"
    empty = result.model_copy(update={"classes": table()})
    assert empty.dominant() is None
    assert VectorThemeResult.model_validate_json(result.model_dump_json()) == result


def test_map_class_limit_and_other_color() -> None:
    assert MAX_MAP_CLASSES == 12
    assert OTHER_COLOR not in QUALITATIVE
