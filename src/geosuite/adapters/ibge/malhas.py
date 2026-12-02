"""Official boundaries from the IBGE API de Malhas (v3), as GeoJSON in SIRGAS 2000.

``GET /api/v3/malhas/{resource}/{id}?formato=application/vnd.geo+json&qualidade=...``
returns a FeatureCollection whose features carry the unit code in ``codarea``.
The coordinates are longitude/latitude on SIRGAS 2000 (EPSG:4674), the datum
of the official Brazilian mesh, so no reprojection happens on the way in.

``qualidade`` trades detail for size. ``maxima`` is the default here because the
boundary feeds area statistics: simplified outlines shift municipal areas by
whole percentage points along irregular rivers and ridges.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Any, Final

import httpx
import shapely
from shapely.geometry import shape

from geosuite.adapters.http import HttpGetter
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal, to_polygonal
from geosuite.domain.aoi import AOI
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import Municipality, Region, State
from geosuite.exceptions import DataSourceError, GeometryError
from geosuite.ports import BoundaryUnit, Cache, CacheKey, CachePolicy

MALHAS_URL: Final = "https://servicodados.ibge.gov.br/api/v3/malhas"
GEOJSON_MEDIA_TYPE: Final = "application/vnd.geo+json"
SOURCE: Final = "IBGE - API de Malhas v3"

_DATASETS: Final[dict[str, str]] = {
    "regioes": "Malha das Grandes Regiões",
    "estados": "Malha estadual",
    "municipios": "Malha municipal",
}


class MeshQuality(StrEnum):
    """Level of detail of the IBGE mesh (``qualidade`` query parameter)."""

    MINIMA = "minima"
    INTERMEDIARIA = "intermediaria"
    MAXIMA = "maxima"


def _resource(unit: BoundaryUnit) -> tuple[str, str]:
    """Return the API resource and identifier for a unit."""
    match unit:
        case Region():
            return "regioes", unit.code
        case State():
            return "estados", unit.code
        case Municipality():
            return "municipios", unit.code
    raise TypeError(f"IBGE meshes cover regions, states and municipalities, not {unit!r}")


def parse_mesh(payload: bytes, expected_code: str) -> Polygonal:
    """Parse a mesh FeatureCollection into one valid (Multi)Polygon.

    Args:
        payload: Raw GeoJSON body.
        expected_code: Code the features must carry in ``codarea``, when present.

    Returns:
        The union of every feature geometry, repaired if needed.

    Raises:
        DataSourceError: If the body is not a FeatureCollection with at least one
            polygonal feature, or a feature belongs to another unit.
    """
    try:
        collection: Any = json.loads(payload)
    except ValueError as exc:
        raise DataSourceError(f"IBGE Malhas answered invalid JSON: {exc}") from exc
    if not isinstance(collection, dict) or collection.get("type") != "FeatureCollection":
        raise DataSourceError("IBGE Malhas did not return a GeoJSON FeatureCollection")
    features = collection.get("features")
    if not isinstance(features, list) or not features:
        raise DataSourceError(f"IBGE Malhas returned no feature for code {expected_code}")
    geometries = []
    for feature in features:
        code = str((feature.get("properties") or {}).get("codarea", expected_code))
        if code != expected_code:
            raise DataSourceError(
                f"IBGE Malhas returned the boundary of {code} when {expected_code} was requested"
            )
        try:
            geometries.append(shape(feature["geometry"]))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise DataSourceError(
                f"IBGE Malhas returned an invalid geometry for code {expected_code}: {exc}"
            ) from exc
    try:
        return to_polygonal(shapely.union_all(geometries))
    except GeometryError as exc:
        raise DataSourceError(f"IBGE Malhas boundary of {expected_code} has no area") from exc


class IbgeMalhas:
    """:class:`~geosuite.ports.BoundaryProvider` backed by the IBGE API de Malhas."""

    def __init__(
        self,
        http: HttpGetter,
        cache: Cache,
        *,
        quality: MeshQuality = MeshQuality.MAXIMA,
        policy: CachePolicy = CachePolicy.DEFAULT,
        base_url: str = MALHAS_URL,
    ) -> None:
        """Prepare the provider; each boundary is downloaded on first use.

        Args:
            http: Client used for downloads.
            cache: Cache that stores the raw GeoJSON.
            quality: Mesh detail; ``MAXIMA`` keeps official areas.
            policy: Cache behaviour (default, refresh or offline).
            base_url: API root; override only in tests.
        """
        self._http = http
        self._cache = cache
        self._quality = quality
        self._policy = policy
        self._base_url = base_url.rstrip("/")

    @property
    def quality(self) -> MeshQuality:
        """Mesh detail requested from the API."""
        return self._quality

    def boundary(self, unit: BoundaryUnit) -> AOI:
        """Return ``unit`` with its official boundary in SIRGAS 2000.

        Args:
            unit: A region, state or municipality.

        Returns:
            The area of interest, with provenance pointing at the exact request.

        Raises:
            DataSourceError: If the download fails or the payload is not a mesh.
        """
        resource, code = _resource(unit)
        url = f"{self._base_url}/{resource}/{code}"
        params = {"formato": GEOJSON_MEDIA_TYPE, "qualidade": self._quality.value}
        key = CacheKey(
            "ibge/malhas",
            {"resource": resource, "code": code, **params},
            version="1",
            suffix=".geojson",
        )
        payload = self._cache.fetch(
            key,
            lambda: self._http.get_bytes(url, params=params),
            policy=self._policy,
            label=f"IBGE boundary of {unit.label}",
        )
        provenance = Provenance(
            source=SOURCE,
            dataset=_DATASETS[resource],
            version=f"qualidade {self._quality.value}",
            uri=str(httpx.URL(url, params=params)),
            accessed_at=payload.stored_at,
        )
        return AOI(
            unit=unit,
            geometry=parse_mesh(payload.data, code),
            crs=SIRGAS2000_GEOGRAPHIC,
            provenance=provenance,
        )
