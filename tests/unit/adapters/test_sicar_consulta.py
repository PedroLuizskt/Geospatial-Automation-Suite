"""Themes of a property from the public consultation WFS, replayed from answers of 2026-12-30.

``tests/fixtures/sicar/consulta_temas_mg_3121605_lote{1,2}.geojson`` are the
answers to the first two batches of layers for MG-3121605-0C5F... (attributes
and ids kept, polygons simplified to about 30 m); the other batches were empty.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from shapely.geometry import box, mapping

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import QueryParams
from geosuite.adapters.sicar.consulta import (
    CONSULTA_WFS,
    THEME_LAYERS,
    WORKSPACE,
    ConsultaThemes,
    theme_feature,
)
from geosuite.domain.car import CarSource, ThemeGroup
from geosuite.exceptions import AOINotFoundError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sicar"
CODE = "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
BATCHES = {
    "consulta_publica:vegetacao_nativa": (
        FIXTURES / "consulta_temas_mg_3121605_lote1.geojson"
    ).read_bytes(),
    "consulta_publica:area_servidao_administrativa_total": (
        FIXTURES / "consulta_temas_mg_3121605_lote2.geojson"
    ).read_bytes(),
}
EMPTY = json.dumps({"type": "FeatureCollection", "features": []}).encode()


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def get_bytes(self, url: str, *, params: QueryParams | None = None) -> bytes:
        assert url == CONSULTA_WFS
        query = dict(params or {})
        self.calls.append(query)
        first = str(query["typeName"]).split(",", 1)[0]
        return BATCHES.get(first, EMPTY)


@pytest.fixture
def cache(tmp_path: Path) -> DiskCache:
    return DiskCache(tmp_path / "cache")


def test_the_51_layers_are_asked_six_at_a_time_like_the_plugin(cache: DiskCache) -> None:
    http = FakeHttp()
    ConsultaThemes(http, cache).themes(CODE)
    assert len(THEME_LAYERS) == 51
    assert len(http.calls) == 9
    first = http.calls[0]
    layers = str(first["typeName"]).split(",")
    assert layers[0] == f"{WORKSPACE}:vegetacao_nativa"
    assert len(layers) == 6
    assert first["CQL_FILTER"] == ";".join([f"cod_imovel IN ('{CODE}')"] * 6)
    assert first["version"] == "1.0.0"
    assert first["srsName"] == "EPSG:4674"
    assert len(str(http.calls[-1]["typeName"]).split(",")) == 3


def test_each_theme_keeps_its_sicar_name_group_and_declared_area(cache: DiskCache) -> None:
    themes = ConsultaThemes(FakeHttp(), cache).themes(CODE.lower())
    found = [(item.name, item.group, item.declared_ha) for item in themes.features]
    assert found == [
        ("Remanescente de Vegetação Nativa", ThemeGroup.NATIVE_VEGETATION, 35534.5556),
        ("Reserva Legal Proposta", ThemeGroup.LEGAL_RESERVE, 7364.7226),
        ("Curso d'água natural de até 10 metros", ThemeGroup.WATER, 1.2544),
        (
            "Área de Preservação Permanente de Rios até 10 metros",
            ThemeGroup.APP,
            11.1632,
        ),
        (
            "Área de Preservação Permanente de Rios até 10 metros",
            ThemeGroup.APP,
            7.8079,
        ),
    ]
    assert themes.code == CODE
    assert themes.source is CarSource.WFS
    assert themes.provenance.dataset == "Temas ambientais do imóvel (consulta pública)"
    assert themes.provenance.uri.startswith(CONSULTA_WFS)


def test_themes_are_cached(cache: DiskCache) -> None:
    http = FakeHttp()
    ConsultaThemes(http, cache).themes(CODE)
    ConsultaThemes(http, cache).themes(CODE)
    assert len(http.calls) == 9


def test_an_unknown_layer_is_grouped_by_its_theme_name() -> None:
    raw = {
        "id": "nova_camada.1",
        "geometry": mapping(box(0, 0, 1, 1)),
        "properties": {"temas_ambientais": "Reserva Legal Averbada"},
    }
    item = theme_feature(raw)
    assert item is not None
    assert item.group is ThemeGroup.LEGAL_RESERVE
    assert item.declared_ha is None


def test_a_known_layer_without_a_name_is_named_after_its_group() -> None:
    raw = {"id": "arl_averbada.7", "geometry": mapping(box(0, 0, 1, 1)), "properties": None}
    item = theme_feature(raw)
    assert item is not None
    assert item.name == "Reserva Legal (RL)"


@pytest.mark.parametrize(
    "raw",
    [
        "not a feature",
        {"id": "vegetacao_nativa.1", "geometry": None, "properties": {}},
        {"id": "x.1", "geometry": mapping(box(0, 0, 1, 1)), "properties": {}},
        {
            "id": "x.2",
            "geometry": mapping(box(0, 0, 1, 1)),
            "properties": {"temas_ambientais": "APP Total"},
        },
    ],
)
def test_features_that_cannot_be_used_are_left_out(raw: object) -> None:
    assert theme_feature(raw) is None


def test_left_out_features_are_counted_in_a_warning(
    cache: DiskCache, caplog: pytest.LogCaptureFixture
) -> None:
    class Broken(FakeHttp):
        def get_bytes(self, url: str, *, params: QueryParams | None = None) -> bytes:
            del url, params
            bad = {"type": "Feature", "id": "vegetacao_nativa.1", "geometry": None}
            return json.dumps({"type": "FeatureCollection", "features": [bad]}).encode()

    with caplog.at_level(logging.WARNING, logger="geosuite"):
        themes = ConsultaThemes(Broken(), cache, batch=51).themes(CODE)
    assert themes.features == ()
    assert "1 feature(s) left out" in caplog.text


def test_the_batch_must_be_positive_and_the_code_valid(cache: DiskCache) -> None:
    with pytest.raises(ValueError, match="batch must be positive"):
        ConsultaThemes(FakeHttp(), cache, batch=0)
    with pytest.raises(AOINotFoundError, match="Invalid CAR code"):
        ConsultaThemes(FakeHttp(), cache).themes("nope")
