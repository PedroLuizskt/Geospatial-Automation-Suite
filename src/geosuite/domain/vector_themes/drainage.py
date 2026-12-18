"""The drainage network of the ANA (BHO 2017): stretches, lengths and springs.

The Base Hidrográfica Ottocodificada (BHO) cuts every watercourse into
stretches between confluences, oriented with the flow, each pointing at the
stretch downstream (``NUTRJUS``). The ANA serves two networks derived from the
multiscale BHO 2017 as ArcGIS REST layers with the same attributes:

* **5k** (``BHO2017_5K_TRECHODRENAGEM``): the watercourses that drain at
  least 5 km², for municipalities;
* **50k** (``BHO2017_50K_TRECHODRENAGEM``): the watercourses that drain at
  least 50 km², for states and other large units.

Both keep every stretch of federal domain. A **spring** is the upstream end of
a stretch that no other stretch drains into: the head of the network read, so
streams smaller than its threshold have none. The **drainage density** is the
length of the stretches inside the unit over its area; both measures compare
units read with the same network, not with a full 1:50,000 hydrography.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from geosuite.domain.features import FeatureLayer, ServiceKind
from geosuite.domain.themes.base import DataSource, Text

ANA_SPR: Final = "https://portal1.snirh.gov.br/arcgis/rest/services/SPR"
STRETCH_CODE: Final = "COTRECHO"
DOWNSTREAM: Final = "NUTRJUS"
RIVER_NAME: Final = "NORIOCOMP"
STRAHLER: Final = "NUSTRAHLER"
LENGTH_KM: Final = "NUCOMPTREC"
DOMAIN: Final = "DEDOMINIAL"
BHO_FIELDS: Final = (STRETCH_CODE, DOWNSTREAM, RIVER_NAME, STRAHLER, LENGTH_KM, DOMAIN)
FINE_MAX_AREA_KM2: Final = 20_000.0
"""Units up to this area read the 5k network; larger ones the 50k."""
COARSE_OFFSET_DEG: Final = 0.001
"""Generalization of the 50k lines on the server (about 100 m); lengths come from attributes."""
MAX_RIVERS: Final = 10
"""Named rivers listed in the report, longest first."""
MAX_ORDER: Final = 8
"""Strahler orders drawn with their own width; higher orders use the last one."""


class DrainageNetwork(StrEnum):
    """Edition of the BHO read for a unit."""

    FINE = "5k"
    COARSE = "50k"


def choose_network(area_km2: float) -> DrainageNetwork:
    """The 5k network for units up to :data:`FINE_MAX_AREA_KM2`, else the 50k.

    Example:
        >>> choose_network(1_436.0), choose_network(586_513.0)
        (<DrainageNetwork.FINE: '5k'>, <DrainageNetwork.COARSE: '50k'>)
    """
    return DrainageNetwork.FINE if area_km2 <= FINE_MAX_AREA_KM2 else DrainageNetwork.COARSE


def _layer(service: str, *, max_offset_deg: float | None) -> FeatureLayer:
    return FeatureLayer(
        service=ServiceKind.ARCGIS,
        url=f"{ANA_SPR}/{service}/MapServer/0",
        name=service,
        fields=BHO_FIELDS,
        page_size=1000,
        order_by="OBJECTID",
        max_offset_deg=max_offset_deg,
    )


BHO_5K: Final = _layer("BHO2017_5K_TRECHODRENAGEM", max_offset_deg=None)
BHO_50K: Final = _layer("BHO2017_50K_TRECHODRENAGEM", max_offset_deg=COARSE_OFFSET_DEG)


@dataclass(frozen=True, kw_only=True)
class DrainageTheme:
    """The drainage network report.

    Attributes:
        key: Catalog key and CLI name.
        title: Sheet title.
        product: Product name in the stamp.
        data_label: Row of the stamp that cites the data.
        layers: Layer of each network.
        sources: Publisher and edition of each network.
        notes: Method notes printed on the summary page.
        network_notes: Notes added for each network (what it keeps).
        file_suffix: End of the default file name.
    """

    key: str
    title: Text
    product: Text
    data_label: Text
    layers: dict[DrainageNetwork, FeatureLayer]
    sources: dict[DrainageNetwork, DataSource]
    notes: tuple[Text, ...] = ()
    network_notes: dict[DrainageNetwork, tuple[Text, ...]] = field(default_factory=dict)
    file_suffix: Text

    def __post_init__(self) -> None:
        """Every network needs a layer and a source."""
        for network in DrainageNetwork:
            if network not in self.layers or network not in self.sources:
                raise ValueError(f"{self.key}: the {network} network needs a layer and a source")

    def layer(self, network: DrainageNetwork) -> FeatureLayer:
        """Layer of ``network``."""
        return self.layers[network]

    def source(self, network: DrainageNetwork) -> DataSource:
        """Source of ``network``."""
        return self.sources[network]

    def notes_for(self, network: DrainageNetwork) -> tuple[Text, ...]:
        """Notes printed for ``network``: the method, then what the network keeps."""
        return self.notes + self.network_notes.get(network, ())


def _source(layer: FeatureLayer, edition: str) -> DataSource:
    return DataSource(
        publisher="ANA",
        dataset="Base Hidrográfica Ottocodificada, trechos de drenagem",
        edition=edition,
        uri=layer.url,
        reference_url="https://metadados.snirh.gov.br/",
    )


HYDROGRAPHY: Final = DrainageTheme(
    key="hydrography",
    title=("HIDROGRAFIA", "HYDROGRAPHY"),
    product=("Mapa da rede hidrográfica", "Drainage network map"),
    data_label=("Hidrografia", "Hydrography"),
    layers={DrainageNetwork.FINE: BHO_5K, DrainageNetwork.COARSE: BHO_50K},
    sources={
        DrainageNetwork.FINE: _source(BHO_5K, "BHO 2017 5k"),
        DrainageNetwork.COARSE: _source(BHO_50K, "BHO 2017 50k"),
    },
    notes=(
        (
            "Rede da Base Hidrográfica Ottocodificada 2017 da ANA: trechos entre confluências, "
            "orientados pelo fluxo, com a ordem de Strahler de cada um.",
            "Network of the ANA Ottocoded Hydrographic Base 2017: stretches between "
            "confluences, oriented with the flow, each with its Strahler order.",
        ),
        (
            "Nascentes: início dos trechos em que nenhum outro trecho deságua, contadas quando "
            "ficam dentro da unidade. São as cabeceiras da rede lida, não todas as nascentes "
            "do terreno.",
            "Springs: the start of the stretches no other stretch flows into, counted when "
            "they lie inside the unit. They are the heads of the network read, not every "
            "spring on the ground.",
        ),
        (
            "Comprimento: atributo NUCOMPTREC da ANA, na proporção do trecho dentro da unidade. "
            "Densidade de drenagem = comprimento / área.",
            "Length: the ANA NUCOMPTREC attribute, in proportion to the part of the stretch "
            "inside the unit. Drainage density = length / area.",
        ),
        (
            "Sem os cursos menores, densidade e nascentes ficam abaixo das de toda a "
            "hidrografia 1:50.000 e não se classificam pelas faixas de Villela e Mattos (1975), "
            "feitas para redes completas: servem para comparar unidades lidas com a mesma rede.",
            "Without the smaller streams, density and springs stay below those of the full "
            "1:50,000 hydrography and are not classified by the Villela and Mattos (1975) "
            "ranges, made for complete networks: they compare units read with the same network.",
        ),
    ),
    network_notes={
        DrainageNetwork.FINE: (
            (
                "A BHO 2017 5k contém os cursos d'água com área de drenagem de pelo menos "
                "5 km² e todos os trechos de domínio federal.",
                "BHO 2017 5k holds the watercourses draining at least 5 km² and every "
                "federal stretch.",
            ),
        ),
        DrainageNetwork.COARSE: (
            (
                "A BHO 2017 50k contém apenas os cursos d'água com área de drenagem de pelo "
                "menos 50 km² e os trechos de domínio federal; as linhas vêm generalizadas pelo "
                "servidor (cerca de 100 m).",
                "BHO 2017 50k holds only the watercourses draining at least 50 km² and the "
                "federal stretches; lines come generalized by the server (about 100 m).",
            ),
        ),
    },
    file_suffix=("hidrografia", "hydrography"),
)
