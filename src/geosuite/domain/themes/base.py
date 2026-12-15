"""What a raster theme is: its data, its classes and the recipes it measures.

A :class:`Theme` turns a period into a :class:`ThemePlan`: the recipes
(:mod:`geosuite.domain.layers`) an analysis asks Earth Engine about. Two kinds
of themes share the same reports:

* **categorical** themes read class values as they are stored (soil texture
  groups, forest types): the plan is one class layer;
* **continuous** themes read a variable (slope, rainfall, carbon...) and cut it
  into classes for the map. The plan holds the variable, so the analysis can
  measure its area histogram: the class areas, quantiles and mean all follow
  from it (:mod:`geosuite.domain.statistics`). A plan may add other variables
  (elevation beside slope), series (rain per year and per month) and totals
  (people near trees).

Text shown in reports comes in pairs, Portuguese first (``Text``), like the
legend names of :mod:`geosuite.domain.datasets`.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from geosuite.domain.datasets import ClassLegend, LegendLanguage, legend_from_rows
from geosuite.domain.layers import ClassifiedLayer, Layer, Source
from geosuite.domain.periods import Period
from geosuite.domain.provenance import Provenance
from geosuite.domain.statistics import Binning, SceneCount

type Text = tuple[str, str]
"""Words of a report in Portuguese and English."""

MONTH_NAMES: Final[tuple[Text, ...]] = (
    ("jan", "Jan"),
    ("fev", "Feb"),
    ("mar", "Mar"),
    ("abr", "Apr"),
    ("mai", "May"),
    ("jun", "Jun"),
    ("jul", "Jul"),
    ("ago", "Aug"),
    ("set", "Sep"),
    ("out", "Oct"),
    ("nov", "Nov"),
    ("dez", "Dec"),
)
MAPPED_AREA: Final[Text] = ("Área mapeada", "Mapped area")


def text(value: Text, lang: LegendLanguage) -> str:
    """The Portuguese or English side of ``value``."""
    return value[0] if lang == "pt" else value[1]


def format_value(value: float, decimals: int, lang: LegendLanguage) -> str:
    """``1.234,5`` in Portuguese, ``1,234.5`` in English.

    Example:
        >>> format_value(2400, 0, "pt"), format_value(0.25, 2, "en")
        ('2.400', '0.25')
    """
    formatted = f"{value:,.{decimals}f}"
    if lang == "pt":
        formatted = formatted.replace(",", "\0").replace(".", ",").replace("\0", ".")
    return formatted


def range_names(breaks: Sequence[float], unit: str, decimals: int) -> list[Text]:
    """Names of the classes cut by ``breaks``: ``< 800 mm``, ``800 a 1.000 mm``, ``≥ 2.400 mm``.

    Example:
        >>> range_names((10, 20), "t/ha", 0)
        [('< 10 t/ha', '< 10 t/ha'), ('10 a 20 t/ha', '10 to 20 t/ha'), ('≥ 20 t/ha', '≥ 20 t/ha')]
    """
    suffix = f" {unit}" if unit else ""

    def number(value: float, lang: LegendLanguage) -> str:
        return format_value(value, decimals, lang)

    names: list[Text] = [
        (f"< {number(breaks[0], 'pt')}{suffix}", f"< {number(breaks[0], 'en')}{suffix}")
    ]
    for low, high in itertools.pairwise(breaks):
        names.append(
            (
                f"{number(low, 'pt')} a {number(high, 'pt')}{suffix}",
                f"{number(low, 'en')} to {number(high, 'en')}{suffix}",
            )
        )
    names.append((f"≥ {number(breaks[-1], 'pt')}{suffix}", f"≥ {number(breaks[-1], 'en')}{suffix}"))
    return names


def flat_legend(title: str, rows: Mapping[int, tuple[str, str, str]]) -> ClassLegend:
    """A legend without level-1 groups: every class is its own group.

    Args:
        title: Legend title.
        rows: ``id -> (name_pt, name_en, color)``.
    """
    classes = {key: (pt, en, color, key) for key, (pt, en, color) in rows.items()}
    return legend_from_rows(title, classes, rows)


def ranges_legend(  # noqa: PLR0913 - names are optional; the rest describe the classes
    title: str,
    breaks: Sequence[float],
    colors: Sequence[str],
    *,
    unit: str,
    decimals: int,
    names: Sequence[Text] | None = None,
) -> ClassLegend:
    """Legend of the classes cut by ``breaks``, numbered from 1 like Earth Engine numbers them.

    Args:
        title: Legend title.
        breaks: Class limits, ascending.
        colors: One color per class (``len(breaks) + 1``).
        unit: Unit printed in the generated names.
        decimals: Decimals printed in the generated names.
        names: Names to use instead of the generated ones.

    Raises:
        ValueError: If the colors or names do not match the number of classes.
    """
    labels = list(names) if names is not None else range_names(breaks, unit, decimals)
    if not len(colors) == len(labels) == len(breaks) + 1:
        raise ValueError(
            f"{len(breaks) + 1} classes need as many colors and names; "
            f"got {len(colors)} colors and {len(labels)} names"
        )
    rows = {
        index: (pt, en, color)
        for index, ((pt, en), color) in enumerate(zip(labels, colors, strict=True), start=1)
    }
    return flat_legend(title, rows)


@dataclass(frozen=True, slots=True)
class DataSource:
    """Who publishes the data of a theme and where it lives.

    Attributes:
        publisher: ``"NASA"``, ``"MapBiomas"``...
        dataset: Product name.
        edition: Version, collection or period.
        uri: Earth Engine asset or collection.
        license: License of the data.
        reference_url: Where the publisher documents it.
    """

    publisher: str
    dataset: str
    edition: str
    uri: str
    license: str | None = None
    reference_url: str | None = None

    def provenance(self, accessed_at: datetime) -> Provenance:
        """Provenance of a read at ``accessed_at``."""
        return Provenance(
            source=self.publisher,
            dataset=self.dataset,
            version=self.edition,
            uri=self.uri,
            license=self.license,
            accessed_at=accessed_at,
        )


@dataclass(frozen=True, slots=True)
class Variable:
    """A continuous quantity a theme measures.

    Attributes:
        key: Short name (``"slope"``), used in results and files.
        name: Printed name.
        unit: Unit printed after values (``"%"``, ``"mm"``, ``"°C"``).
        decimals: Decimals printed.
        binning: Bins of its area histogram.
        total_unit: For a per-hectare quantity (t/ha, people/ha), the unit of
            its total over the region (``("t", "t")``); ``None`` when a total
            has no meaning (slope, temperature).
        unit_en: English unit when it differs from ``unit`` (``"people/ha"``).
    """

    key: str
    name: Text
    unit: str
    decimals: int
    binning: Binning
    total_unit: Text | None = None
    unit_en: str | None = None

    def unit_in(self, lang: LegendLanguage) -> str:
        """Unit printed in ``lang``."""
        return self.unit_en if lang == "en" and self.unit_en is not None else self.unit


@dataclass(frozen=True, slots=True)
class VariablePlan:
    """A variable and the one-band layer that holds it.

    Attributes:
        variable: The variable.
        layer: Its values (one band).
        exact: Also measure the sum per band, for an exact mean and the total.
    """

    variable: Variable
    layer: Source
    exact: bool = False


@dataclass(frozen=True, slots=True)
class SeriesPlan:
    """A variable measured band by band: one value per year or per month.

    Attributes:
        key: ``"annual"``, ``"monthly"``...
        title: Chart and table title.
        variable: Unit, decimals and total unit of the values.
        layer: One band per point of the series.
        labels: Printed label of each band, in order.
    """

    key: str
    title: Text
    variable: Variable
    layer: Source
    labels: tuple[Text, ...]

    def __post_init__(self) -> None:
        """Every band needs a label."""
        if len(self.labels) != len(self.layer.bands):
            raise ValueError(f"Series {self.key!r}: one label per band is needed")


@dataclass(frozen=True, slots=True)
class TotalsPlan:
    """Totals of per-hectare bands over the region (people within 1 km, 500 m...).

    Attributes:
        layer: One band per total.
        names: Printed name of each total.
        unit: Unit of the totals (``("pessoas", "people")``).
    """

    layer: Source
    names: tuple[Text, ...]
    unit: Text

    def __post_init__(self) -> None:
        """Every band needs a name."""
        if len(self.names) != len(self.layer.bands):
            raise ValueError("Totals: one name per band is needed")


@dataclass(frozen=True, slots=True)
class ScenePlan:
    """Satellite scenes to count before a monthly composite is chosen.

    Attributes:
        collection_id: Image collection.
        year: Calendar year.
        cloud_property: Image property with the cloud percentage.
        max_cloud: Scenes under this percentage are clear.
    """

    collection_id: str
    year: int
    cloud_property: str
    max_cloud: float


@dataclass(frozen=True, slots=True)
class ThemePlan:
    """Everything an analysis asks Earth Engine about for one theme and period.

    Build it with :meth:`categorical` or :meth:`continuous`.

    Attributes:
        classes: One-band integer layer of the map classes.
        breaks: Class limits of a continuous theme (``None`` for a categorical one).
        main: The variable the classes are cut from.
        extras: Other variables summarized beside it.
        series: Values per year or per month.
        totals: Totals of per-hectare bands.
    """

    classes: Layer
    breaks: tuple[float, ...] | None = None
    main: VariablePlan | None = None
    extras: tuple[VariablePlan, ...] = ()
    series: tuple[SeriesPlan, ...] = ()
    totals: TotalsPlan | None = None

    @classmethod
    def categorical(cls, layer: Layer) -> ThemePlan:
        """Plan of a theme whose pixels are its classes."""
        return cls(classes=layer)

    @classmethod
    def continuous(
        cls,
        main: VariablePlan,
        breaks: tuple[float, ...],
        *,
        extras: tuple[VariablePlan, ...] = (),
        series: tuple[SeriesPlan, ...] = (),
        totals: TotalsPlan | None = None,
    ) -> ThemePlan:
        """Plan of a theme whose map classes are ``main`` cut by ``breaks``.

        Raises:
            ValueError: If a break is not an edge of the variable's bins.
        """
        main.variable.binning.check_breaks(breaks)
        return cls(
            classes=ClassifiedLayer(source=main.layer, breaks=breaks),
            breaks=breaks,
            main=main,
            extras=extras,
            series=series,
            totals=totals,
        )


@dataclass(frozen=True, kw_only=True)
class Theme:
    """A thematic report measured on Earth Engine.

    Subclasses say which recipes a period needs (:meth:`plan`) and how a
    period is typed (:meth:`parse_period`); everything printed comes from
    these attributes.

    Attributes:
        key: Catalog key and CLI name (``"slope"``).
        title: Sheet title (``"DECLIVIDADE"``).
        product: Product name in the stamp (``"Mapa de declividade"``).
        classes_heading: Heading of the map legend.
        data_label: Row of the stamp that cites the data (``"Relevo"``).
        source: Publisher and edition.
        legend: Map classes.
        notes: Method notes printed on the summary page.
        file_suffix: End of the default file name (``"declividade"``).
        covers_unit: Whether the data is meant to cover the whole unit (a
            gap is then reported); forest types only cover forests.
        coverage_label: Name of the area with a class in the statistics.
        summary_charts: Charts of the summary page, by name.
        period_help: How ``--period`` is written, ``None`` for themes without one.
    """

    key: str
    title: Text
    product: Text
    classes_heading: Text
    data_label: Text
    source: DataSource
    legend: ClassLegend
    notes: tuple[Text, ...] = ()
    file_suffix: Text
    covers_unit: bool = True
    coverage_label: Text = MAPPED_AREA
    summary_charts: tuple[str, ...] = ("classes",)
    period_help: str | None = None

    def default_period(self, today: date) -> Period | None:
        """Period used when none is given (``None`` for themes without one)."""
        del today
        return None

    def parse_period(self, spec: str, today: date) -> Period | None:
        """Read the ``--period`` text of this theme.

        Raises:
            ValueError: Always, for themes without a period.
        """
        del spec, today
        raise ValueError(f"The {self.key} report has no period")

    def scene_plan(self, period: Period | None) -> ScenePlan | None:
        """Scenes to count before :meth:`plan`, for themes that choose a month."""
        del period
        return None

    def complete(self, period: Period | None, scenes: Sequence[SceneCount]) -> Period | None:
        """The period once scenes are counted (a month chosen); unchanged by default."""
        del scenes
        return period

    def plan(self, period: Period | None) -> ThemePlan:
        """Recipes to measure for ``period``."""
        raise NotImplementedError

    def describe_period(self, period: Period | None) -> str | None:
        """Period as printed, ``None`` without one."""
        return None if period is None else period.label


@dataclass(frozen=True, kw_only=True)
class CategoricalTheme(Theme):
    """A theme whose pixels are its classes (soil texture groups, forest types).

    Attributes:
        layer: The class values (0 or masked where there is no class).
    """

    layer: Source

    def plan(self, period: Period | None) -> ThemePlan:
        """The class layer."""
        del period
        return ThemePlan.categorical(self.layer)


@dataclass(frozen=True, kw_only=True)
class ContinuousTheme(Theme):
    """A theme whose map classes cut a continuous variable.

    Attributes:
        variable: The variable.
        breaks: Class limits (bin edges of the variable).
    """

    variable: Variable
    breaks: tuple[float, ...]

    def __post_init__(self) -> None:
        """Check the breaks against the bins and the legend.

        Raises:
            ValueError: If a break is not a bin edge, or the legend does not
                number the classes 1 to ``len(breaks) + 1``.
        """
        self.variable.binning.check_breaks(self.breaks)
        expected = list(range(1, len(self.breaks) + 2))
        if [item.id for item in self.legend.classes] != expected:
            raise ValueError(f"The {self.key} legend must number its classes {expected}")
