r"""Jobs: a TOML file that says which units to characterize, with which themes, and how.

A job makes a batch reproducible: the file *is* the run, so it can be kept next
to the outputs, versioned and run again. ``geosuite dossier job.toml`` reads it
with :func:`load_job`, turns it into one :class:`UnitPlan` per unit with
:func:`plan_job` and writes one integrated dossier per unit
(:mod:`geosuite.workflows.dossier`).

A job file::

    title = "Dossiê territorial de Juiz de Fora"

    [output]
    folder = "outputs"
    paper = "a3"
    lang = "pt"

    [[units]]
    municipality = "Juiz de Fora"
    uf = "MG"

    [themes]
    location = true
    land-cover = { years = "1985-2025:10" }
    slope = true
    precipitation = { period = "1991-2020" }
    hydrography = { network = "5k" }
    car = true

Without ``[themes]`` every theme that suits the unit is drawn. A theme that
does not suit a unit (the CAR of a state, the vector themes of a macro-region)
is left out of that unit with a note, so one job can mix kinds of units.
Relative paths are read from the folder ``geosuite`` runs in, as on the
command line. Every mistake (a typo in a key, a year outside the data, a CAR
code without its state) stops the job before anything is downloaded, with the
place of the mistake in the file.

Example:
    >>> job = parse_job('[[units]]\nstate = "MG"\n[themes]\nslope = true\n')
    >>> [theme.key for theme in plan_job(job)[0].themes]
    ['slope']
"""

from __future__ import annotations

import datetime
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from geosuite.adapters.ibge.malhas import MeshQuality
from geosuite.domain.car import car_unit
from geosuite.domain.catalog import THEMES, VECTOR_THEMES, land_cover_dataset
from geosuite.domain.periods import Period
from geosuite.domain.vector_themes.drainage import DrainageNetwork, DrainageTheme
from geosuite.exceptions import ConfigurationError, GeoSuiteError
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize

LOCATION: Final = "location"
LAND_COVER: Final = "land-cover"
CAR: Final = "car"
DOSSIER_THEMES: Final[tuple[str, ...]] = (LOCATION, LAND_COVER, *THEMES, *VECTOR_THEMES, CAR)
"""Every theme of a dossier, in the order of its pages."""
MAX_WORKERS: Final = 16

type UnitKind = Literal["municipality", "state", "region", "legal-amazon", "property"]
_UNIT_KEYS: Final = ("municipality", "state", "region", "legal_amazon", "car")
_VECTOR_KINDS: Final[frozenset[str]] = frozenset({"municipality", "state", "property"})
_CAR_KINDS: Final[frozenset[str]] = frozenset({"municipality", "property"})


def _kebab(name: str) -> str:
    return name.replace("_", "-")


