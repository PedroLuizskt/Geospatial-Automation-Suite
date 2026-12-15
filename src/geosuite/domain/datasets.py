"""Classified raster datasets: their legend, their years and where they live.

A :class:`ClassificationDataset` pins one edition of a thematic map (for
example MapBiomas Collection 11) to the exact Earth Engine asset that holds it,
the band of each year, the native pixel size and the legend that gives each
pixel value a name, a color and a level-1 group. Analyses ask the catalog for
a dataset by key; moving to a new collection is a new entry, not a code change.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from geosuite.domain.periods import decade_years, parse_year_spec
from geosuite.domain.provenance import Provenance

type LegendLanguage = Literal["pt", "en"]

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")
_HEX_COLOR: Final = r"^#[0-9a-fA-F]{6}$"


class LegendClass(BaseModel):
    """One class of a legend.

    Attributes:
        id: Pixel value.
        name_pt: Official Portuguese name.
        name_en: Official English name.
        color: Display color, ``#rrggbb``.
        group: ``id`` of the level-1 class it belongs to (its own id for a group).
    """

    model_config = _FROZEN

    id: int = Field(ge=0)
    name_pt: str = Field(min_length=1)
    name_en: str = Field(min_length=1)
    color: str = Field(pattern=_HEX_COLOR)
    group: int = Field(ge=0)

    def name(self, lang: LegendLanguage) -> str:
        """Name in ``"pt"`` or ``"en"``."""
        return self.name_pt if lang == "pt" else self.name_en


class ClassLegend(BaseModel):
    """Legend of a classification: the classes pixels can take and their level-1 groups.

    Attributes:
        title: What is classified, e.g. ``"Cobertura e uso da terra"``.
        classes: Pixel classes, in the publisher's order.
        groups: Level-1 classes (Forest, Farming...), each class pointing to one.
    """

    model_config = _FROZEN

    title: str = Field(min_length=1)
    classes: tuple[LegendClass, ...] = Field(min_length=1)
    groups: tuple[LegendClass, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [item.id for item in self.classes]
        if len(ids) != len(set(ids)):
            raise ValueError("Legend class ids must be unique")
        group_ids = {group.id for group in self.groups}
        orphans = sorted(item.id for item in self.classes if item.group not in group_ids)
        if orphans:
            raise ValueError(f"Classes without a level-1 group: {orphans}")
        return self

    def _by_id(self) -> dict[int, LegendClass]:
        return {item.id: item for item in (*self.groups, *self.classes)}

    def __contains__(self, class_id: object) -> bool:
        """Whether ``class_id`` is a pixel class of this legend."""
        return any(item.id == class_id for item in self.classes)

    def get(self, class_id: int) -> LegendClass | None:
        """The class (or level-1 group) with ``class_id``, ``None`` when unknown."""
        return self._by_id().get(class_id)

    def name(self, class_id: int, lang: LegendLanguage) -> str:
        """Name of a class, or ``Classe <id>`` / ``Class <id>`` when it is not in the legend."""
        item = self.get(class_id)
        if item is not None:
            return item.name(lang)
        return f"{'Classe' if lang == 'pt' else 'Class'} {class_id}"

    def color(self, class_id: int, default: str = "#bdbdbd") -> str:
        """Color of a class, ``default`` when it is not in the legend."""
        item = self.get(class_id)
        return item.color if item is not None else default

    def group_of(self, class_id: int) -> LegendClass | None:
        """Level-1 group of a pixel class, ``None`` when the class is unknown."""
        item = self.get(class_id)
        return self._by_id().get(item.group) if item is not None else None

    def palette(self) -> dict[int, str]:
        """Color of every pixel class, by id."""
        return {item.id: item.color for item in self.classes}

    def names(self, lang: LegendLanguage) -> dict[int, str]:
        """Name of every pixel class, by id."""
        return {item.id: item.name(lang) for item in self.classes}


class ClassificationDataset(BaseModel):
    """One edition of an annual classified map, as stored in Earth Engine.

    Attributes:
        key: Catalog key, e.g. ``"mapbiomas-brazil-lulc-c11"``.
        publisher: Who produces the data, e.g. ``"MapBiomas"``.
        title: Product name.
        edition: Collection or version, e.g. ``"Coleção 11"``.
        asset_id: Earth Engine asset: one image with a band per year.
        band_template: Band name with a ``{year}`` placeholder.
        first_year: First mapped year.
        last_year: Last mapped year.
        scale_m: Nominal pixel size in meters.
        legend: Classes of the pixel values (0 means not mapped).
        license: License of the data.
        reference_url: Where the publisher documents the edition.
    """

    model_config = _FROZEN

    key: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    publisher: str = Field(min_length=1)
    title: str = Field(min_length=1)
    edition: str = Field(min_length=1)
    asset_id: str = Field(min_length=1)
    band_template: str = Field(pattern=r"\{year\}")
    first_year: int
    last_year: int
    scale_m: float = Field(gt=0)
    legend: ClassLegend
    license: str | None = None
    reference_url: str | None = None

    @model_validator(mode="after")
    def _years_in_order(self) -> Self:
        if self.first_year > self.last_year:
            raise ValueError("first_year must not be after last_year")
        return self

    @property
    def years(self) -> range:
        """Every mapped year."""
        return range(self.first_year, self.last_year + 1)

    def band(self, year: int) -> str:
        """Band name of ``year``.

        Raises:
            ValueError: If the year is not mapped by this edition.
        """
        if year not in self.years:
            mapped = f"{self.first_year}-{self.last_year}"
            raise ValueError(f"{self.publisher} {self.edition} maps {mapped}, not {year}")
        return self.band_template.format(year=year)

    def default_years(self) -> tuple[int, ...]:
        """One year per decade from the first, always ending with the last year.

        Example:
            For 1985-2025: ``(1985, 1995, 2005, 2015, 2025)``.
        """
        return decade_years(self.first_year, self.last_year)

    def parse_years(self, spec: str) -> tuple[int, ...]:
        """Read a list of years such as ``"1985,2000,2025"``, ``"2015-2025"`` or ``"1985-2025:5"``.

        ``all`` selects every year, ``default`` one per decade (see
        :meth:`default_years`) and ``last`` the latest. Items can be mixed
        (``"1985,2010-2025:5"``); the result is sorted and without repeats
        (see :func:`geosuite.domain.periods.parse_year_spec`).

        Raises:
            ValueError: If an item cannot be read or falls outside the mapped years.
        """
        return parse_year_spec(
            spec,
            first=self.first_year,
            last=self.last_year,
            default=self.default_years(),
            name=f"{self.publisher} {self.edition}",
        )

    def provenance(self, accessed_at: datetime | None = None) -> Provenance:
        """Provenance of a read of this edition (now, unless ``accessed_at`` is given)."""
        return Provenance(
            source=self.publisher,
            dataset=self.title,
            version=self.edition,
            uri=self.asset_id,
            license=self.license,
            accessed_at=accessed_at or datetime.now(UTC),
        )


def legend_from_rows(
    title: str,
    rows: Mapping[int, tuple[str, str, str, int]],
    groups: Mapping[int, tuple[str, str, str]],
) -> ClassLegend:
    """Build a legend from compact tables.

    Args:
        title: Legend title.
        rows: ``id -> (name_pt, name_en, color, group_id)`` for each pixel class.
        groups: ``id -> (name_pt, name_en, color)`` for each level-1 class.
    """
    return ClassLegend(
        title=title,
        classes=tuple(
            LegendClass(id=key, name_pt=pt, name_en=en, color=color, group=group)
            for key, (pt, en, color, group) in rows.items()
        ),
        groups=tuple(
            LegendClass(id=key, name_pt=pt, name_en=en, color=color, group=key)
            for key, (pt, en, color) in groups.items()
        ),
    )
