"""Themes declared in a CAR property, from the WFS of the public consultation.

``https://consulta.car.gov.br/geoserver/ows`` publishes, in the
``consulta_publica`` workspace, one layer per declared theme (native
vegetation, consolidated area, Legal Reserve, every kind of APP and of the
features that generate it). Every feature carries ``cod_imovel``, the SICAR
theme name (``temas_ambientais``) and its declared area (``nu_area_imovel``),
which match the zip of the portal to the fourth decimal (ADR 0001).

:class:`ConsultaThemes` asks for six layers per request, each with
``cod_imovel IN ('<code>')``, as the QGIS plugin "Consulta SICAR" 1.0.1 does
(WFS 1.0.0 takes several ``typeName`` with one CQL filter each). The layer of a
feature is the prefix of its id (``vegetacao_nativa.<uuid>``) and sets its
:class:`~geosuite.domain.car.ThemeGroup`.

Example:
    >>> from geosuite.adapters.cache import DiskCache  # doctest: +SKIP
    >>> from geosuite.adapters.http import HttpClient  # doctest: +SKIP
    >>> with HttpClient() as http:  # doctest: +SKIP
    ...     themes = ConsultaThemes(http, DiskCache(Path("cache")))
    ...     [f.name for f in themes.themes(code).features][:2]
    ['Remanescente de Vegetação Nativa', 'Reserva Legal Proposta']
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Final

from geosuite.adapters.http import HttpGetter
from geosuite.adapters.sicar.records import CRS, SICAR_PUBLISHER, PageReader, cql_literal, polygonal
from geosuite.domain.car import (
    CarSource,
    CarThemeFeature,
    CarThemes,
    ThemeGroup,
    car_unit,
    clean_text,
    parse_number,
    theme_group,
)
from geosuite.domain.provenance import Provenance
from geosuite.log import get_logger
from geosuite.ports import Cache, CachePolicy

log = get_logger(__name__)

CONSULTA_WFS: Final = "https://consulta.car.gov.br/geoserver/ows"
WORKSPACE: Final = "consulta_publica"
WFS_VERSION: Final = "1.0.0"
BATCH: Final = 6
"""Layers per request, as the plugin asks (the URL stays short)."""
DATASET: Final = "Temas ambientais do imóvel (consulta pública)"

_APP_SOURCES: Final = (
    "rio_ate_10",
    "rio_10_a_50",
    "rio_50_a_200",
    "rio_200_a_600",
    "rio_acima_600",
    "nascente_olho_dagua",
    "lago_natural",
    "vereda",
)
"""Features whose APP has a stepped band to restore in consolidated areas (art. 61-A)."""
_WATER_SOURCES: Final = (
    "manguezal",
    "banhado",
    "restinga",
    "reservatorio_artificial_decorrente_barramento",
    "reservatorio_geracao_energia_ate_24_08_2001",
)
"""Other water features and ecosystems that generate APP (no stepped band)."""
_RELIEF_SOURCES: Final = (
    "area_topo_morro",
    "borda_chapada",
    "area_declividade_maior_45",
    "area_altitude_superior_1800",
)
"""Relief that generates APP."""

THEME_LAYERS: Final[tuple[tuple[str, ThemeGroup], ...]] = (
    ("vegetacao_nativa", ThemeGroup.NATIVE_VEGETATION),
    ("area_consolidada", ThemeGroup.CONSOLIDATED),
    ("area_pousio", ThemeGroup.FALLOW),
    ("arl_averbada", ThemeGroup.LEGAL_RESERVE),
    ("arl_proposta", ThemeGroup.LEGAL_RESERVE),
    ("arl_aprovada_nao_averbada", ThemeGroup.LEGAL_RESERVE),
    ("area_servidao_administrativa_total", ThemeGroup.EASEMENT),
    ("area_uso_restrito_declividade_25_a_45", ThemeGroup.RESTRICTED_USE),
    ("area_uso_restrito_pantaneira", ThemeGroup.RESTRICTED_USE),
    *(
        item
        for source in _APP_SOURCES
        for item in (
            (source, ThemeGroup.WATER),
            (f"app_{source}", ThemeGroup.APP),
            (f"app_escadinha_{source}", ThemeGroup.APP_TO_RESTORE),
        )
    ),
    *(
        item
        for source in _WATER_SOURCES
        for item in ((source, ThemeGroup.WATER), (f"app_{source}", ThemeGroup.APP))
    ),
    *(
        item
        for source in _RELIEF_SOURCES
        for item in ((source, ThemeGroup.RELIEF), (f"app_{source}", ThemeGroup.APP))
    ),
)
"""The 51 theme layers of ``consulta_publica`` and what each means (probed 2026-12-30)."""
GROUP_OF: Final[dict[str, ThemeGroup]] = dict(THEME_LAYERS)


def theme_feature(raw: Any) -> CarThemeFeature | None:
    """A theme polygon from a GeoJSON feature; ``None`` without a readable geometry.

    The group comes from the layer of the feature (the prefix of its id),
    or from its theme name when the layer is unknown.
    """
    if not isinstance(raw, dict):
        return None
    geometry = polygonal(raw.get("geometry"))
    if geometry is None:
        return None
    properties = raw.get("properties") or {}
    layer = str(raw.get("id") or "").split(".", 1)[0]
    name = clean_text(properties.get("temas_ambientais"))
    group = GROUP_OF.get(layer) or (theme_group(name) if name else None)
    if group is None:
        return None
    return CarThemeFeature(
        name=name or group.words[0],
        group=group,
        geometry=geometry,
        declared_ha=parse_number(properties.get("nu_area_imovel")),
    )


class ConsultaThemes:
    """:class:`~geosuite.ports.CarThemeSource` over the public consultation WFS."""

    def __init__(
        self,
        http: HttpGetter,
        cache: Cache,
        *,
        policy: CachePolicy = CachePolicy.DEFAULT,
        url: str = CONSULTA_WFS,
        batch: int = BATCH,
    ) -> None:
        """Prepare the source.

        Args:
            http: Client used for downloads.
            cache: Stores each answer, compressed, with the regular lifetime.
            policy: Cache behaviour (default, refresh or offline).
            url: WFS endpoint.
            batch: Theme layers per request.
        """
        if batch < 1:
            raise ValueError("batch must be positive")
        self._pages = PageReader(http, cache, namespace="sicar/temas", policy=policy)
        self._url = url
        self._batch = batch

    @staticmethod
    def params(layers: Sequence[str], code: str) -> dict[str, str]:
        """Query parameters of one ``GetFeature`` for several theme layers."""
        cql = f"cod_imovel IN ({cql_literal(code)})"
        return {
            "service": "WFS",
            "version": WFS_VERSION,
            "request": "GetFeature",
            "typeName": ",".join(f"{WORKSPACE}:{layer}" for layer in layers),
            "outputFormat": "application/json",
            "srsName": CRS,
            "CQL_FILTER": ";".join([cql] * len(layers)),
        }

    def themes(self, code: str) -> CarThemes:
        """Every declared theme of the property (see :class:`~geosuite.ports.CarThemeSource`).

        Raises:
            AOINotFoundError: If ``code`` is not a valid CAR code.
            DataSourceError: If a request fails.
        """
        unit = car_unit(code)
        layers = [layer for layer, _ in THEME_LAYERS]
        batches = [layers[i : i + self._batch] for i in range(0, len(layers), self._batch)]
        found: list[CarThemeFeature] = []
        stored: list[datetime] = []
        unreadable = 0
        for number, batch in enumerate(batches, start=1):
            what = f"SICAR themes of {unit.car_code} [{number}/{len(batches)}]"
            page = self._pages.page(self._url, self.params(batch, unit.car_code), what)
            stored.append(page.stored_at)
            for raw in page.features:
                item = theme_feature(raw)
                if item is None:
                    unreadable += 1
                else:
                    found.append(item)
        if unreadable:
            log.warning("SICAR themes of %s: %d feature(s) left out", unit.car_code, unreadable)
        log.info(
            "SICAR themes of %s: %d polygon(s) in %d theme(s)",
            unit.car_code,
            len(found),
            len({item.name for item in found}),
        )
        return CarThemes(
            code=unit.car_code,
            features=tuple(found),
            provenance=Provenance(
                source=SICAR_PUBLISHER,
                dataset=DATASET,
                uri=f"{self._url}?service=WFS&typeName={WORKSPACE}:<tema>",
                accessed_at=min(stored),
            ),
            source=CarSource.WFS,
        )