class _Section(BaseModel):
    """A table of the job file: unknown keys are mistakes, values never change."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class LocationOptions(_Section):
    """``location``: the location map.

    Attributes:
        kmz: Also write the boundary as KMZ (Google Earth) with the data files.
    """

    kmz: bool = False


class LandCoverOptions(_Section):
    """``land-cover``: MapBiomas land use and land cover, as ``geosuite report land-cover``.

    Attributes:
        years: ``"1985,2000,2025"``, ``"2015-2025"``, ``"1985-2025:5"``, ``"all"``,
            ``"last"`` or ``"default"`` (one per decade and the last).
        transitions: Measure the class changes, first to last year.
        maps: One map page per year (the summary page is always drawn).
    """

    years: str = "default"
    transitions: bool = True
    maps: bool = True


class RasterOptions(_Section):
    """A raster theme (``slope``, ``precipitation``, ``ndvi``...).

    Attributes:
        period: As ``--period`` of ``geosuite report <theme>``; ``None`` uses
            the theme's default (themes without a period reject any).
    """

    period: str | None = None


class VectorOptions(_Section):
    """A polygon theme of the IBGE (``soils``, ``geomorphology``, ``vegetation``, ``biomes``)."""


class HydrographyOptions(_Section):
    """``hydrography``: the ANA drainage network.

    Attributes:
        network: ``"5k"`` or ``"50k"``; ``None`` chooses by the area of the unit.
    """

    network: DrainageNetwork | None = None


class CarOptions(_Section):
    """``car``: the CAR dossier of a municipality, or the characterization of a property.

    Attributes:
        source: Perimeters from the SICAR GeoServer (``"wfs"``) or the
            GeoParquet copy on Source Cooperative (``"parquet"``).
    """

    source: Literal["wfs", "parquet"] = "wfs"


type ThemeOptions = (
    LocationOptions
    | LandCoverOptions
    | RasterOptions
    | VectorOptions
    | HydrographyOptions
    | CarOptions
)
"""Options of one theme of a job."""

_OPTIONS: Final[dict[str, type[ThemeOptions]]] = {
    LOCATION: LocationOptions,
    LAND_COVER: LandCoverOptions,
    **dict.fromkeys(THEMES, RasterOptions),
    **{
        key: HydrographyOptions if isinstance(theme, DrainageTheme) else VectorOptions
        for key, theme in VECTOR_THEMES.items()
    },
    CAR: CarOptions,
}


class ThemeSelection(_Section):
    """``[themes]``: each theme is ``true``, ``false`` or a table of its options.

    Themes left out are not drawn; ``true`` takes the defaults.
    """

    model_config = ConfigDict(alias_generator=_kebab, populate_by_name=True)

    location: LocationOptions | None = None
    land_cover: LandCoverOptions | None = None
    slope: RasterOptions | None = None
    soil_texture: RasterOptions | None = None
    soil_carbon: RasterOptions | None = None
    precipitation: RasterOptions | None = None
    surface_temperature: RasterOptions | None = None
    ndvi: RasterOptions | None = None
    evi: RasterOptions | None = None
    forest_type: RasterOptions | None = None
    tree_proximate_people: RasterOptions | None = None
    soils: VectorOptions | None = None
    geomorphology: VectorOptions | None = None
    vegetation: VectorOptions | None = None
    biomes: VectorOptions | None = None
    hydrography: HydrographyOptions | None = None
    car: CarOptions | None = None

    @model_validator(mode="before")
    @classmethod
    def _known_themes(cls, data: Any) -> Any:
        """Name the themes that exist when a key is not one of them."""
        if isinstance(data, Mapping):
            unknown = [key for key in data if _kebab(str(key)) not in _OPTIONS]
            if unknown:
                known = ", ".join(DOSSIER_THEMES)
                raise ValueError(f"unknown theme(s) {', '.join(unknown)}; available: {known}")
        return data

    @field_validator("*", mode="before")
    @classmethod
    def _switch(cls, value: Any) -> Any:
        """``true`` takes the defaults and ``false`` leaves the theme out."""
        if value is True:
            return {}
        if value is False:
            return None
        return value

    def chosen(self) -> dict[str, ThemeOptions]:
        """The themes drawn, in the order of the dossier, with their options."""
        chosen: dict[str, ThemeOptions] = {}
        for key in DOSSIER_THEMES:
            value = getattr(self, key.replace("-", "_"))
            if value is not None:
                chosen[key] = value
        return chosen


def every_theme() -> dict[str, ThemeOptions]:
    """Every theme with its defaults: what a job without ``[themes]`` draws."""
    return {key: _OPTIONS[key]() for key in DOSSIER_THEMES}


class UnitSpec(_Section):
    """One ``[[units]]`` entry, which names exactly one unit.

    The unit is one of ``municipality`` (with ``uf`` when needed), ``state``,
    ``region``, ``legal-amazon`` or ``car``.

    Attributes:
        municipality: Name or 7-digit IBGE code.
        uf: State of the municipality (``"MG"``, ``"31"``, ``"Minas Gerais"``),
            needed when the name exists in several states.
        state: Acronym, IBGE code or name.
        region: Name, IBGE code or acronym of a macro-region.
        legal_amazon: ``true`` for the Legal Amazon (LC 124/2007).
        car: CAR code of a rural property (``UF-GEOCODE-HASH``).
        archive: Zip of the property downloaded from the SICAR public
            consultation: its perimeter and themes are read from it, offline.
    """

    model_config = ConfigDict(alias_generator=_kebab, populate_by_name=True)

    municipality: str | None = Field(default=None, min_length=1)
    uf: str | None = Field(default=None, min_length=1)
    state: str | None = Field(default=None, min_length=1)
    region: str | None = Field(default=None, min_length=1)
    legal_amazon: bool = False
    car: str | None = Field(default=None, min_length=1)
    archive: Path | None = None

    @model_validator(mode="after")
    def _one_unit(self) -> UnitSpec:
        """Exactly one unit per entry, with only the keys that suit it."""
        given = [key for key in _UNIT_KEYS if getattr(self, key) not in (None, False)]
        if len(given) != 1:
            names = ", ".join(_kebab(key) for key in _UNIT_KEYS)
            found = ", ".join(_kebab(key) for key in given) or "none"
            raise ValueError(f"give exactly one of {names} (found: {found})")
        if self.uf is not None and self.municipality is None:
            raise ValueError("uf only goes with municipality")
        if self.archive is not None and self.car is None:
            raise ValueError("archive only goes with car")
        if self.car is not None:
            try:
                car_unit(self.car)
            except GeoSuiteError as exc:
                raise ValueError(str(exc)) from None
        return self

    @property
    def kind(self) -> UnitKind:
        """What the entry names."""
        if self.municipality is not None:
            return "municipality"
        if self.state is not None:
            return "state"
        if self.region is not None:
            return "region"
        if self.car is not None:
            return "property"
        return "legal-amazon"

    def describe(self) -> str:
        """The entry in words, as written in the job (``municipality Juiz de Fora (MG)``).

        Example:
            >>> UnitSpec(municipality="Juiz de Fora", uf="MG").describe()
            'municipality Juiz de Fora (MG)'
        """
        if self.municipality is not None:
            where = f" ({self.uf})" if self.uf else ""
            return f"municipality {self.municipality}{where}"
        if self.state is not None:
            return f"state {self.state}"
        if self.region is not None:
            return f"region {self.region}"
        if self.car is not None:
            return f"CAR property {self.car}" + (f" (zip {self.archive})" if self.archive else "")
        return "Legal Amazon"


class OutputSpec(_Section):
    """``[output]``: where the dossiers go and how they are printed.

    Attributes:
        folder: Folder of the dossiers (``<folder>/<unit>_dossie.pdf``).
        paper: Page format of every page.
        basemap: Background of the maps.
        lang: Language of every text (``"pt"`` or ``"en"``).
        data: Also write the JSON, CSV and GeoPackage of each theme in a
            folder beside the PDF.
        png: Also write one PNG per page in that folder.
        author: Printed in the stamps (``GEOSUITE_AUTHOR`` when absent).
        organization: Printed in the stamps (``GEOSUITE_ORGANIZATION`` when absent).
    """

    folder: Path = Path("outputs")
    paper: PaperSize = PaperSize.A3
    basemap: Basemap = Basemap.ESRI
    lang: Language = Language.PT_BR
    data: bool = True
    png: bool = False
    author: str | None = Field(default=None, min_length=1)
    organization: str | None = Field(default=None, min_length=1)


class RunSpec(_Section):
    """``[run]``: how the job runs.

    Attributes:
        workers: Themes measured at the same time (Earth Engine, WFS and the
            SICAR answer in parallel); pages are always drawn one by one.
        strict: Stop at the first theme that fails instead of leaving it out.
        quality: Detail of the IBGE boundary that is measured.
        date: Date printed in the stamps and from which default periods are
            counted (today when absent), so a job can be run again exactly.
    """

    workers: int = Field(default=4, ge=1, le=MAX_WORKERS)
    strict: bool = False
    quality: MeshQuality = MeshQuality.MAXIMA
    date: datetime.date | None = None


class Job(_Section):
    """A job file: what to characterize, with which themes, and how.

    Attributes:
        title: Printed on the contents page of every dossier of the job.
        output: Where the dossiers go and how they are printed.
        run: How the job runs.
        units: The units, one dossier each (``[[units]]``, or a single ``[unit]``).
        themes: The themes; ``None`` draws every theme that suits each unit.
    """

    title: str | None = Field(default=None, min_length=1)
    output: OutputSpec = OutputSpec()
    run: RunSpec = RunSpec()
    units: tuple[UnitSpec, ...]
    themes: ThemeSelection | None = None

    @model_validator(mode="before")
    @classmethod
    def _single_unit(cls, data: Any) -> Any:
        """Accept ``[unit]`` for a job of one unit."""
        if isinstance(data, Mapping) and "unit" in data:
            if "units" in data:
                raise ValueError("use either [unit] or [[units]], not both")
            rest = {key: value for key, value in data.items() if key != "unit"}
            return {**rest, "units": [data["unit"]]}
        return data

    @model_validator(mode="after")
    def _some_unit(self) -> Job:
        """A job without units would do nothing."""
        if not self.units:
            raise ValueError("list at least one unit ([[units]])")
        return self

    def chosen_themes(self) -> dict[str, ThemeOptions]:
        """The themes asked for, in dossier order (every theme without ``[themes]``)."""
        return every_theme() if self.themes is None else self.themes.chosen()


@dataclass(frozen=True, slots=True)
class PlannedTheme:
    """A theme of one unit, with its options already checked.

    Attributes:
        key: Key of the theme (see :data:`DOSSIER_THEMES`).
        options: Options from the job.
        years: Years of the land cover theme.
        period: Period of a raster theme (``None``: the theme's default).
    """

    key: str
    options: ThemeOptions
    years: tuple[int, ...] | None = None
    period: Period | None = None


@dataclass(frozen=True, slots=True)
class UnitPlan:
    """What the job draws for one unit.

    Attributes:
        unit: The entry of the job.
        themes: Themes drawn, in dossier order.
        skipped: ``(theme, reason)`` for themes asked for that do not suit the unit.
    """

    unit: UnitSpec
    themes: tuple[PlannedTheme, ...]
    skipped: tuple[tuple[str, str], ...] = ()


def not_for(key: str, kind: UnitKind) -> str | None:
    """Why ``key`` does not suit a unit of ``kind``, or ``None`` when it does.

    Example:
        >>> not_for("car", "state")
        'the CAR theme is made for a municipality or a CAR property'
        >>> not_for("slope", "region") is None
        True
    """
    if key in VECTOR_THEMES and kind not in _VECTOR_KINDS:
        return "vector themes are read for municipalities, states and CAR properties"
    if key == CAR and kind not in _CAR_KINDS:
        return "the CAR theme is made for a municipality or a CAR property"
    return None


def _checked(key: str, options: ThemeOptions, today: datetime.date) -> PlannedTheme:
    """Parse the years or the period of a theme, naming the theme on failure."""
    try:
        if isinstance(options, LandCoverOptions):
            years = land_cover_dataset().parse_years(options.years)
            return PlannedTheme(key, options, years=years)
        if isinstance(options, RasterOptions) and options.period is not None:
            period = THEMES[key].parse_period(options.period, today)
            return PlannedTheme(key, options, period=period)
    except ValueError as exc:
        raise ConfigurationError(f"themes.{key}: {exc}") from None
    return PlannedTheme(key, options)


def plan_job(job: Job, today: datetime.date | None = None) -> tuple[UnitPlan, ...]:
    """Check every theme of the job and list what each unit gets, without any download.

    Args:
        job: A job from :func:`load_job` or :func:`parse_job`.
        today: Date default periods are counted from: ``job.run.date``, else today.

    Raises:
        ConfigurationError: If a year or a period does not suit its theme, or no
            theme asked for suits a unit.
    """
    day = job.run.date or today or datetime.date.today()
    asked = job.chosen_themes()
    checked = {key: _checked(key, options, day) for key, options in asked.items()}
    plans: list[UnitPlan] = []
    for unit in job.units:
        reasons = {key: not_for(key, unit.kind) for key in checked}
        themes = tuple(checked[key] for key, reason in reasons.items() if reason is None)
        if not themes:
            raise ConfigurationError(f"No theme of the job suits the {unit.describe()}")
        skipped = () if job.themes is None else _skipped(reasons)
        plans.append(UnitPlan(unit=unit, themes=themes, skipped=skipped))
    return tuple(plans)


def _skipped(reasons: Mapping[str, str | None]) -> tuple[tuple[str, str], ...]:
    """Themes asked for by name that do not suit the unit (a job of every theme skips quietly)."""
    return tuple((key, reason) for key, reason in reasons.items() if reason is not None)


def _problems(error: ValidationError) -> str:
    """One ``place: message`` per problem, with the place as written in the file."""
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'job'}: "
        f"{item['msg'].removeprefix('Value error, ')}"
        for item in error.errors()
    )


def parse_job(text: str, *, name: str = "job") -> Job:
    """Read a job from TOML text.

    Args:
        text: Content of a job file.
        name: Name of the file, for messages.

    Raises:
        ConfigurationError: If the text is not TOML or not a valid job; the
            message names the file and the place of each problem.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"{name} is not valid TOML: {exc}") from None
    try:
        return Job.model_validate(data)
    except ValidationError as exc:
        raise ConfigurationError(f"{name}: {_problems(exc)}") from None


