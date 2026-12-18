"""Layers of feature services, the features they return and the box of a request."""

from __future__ import annotations

import math

import pytest
from shapely.geometry import Point

from geosuite.domain.features import Feature, FeatureLayer, ServiceKind, request_box

WFS = "https://geoservicos.ibge.gov.br/geoserver/CREN/ows"


def feature(**properties: object) -> Feature:
    return Feature(Point(-43.3, -21.7), properties)


def test_layer_slug_and_validation() -> None:
    layer = FeatureLayer(ServiceKind.WFS, WFS, "CREN:PD_ORDEM", ("legenda",))
    assert layer.slug == "cren-pd-ordem"
    assert layer.geometry_field == "geom"
    with pytest.raises(ValueError, match="page_size must be positive"):
        FeatureLayer(ServiceKind.WFS, WFS, "x", ("a",), page_size=0)
    with pytest.raises(ValueError, match="at least one attribute"):
        FeatureLayer(ServiceKind.WFS, WFS, "x", ())
    with pytest.raises(ValueError, match="max_offset_deg must be positive"):
        FeatureLayer(ServiceKind.ARCGIS, WFS, "x", ("a",), max_offset_deg=0)


def test_feature_text_number_and_integer() -> None:
    item = feature(
        legenda=" Latossolo ",
        blank="  ",
        code="54801",
        length=19.381,
        flag=True,
        nan=math.nan,
        word="abc",
        nested=[1],
    )
    assert item.text("legenda") == "Latossolo"
    assert item.text("blank") is None
    assert item.text("missing") is None
    assert item.number("length") == pytest.approx(19.381)
    assert item.integer("code") == 54801
    assert item.integer("length") is None
    for name in ("flag", "nan", "word", "nested", "missing"):
        assert item.number(name) is None
        assert item.integer(name) is None


def test_request_box_rounds_outwards() -> None:
    assert request_box((-43.68761, -21.94402, -43.15319, -21.55107)) == (
        -43.6877,
        -21.9441,
        -43.1531,
        -21.551,
    )
    assert request_box((-43.5, -21.5, -43.4, -21.4)) == (-43.5, -21.5, -43.4, -21.4)
