"""Use case: turn what the user typed into an area of interest with its official boundary.

:class:`AOIService` resolves names and codes (through a
:class:`~geosuite.ports.MunicipalityDirectory`) and fetches boundaries (through a
:class:`~geosuite.ports.BoundaryProvider`). :func:`open_aoi_service` wires it to
the IBGE adapters, the HTTP client and the disk cache configured in
:class:`~geosuite.config.Settings`.

Example:
    >>> from geosuite.config import load_settings
    >>> from geosuite.workflows.aoi import open_aoi_service
    >>> with open_aoi_service(load_settings()) as service:  # doctest: +SKIP
    ...     unit = service.municipality("Juiz de Fora", uf="MG")
    ...     aoi = service.boundary(unit)
    >>> round(aoi.area_ha())  # doctest: +SKIP
    143575
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from geosuite.adapters.cache import DiskCache
from geosuite.adapters.http import HttpClient, RetryPolicy
from geosuite.adapters.ibge.localidades import IbgeLocalidades
from geosuite.adapters.ibge.malhas import IbgeMalhas, MeshQuality
from geosuite.config import Settings
from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.legal_amazon import LEGAL_AMAZON_STATES, legal_amazon_geometry
from geosuite.domain.aoi import AOI
from geosuite.domain.gazetteer import resolve_region, resolve_state
from geosuite.domain.provenance import Provenance
from geosuite.domain.territory import UF, CustomArea, Municipality, Region, State
from geosuite.ports import BoundaryProvider, BoundaryUnit, CachePolicy, MunicipalityDirectory

LEGAL_AMAZON_NAME = "Amazônia Legal"
LEGAL_AMAZON_RULE = "LC 124/2007, art. 2"


class AOIService:
    """Resolve territorial units and fetch their boundaries."""

    def __init__(self, directory: MunicipalityDirectory, boundaries: BoundaryProvider) -> None:
        """Combine a municipality directory and a boundary provider.

        Args:
            directory: Source of the municipality list.
            boundaries: Source of official boundaries.
        """
        self._directory = directory
        self._boundaries = boundaries

    def municipality(self, query: str, uf: UF | str | None = None) -> Municipality:
        """Resolve a municipality by name or 7-digit IBGE code.

        Args:
            query: ``"Juiz de Fora"``, ``"juiz de fora"`` or ``"3136702"``.
            uf: State that must contain it, as :class:`UF` or any form accepted by
                :func:`~geosuite.domain.gazetteer.resolve_state`.

        Raises:
            AmbiguousAOIError: If the name exists in several states and ``uf`` is absent.
            AOINotFoundError: If nothing matches.
        """
        state = resolve_state(uf) if isinstance(uf, str) else uf
        return self._directory.gazetteer().resolve(query, state)

    @staticmethod
    def state(query: str) -> State:
        """Resolve a state by acronym, IBGE code or name (no download needed)."""
        return State(uf=resolve_state(query))

    @staticmethod
    def region(query: str) -> Region:
        """Resolve a macro-region by name, IBGE code or acronym (no download needed)."""
        return Region(region=resolve_region(query))

    def boundary(self, unit: BoundaryUnit) -> AOI:
        """Fetch the official boundary of a region, state or municipality."""
        return self._boundaries.boundary(unit)

    def legal_amazon(self) -> AOI:
        """Build the Legal Amazon from its nine state boundaries (LC 124/2007, art. 2).

        Returns:
            A custom area named "Amazônia Legal" whose provenance cites the state
            meshes and the legal rule; ``accessed_at`` is the latest download.
        """
        states = {
            uf: self._boundaries.boundary(State(uf=UF(uf))) for uf in sorted(LEGAL_AMAZON_STATES)
        }
        return AOI(
            unit=CustomArea(name=LEGAL_AMAZON_NAME),
            geometry=legal_amazon_geometry({uf: aoi.geometry for uf, aoi in states.items()}),
            crs=SIRGAS2000_GEOGRAPHIC,
            provenance=_derived_provenance(aoi.provenance for aoi in states.values()),
        )


def _derived_provenance(sources: Iterable[Provenance | None]) -> Provenance | None:
    """Cite the state meshes and the legal rule behind the derived Legal Amazon."""
    known = [item for item in sources if item is not None]
    if not known:
        return None
    first = known[0]
    return Provenance(
        source=f"{first.source} + {LEGAL_AMAZON_RULE}",
        dataset="Amazônia Legal derivada das malhas estaduais (MA a oeste de 44°W)",
        version=first.version,
        uri=first.uri.split("?", 1)[0].rsplit("/", 1)[0],
        accessed_at=max(item.accessed_at for item in known),
    )


@contextmanager
def open_aoi_service(
    settings: Settings,
    *,
    policy: CachePolicy = CachePolicy.DEFAULT,
    quality: MeshQuality = MeshQuality.MAXIMA,
) -> Iterator[AOIService]:
    """Build an :class:`AOIService` on the IBGE adapters and close it afterwards.

    Args:
        settings: Cache directory, cache lifetime, HTTP timeout and retries.
        policy: Cache behaviour for this run (``--refresh`` / ``--offline``).
        quality: IBGE mesh detail.

    Yields:
        The service; its HTTP connections are closed when the block exits.
    """
    cache = DiskCache(settings.cache_dir, ttl=settings.cache_ttl)
    retry = RetryPolicy(retries=settings.http_retries)
    with HttpClient(timeout_s=settings.http_timeout, retry=retry) as http:
        yield AOIService(
            IbgeLocalidades(http, cache, policy=policy),
            IbgeMalhas(http, cache, quality=quality, policy=policy),
        )