def load_job(path: Path) -> Job:
    """Read and check a job file.

    Raises:
        ConfigurationError: If the file cannot be read or is not a valid job.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigurationError(f"Could not read the job file {path}: {exc}") from None
    return parse_job(text, name=str(path))


def describe_plan(plans: Sequence[UnitPlan]) -> list[str]:
    r"""The plan in lines of text, for ``geosuite dossier --check``.

    Example:
        >>> job = parse_job('[[units]]\nregion = "SE"\n[themes]\nslope = true\nsoils = true\n')
        >>> print("\n".join(describe_plan(plan_job(job))))
        unit       region SE
        themes     slope
        skipped    soils: vector themes are read for municipalities, states and CAR properties
    """
    lines: list[str] = []
    for plan in plans:
        lines.append(f"unit       {plan.unit.describe()}")
        lines.append(f"themes     {', '.join(_with_options(theme) for theme in plan.themes)}")
        lines += [f"skipped    {key}: {reason}" for key, reason in plan.skipped]
    return lines


def _with_options(theme: PlannedTheme) -> str:
    """``key`` or ``key (option=value, ...)`` for options away from their defaults."""
    changed = theme.options.model_dump(exclude_defaults=True, mode="json")
    if not changed:
        return theme.key
    shown = (f"{name}={_toml_value(value)}" for name, value in changed.items())
    return f"{theme.key} ({', '.join(shown)})"


def _toml_value(value: object) -> str:
    """A value as written in the job file: ``true``, ``false``, numbers and words as they are."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
