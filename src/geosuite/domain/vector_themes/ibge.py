"""The IBGE GeoServer that serves the BDiA maps: its address and how its layers are named.

The Banco de Dados de Informações Ambientais (BDiA) maps the whole country at
1:250,000 and publishes each theme as a WFS layer of the ``CREN`` workspace:

========================== ======================================= =================
Theme                      Layer                                   Class attribute
========================== ======================================= =================
soils                      ``CREN:PD_ORDEM`` (SiBCS orders)        ``legenda``
geomorphology              ``CREN:Geomorfologia_area_Brasil``      ``leg_sup``
vegetation                 ``CREN:vegetacao_area_brasil`` (2017)   ``legenda``
biomes                     ``CREN:lm_bioma_250``                   ``bioma``
========================== ======================================= =================

The attributes were read from the service itself (``DescribeFeatureType``).
The themes live in :mod:`~geosuite.domain.vector_themes.soils`,
:mod:`~geosuite.domain.vector_themes.geomorphology` and
:mod:`~geosuite.domain.vector_themes.vegetation` (vegetation and biomes).
"""

from __future__ import annotations

from typing import Final

from geosuite.domain.features import FeatureLayer, ServiceKind
from geosuite.domain.themes.base import DataSource
from geosuite.domain.vector_themes.base import WATER_COLOR, ColorRule

IBGE_CREN_WFS: Final = "https://geoservicos.ibge.gov.br/geoserver/CREN/ows"
BDIA_URL: Final = "https://bdiaweb.ibge.gov.br/"
LEGEND_ORDER: Final = r"\d+"
"""Digits that order the classes of the IBGE legends (``"3Ap - Pecuária"``)."""
WATER: Final = ColorRule(r"\bagua\b", WATER_COLOR)


def cren_layer(
    name: str, fields: tuple[str, ...], *, page_size: int, whole: bool = False
) -> FeatureLayer:
    """A layer of the ``CREN`` workspace, read with WFS.

    Example:
        >>> cren_layer("CREN:PD_ORDEM", ("legenda",), page_size=100).slug
        'cren-pd-ordem'
    """
    return FeatureLayer(
        service=ServiceKind.WFS,
        url=IBGE_CREN_WFS,
        name=name,
        fields=fields,
        page_size=page_size,
        whole=whole,
    )


def bdia_source(dataset: str, layer: FeatureLayer, edition: str = "1:250.000") -> DataSource:
    """The citation of a BDiA layer: IBGE, the dataset, its edition and the WFS request."""
    return DataSource(
        publisher="IBGE",
        dataset=dataset,
        edition=edition,
        uri=f"{layer.url}?service=WFS&typeNames={layer.name}",
        reference_url=BDIA_URL,
    )
