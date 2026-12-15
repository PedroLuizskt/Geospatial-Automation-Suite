"""Raster themes on Earth Engine: class areas, distributions, series and totals.

One analysis serves every theme of :mod:`geosuite.domain.themes`. It asks the
theme for its plan and, for each part of it, one question of the gateway:

* the area per value of the class layer (categorical themes), or the area
  histogram of the main variable (continuous themes), whose sums by class
  give the class areas exactly;
* the area histogram of each other variable (elevation beside slope);
* the sum per band of each series (rain per year, per month) and of the
  totals (people near trees);
* for satellite indices, the scenes of each month, before the plan, so the
  theme can choose the clearest month when none was given.

Example:
    >>> from shapely.geometry import box
    >>> from geosuite.domain.aoi import AOI
    >>> from geosuite.domain.datasets import legend_from_rows
    >>> from geosuite.domain.layers import AssetLayer
    >>> from geosuite.domain.themes.base import CategoricalTheme, DataSource, flat_legend
    >>> from geosuite.domain.territory import CustomArea
    >>> from geosuite.testing import FakeEarthEngineGateway
    >>> layer = AssetLayer(asset_id="forest", native_scale_m=30)
    >>> theme = CategoricalTheme(
    ...     key="forest",
    ...     title=("FLORESTA", "FOREST"),
    ...     product=("Mapa", "Map"),
    ...     classes_heading=("CLASSES", "CLASSES"),
    ...     data_label=("Floresta", "Forest"),
    ...     source=DataSource("NASA", "Forest", "2020", "forest"),
    ...     legend=flat_legend("Forest", {1: ("Primária", "Primary", "#00441b")}),
    ...     file_suffix=("floresta", "forest"),
    ...     layer=layer,
    ... )
    >>> fake = FakeEarthEngineGateway(surfaces={"forest": [(1, 2.0e6)]})
    >>> aoi = AOI(unit=CustomArea(name="Gleba"), geometry=box(-44, -21, -43.99, -20.99))
    >>> result = ThemeAnalysis(fake, theme).run(aoi)
    >>> result.classes.rows[0].label, result.classes.rows[0].area_ha
    ('Primary', 200.0)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

from geosuite.core.crs import SIRGAS2000_GEOGRAPHIC
from geosuite.core.geometry import Polygonal
from geosuite.domain.aoi import AOI
from geosuite.domain.layers import BinnedLayer, Layer, analysis_scale
from geosuite.domain.periods import Period
from geosuite.domain.results import ClassAreaTable
from geosuite.domain.statistics import AreaHistogram, SceneCount, VariableSummary
from geosuite.domain.themes.base import SeriesPlan, Theme, ThemePlan, TotalsPlan, VariablePlan
from geosuite.domain.themes.results import (
    MIN_MAPPED_SHARE,
    SeriesPoint,
    ThemeResult,
    ThemeSeries,
    ThemeTotal,
)
from geosuite.log import get_logger
from geosuite.ports import EarthEngineGateway

log = get_logger(__name__)

M2_PER_HA: Final = 10_000.0


class ThemeAnalysis:
    """Measure one raster theme over an area of interest."""

    name: Final = "theme"

    def __init__(self, gateway: EarthEngineGateway, theme: Theme) -> None:
        """Bind the analysis to a data source and a theme.

        Args:
            gateway: Earth Engine (or a fake).
            theme: What to measure, from :mod:`geosuite.domain.themes`.
        """
        self._gateway = gateway
        self._theme = theme

    @property
    def theme(self) -> Theme:
        """The theme measured."""
        return self._theme

    def run(self, aoi: AOI, period: Period | None = None) -> ThemeResult:
        """Measure the theme over ``aoi`` in ``period``.

        Args:
            aoi: Area of interest, in any CRS.
            period: Period to measure; ``None`` for themes without one (the
                caller passes the theme's default otherwise).

        Returns:
            Class areas, distributions, series, totals, sources and warnings.

        Raises:
            ValueError: If the period does not suit the theme (no clear scene
                in the year of a monthly composite, for instance).
            EarthEngineError: If Earth Engine fails.
        """
        theme, gateway = self._theme, self._gateway
        region = aoi.to_crs(SIRGAS2000_GEOGRAPHIC).geometry
        accessed = datetime.now(UTC)
        scenes: tuple[SceneCount, ...] = ()
        request = theme.scene_plan(period)
        if request is not None:
            scenes = gateway.monthly_scenes(
                request.collection_id,
                region,
                request.year,
                cloud_property=request.cloud_property,
                max_cloud=request.max_cloud,
                label=aoi.label,
            )
            period = theme.complete(period, scenes)
        plan = theme.plan(period)
        described = theme.describe_period(period)
        log.info(
            "%s of %s: %s %s%s",
            theme.key,
            aoi.label,
            theme.source.publisher,
            theme.source.edition,
            f" ({described})" if described else "",
        )
        statistics: list[VariableSummary] = []
        histogram: AreaHistogram | None = None
        if plan.main is None:
            areas = gateway.value_areas(plan.classes, region, label=aoi.label)
        else:
            histogram = self._histogram(plan.main, region, aoi.label)
            breaks = plan.breaks or ()
            areas = {} if histogram.is_empty else histogram.class_areas(breaks)
            statistics += self._summary(plan.main, histogram, region, aoi.label)
        for extra in plan.extras:
            statistics += self._summary(
                extra, self._histogram(extra, region, aoi.label), region, aoi.label
            )
        legend = theme.legend
        result = ThemeResult(
            unit=aoi.unit,
            theme=theme.key,
            edition=theme.source.edition,
            period=period,
            classes=ClassAreaTable.from_areas(
                theme.legend.title, areas, legend.names("en"), legend.palette()
            ),
            statistics=tuple(statistics),
            histogram=histogram,
            series=tuple(self._series(item, region, aoi.label) for item in plan.series),
            totals=self._totals(plan.totals, region, aoi.label),
            scenes=scenes,
            region_area_ha=aoi.area_ha(),
            analysis_scale_m=analysis_scale(_scale_layer(plan), region),
            provenance=tuple(
                item
                for item in (aoi.provenance, theme.source.provenance(accessed))
                if item is not None
            ),
        )
        warnings = self._warnings(result)
        for warning in warnings:
            log.warning("%s: %s", aoi.label, warning)
        return result.model_copy(update={"warnings": warnings})

    def _histogram(self, plan: VariablePlan, region: Polygonal, label: str) -> AreaHistogram:
        binning = plan.variable.binning
        layer = BinnedLayer(source=plan.layer, binning=binning)
        areas = self._gateway.value_areas(layer, region, label=label)
        return AreaHistogram(binning=binning, areas_m2=areas)

    def _summary(
        self, plan: VariablePlan, histogram: AreaHistogram, region: Polygonal, label: str
    ) -> list[VariableSummary]:
        if histogram.is_empty:
            return []
        integral = None
        if plan.exact:
            integral = self._gateway.band_integrals(plan.layer, region, label=label)[
                plan.layer.bands[0]
            ]
        variable = plan.variable
        return [VariableSummary.from_histogram(variable.key, variable.unit, histogram, integral)]

    def _series(self, plan: SeriesPlan, region: Polygonal, label: str) -> ThemeSeries:
        sums = self._gateway.band_integrals(plan.layer, region, label=label)
        variable = plan.variable
        per_hectare = variable.total_unit is not None
        points = tuple(
            SeriesPoint(
                label_pt=pt,
                label_en=en,
                mean=sums[band].mean,
                total=sums[band].per_hectare_total if per_hectare else None,
            )
            for band, (pt, en) in zip(plan.layer.bands, plan.labels, strict=True)
        )
        total_unit = variable.total_unit
        return ThemeSeries(
            key=plan.key,
            title_pt=plan.title[0],
            title_en=plan.title[1],
            unit=variable.unit,
            decimals=variable.decimals,
            total_unit_pt=None if total_unit is None else total_unit[0],
            total_unit_en=None if total_unit is None else total_unit[1],
            points=points,
        )

    def _totals(
        self, plan: TotalsPlan | None, region: Polygonal, label: str
    ) -> tuple[ThemeTotal, ...]:
        if plan is None:
            return ()
        sums = self._gateway.band_integrals(plan.layer, region, label=label)
        return tuple(
            ThemeTotal(
                key=band,
                name_pt=pt,
                name_en=en,
                value=sums[band].per_hectare_total,
                unit_pt=plan.unit[0],
                unit_en=plan.unit[1],
            )
            for band, (pt, en) in zip(plan.layer.bands, plan.names, strict=True)
        )

    def _warnings(self, result: ThemeResult) -> tuple[str, ...]:
        theme = self._theme
        warnings: list[str] = []
        if not result.classes.rows:
            warnings.append(f"No {theme.key} data inside the unit")
        elif theme.covers_unit and result.mapped_share < MIN_MAPPED_SHARE:
            warnings.append(
                f"Only {result.mapped_share:.1%} of the unit has a value "
                "(coast, borders, water or no valid observation)"
            )
        unknown = sorted(
            row.class_id for row in result.classes.rows if row.class_id not in theme.legend
        )
        if unknown:
            warnings.append(
                f"Classes not in the {theme.source.edition} legend: {', '.join(map(str, unknown))}"
            )
        warnings += [
            f"Some {item.variable} values reach the top of the bins (at or above {item.maximum:g})"
            for item in result.statistics
            if item.open_top
        ]
        return tuple(warnings)


def _scale_layer(plan: ThemePlan) -> Layer:
    """Layer whose pixel size the statistics use: the main variable, else the classes."""
    return plan.main.layer if plan.main is not None else plan.classes
