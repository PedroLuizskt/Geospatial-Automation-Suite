"""Multitemporal land use and land cover: area per class in any set of years.

For each requested year the analysis asks Earth Engine for the area of every
class inside the area of interest (pixel areas summed on the server, see
:class:`geosuite.adapters.earthengine.client.EarthEngineClient`) and, when two
or more years are given, for the area of each class change between the first
and the last. It then checks how much of the region the classification covers:
the coast, international borders and inland water bodies outside the mapped
area show up as a gap between the mapped area and the geodesic area.

Example:
    >>> from shapely.geometry import box
    >>> from geosuite.domain.aoi import AOI
    >>> from geosuite.domain.catalog import land_cover_dataset
    >>> from geosuite.domain.territory import CustomArea
    >>> from geosuite.testing import FakeEarthEngineGateway
    >>> dataset = land_cover_dataset()
    >>> fake = FakeEarthEngineGateway({"classification_2025": {15: 3.0e6}})
    >>> aoi = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44, -21, -43.99, -20.99))
    >>> result = LandCoverAnalysis(fake, dataset).run(aoi, [2025])
    >>> result.table(2025).rows[0].label, result.table(2025).rows[0].area_ha
    ('Pasture', 300.0)
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.domain.aoi import AOI
from geosuite.domain.datasets import ClassificationDataset
from geosuite.domain.land_cover import MIN_MAPPED_SHARE, LandCoverResult, TransitionArea
from geosuite.domain.results import ClassAreaTable
from geosuite.log import get_logger
from geosuite.ports import EarthEngineGateway

log = get_logger(__name__)

M2_PER_HA: Final = 10_000.0


class LandCoverAnalysis:
    """Area per land cover class of an area of interest, in any set of years."""

    name: Final = "land_cover"

    def __init__(self, gateway: EarthEngineGateway, dataset: ClassificationDataset) -> None:
        """Bind the analysis to a data source and an edition.

        Args:
            gateway: Earth Engine (or a fake).
            dataset: Edition to read, from :mod:`geosuite.domain.catalog`.
        """
        self._gateway = gateway
        self._dataset = dataset

    @property
    def dataset(self) -> ClassificationDataset:
        """The edition read."""
        return self._dataset

    def run(self, aoi: AOI, years: Sequence[int], *, transitions: bool = True) -> LandCoverResult:
        """Measure land cover in ``years`` inside ``aoi``.

        Args:
            aoi: Area of interest, in any CRS.
            years: Years to measure (sorted and de-duplicated here).
            transitions: Also measure the changes between the first and last year.

        Returns:
            The areas, the changes, the sources and any warnings.

        Raises:
            ValueError: If no year is given or a year is outside the edition.
            EarthEngineError: If Earth Engine fails.
        """
        dataset = self._dataset
        ordered = tuple(sorted(set(years)))
        if not ordered:
            raise ValueError("Give at least one year")
        bands = {year: dataset.band(year) for year in ordered}
        region = aoi.to_crs(SIRGAS2000_GEOGRAPHIC).geometry
        accessed = datetime.now(UTC)
        span = f"{ordered[0]}-{ordered[-1]}" if len(ordered) > 1 else str(ordered[0])
        log.info(
            "Land cover of %s: %s %s, %d year(s) (%s)",
            aoi.label,
            dataset.publisher,
            dataset.edition,
            len(ordered),
            span,
        )
        areas = self._gateway.class_areas(
            dataset.asset_id, [bands[year] for year in ordered], region, label=aoi.label
        )
        legend = dataset.legend
        names, palette = legend.names("en"), legend.palette()
        tables = {
            year: ClassAreaTable.from_areas(
                f"Land cover {year}", areas.get(bands[year], {}), names, palette
            )
            for year in ordered
        }
        changes: tuple[TransitionArea, ...] = ()
        transition_years: tuple[int, int] | None = None
        if transitions and len(ordered) > 1:
            first, last = ordered[0], ordered[-1]
            pair = (bands[first], bands[last])
            moved = self._gateway.transition_areas(
                dataset.asset_id, [pair], region, label=aoi.label
            )
            changes = tuple(
                TransitionArea(from_id=start, to_id=end, area_ha=area / M2_PER_HA)
                for (start, end), area in sorted(
                    moved.get(pair, {}).items(), key=lambda item: (-item[1], item[0])
                )
            )
            transition_years = (first, last)
        result = LandCoverResult(
            unit=aoi.unit,
            dataset=dataset.key,
            edition=dataset.edition,
            years=ordered,
            tables=tables,
            transitions=changes,
            transition_years=transition_years,
            region_area_ha=aoi.area_ha(),
            provenance=tuple(
                item for item in (aoi.provenance, dataset.provenance(accessed)) if item is not None
            ),
        )
        warnings = self._warnings(result)
        for warning in warnings:
            log.warning("%s: %s", aoi.label, warning)
        return result.model_copy(update={"warnings": warnings})

    def _warnings(self, result: LandCoverResult) -> tuple[str, ...]:
        warnings = [
            f"{year}: only {result.mapped_share(year):.1%} of the area has a class "
            "(coast, borders or no valid observation)"
            for year in result.poorly_mapped_years(MIN_MAPPED_SHARE)
        ]
        unknown = result.unknown_classes(self._dataset.legend)
        if unknown:
            warnings.append(
                f"Classes not in the {self._dataset.edition} legend: {', '.join(map(str, unknown))}"
            )
        return tuple(warnings)
