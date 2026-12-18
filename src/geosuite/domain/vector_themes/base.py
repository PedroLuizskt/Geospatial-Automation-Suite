"""What a polygon theme is: the layer it reads, how a feature gets its class, its colors.

A :class:`VectorTheme` reads one layer of polygons (soils, geomorphology,
vegetation, biomes) and names the class of each feature from its attributes
(:class:`ClassRule`). Classes come from the data, not from a fixed legend:
the analysis orders them by area, and each one takes the color of the first
:class:`ColorRule` that matches its name, or else the next color of a
qualitative palette (:func:`assign_colors`). A theme may also group the same polygons by a second
attribute (the original vegetation, the landform), drawn as a second chart.

Class names are printed as the publisher wrote them (IBGE names are in
Portuguese, also in English reports); every other text comes in pairs,
Portuguese first, like the raster themes (:data:`~geosuite.domain.themes.base.Text`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from geosuite.core.text import match_key
from geosuite.domain.features import Feature, FeatureLayer
from geosuite.domain.themes.base import DataSource, Text

MAX_MAP_CLASSES: Final = 12
"""Classes drawn with their own color; smaller ones are grouped as other classes."""
WATER_COLOR: Final = "#6baed6"
OTHER_COLOR: Final = "#bdbdbd"
QUALITATIVE: Final[tuple[str, ...]] = (
    "#8dd3c7",
    "#fdb462",
    "#bebada",
    "#fb8072",
    "#80b1d3",
    "#b3de69",
    "#fccde5",
    "#bc80bd",
    "#ccebc5",
    "#ffed6f",
    "#d9a56b",
    "#9ab5a4",
)
"""Colors of classes no rule names, in order of area."""


@dataclass(frozen=True, slots=True)
class ClassRule:
    """How a feature gets its class name.

    Attributes:
        fields: Attributes tried in order; the first with a value names the class.
        strip: Regular expression removed from the start of the value (the
            ordering digits of the IBGE legends, ``"3Ap - ..."``).
        missing: Name of features without any value (Portuguese, like the data).
    """

    fields: tuple[str, ...]
    strip: str | None = None
    missing: str = "Sem informação"

    def __post_init__(self) -> None:
        """At least one attribute is needed."""
        if not self.fields:
            raise ValueError("A class rule needs at least one attribute")

    def name_of(self, feature: Feature) -> str:
        r"""Class name of ``feature``.

        Example:
            >>> from shapely.geometry import Point
            >>> rule = ClassRule(("legenda",), strip=r"\d+")
            >>> rule.name_of(Feature(Point(0, 0), {"legenda": "3Ap - Pecuária (pastagens)"}))
            'Ap - Pecuária (pastagens)'
        """
        for name in self.fields:
            value = feature.text(name)
            if value is None:
                continue
            if self.strip is not None:
                value = re.sub(f"^(?:{self.strip})", "", value).strip()
            if value:
                return value
        return self.missing


@dataclass(frozen=True, slots=True)
class ColorRule:
    """A color for the classes whose name matches a pattern.

    Attributes:
        pattern: Regular expression searched in the folded name
            (:func:`~geosuite.core.text.match_key`: lowercase, no accents or punctuation).
        color: ``#rrggbb``.
    """

    pattern: str
    color: str

    def matches(self, name: str) -> bool:
        """Whether ``name`` takes this color."""
        return re.search(self.pattern, match_key(name)) is not None


def assign_colors(names: Sequence[str], rules: tuple[ColorRule, ...]) -> dict[str, str]:
    r"""Color of each class, largest first: its rule, else the next palette color.

    Palette colors go only to the classes no rule names, in order, so a theme
    without rules starts at the first color.

    Example:
        >>> water = ColorRule(r"\bagua\b", WATER_COLOR)
        >>> assign_colors(["Serras do Ibitipoca", "Massa d'água", "Patamares"], (water,))
        {'Serras do Ibitipoca': '#8dd3c7', "Massa d'água": '#6baed6', 'Patamares': '#fdb462'}
    """
    colors: dict[str, str] = {}
    rank = 0
    for name in names:
        rule = next((rule for rule in rules if rule.matches(name)), None)
        if rule is not None:
            colors[name] = rule.color
        else:
            colors[name] = QUALITATIVE[rank % len(QUALITATIVE)]
            rank += 1
    return colors


@dataclass(frozen=True, kw_only=True)
class VectorTheme:
    """A polygon theme read from a feature service.

    Attributes:
        key: Catalog key and CLI name (``"soils"``).
        title: Sheet title (``"SOLOS"``).
        product: Product name in the stamp.
        classes_heading: Heading of the map legend.
        data_label: Row of the stamp that cites the data.
        source: Publisher and edition.
        layer: The polygons.
        classes: How a feature gets its class.
        colors: Colors by class name; unnamed classes take the palette.
        secondary: Second grouping of the same polygons, drawn as a chart.
        secondary_title: Title of that chart.
        notes: Method notes printed on the summary page.
        file_suffix: End of the default file name.
        scale: Denominator of the mapping scale (250000 for 1:250,000).
        covers_unit: Whether the layer covers every unit (a gap is reported).
    """

    key: str
    title: Text
    product: Text
    classes_heading: Text
    data_label: Text
    source: DataSource
    layer: FeatureLayer
    classes: ClassRule
    colors: tuple[ColorRule, ...] = ()
    secondary: ClassRule | None = None
    secondary_title: Text | None = None
    notes: tuple[Text, ...] = ()
    file_suffix: Text
    scale: int = 250_000
    covers_unit: bool = True

    def __post_init__(self) -> None:
        """A second grouping needs a chart title."""
        if (self.secondary is None) != (self.secondary_title is None):
            raise ValueError(f"{self.key}: secondary and secondary_title go together")

    def colors_for(self, names: Sequence[str]) -> dict[str, str]:
        """Color of each class of ``names``, given largest first (:func:`assign_colors`)."""
        return assign_colors(names, self.colors)
