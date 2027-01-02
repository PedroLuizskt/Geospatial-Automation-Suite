from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from geosuite.adapters.ibge.malhas import MeshQuality
from geosuite.domain.catalog import THEMES, VECTOR_THEMES
from geosuite.domain.periods import Period
from geosuite.domain.vector_themes.drainage import DrainageNetwork
from geosuite.exceptions import ConfigurationError
from geosuite.rendering.basemaps import Basemap
from geosuite.rendering.labels import Language
from geosuite.rendering.styles import PaperSize
from geosuite.workflows.jobs import (
    CAR,
    DOSSIER_THEMES,
    LAND_COVER,
    LOCATION,
    CarOptions,
    HydrographyOptions,
    LandCoverOptions,
    LocationOptions,
    RasterOptions,
    ThemeSelection,
    UnitSpec,
    VectorOptions,
    describe_plan,
    every_theme,
    load_job,
    not_for,
    parse_job,
    plan_job,
)

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "jobs"
TODAY = date(2026, 12, 30)


def job_of(text: str) -> str:
    return f'[[units]]\nstate = "MG"\n{text}'


def test_the_themes_follow_the_catalogs() -> None:
    assert (LOCATION, LAND_COVER, *THEMES, *VECTOR_THEMES, CAR) == DOSSIER_THEMES
    fields = [name.replace("_", "-") for name in ThemeSelection.model_fields]
    assert tuple(fields) == DOSSIER_THEMES
    defaults = every_theme()
    assert list(defaults) == list(DOSSIER_THEMES)
    assert isinstance(defaults[LOCATION], LocationOptions)
    assert isinstance(defaults[LAND_COVER], LandCoverOptions)
    assert isinstance(defaults["slope"], RasterOptions)
    assert isinstance(defaults["soils"], VectorOptions)
    assert isinstance(defaults["hydrography"], HydrographyOptions)
    assert isinstance(defaults[CAR], CarOptions)


def test_the_juiz_de_fora_example_draws_every_theme() -> None:
    job = load_job(EXAMPLES / "municipio_juiz_de_fora.toml")
    assert job.title == "Dossiê territorial de Juiz de Fora"
    assert job.output.paper is PaperSize.A3
    assert job.output.basemap is Basemap.ESRI
    assert job.output.lang is Language.PT_BR
    assert job.output.data is True
    assert job.run.workers == 4
    assert job.run.quality is MeshQuality.MAXIMA
    (plan,) = plan_job(job, TODAY)
    assert plan.unit.kind == "municipality"
    assert [theme.key for theme in plan.themes] == list(DOSSIER_THEMES)
    assert plan.skipped == ()
    by_key = {theme.key: theme for theme in plan.themes}
    assert by_key["precipitation"].period == Period.span(1991, 2020)
    assert by_key[LAND_COVER].years is not None
    assert by_key["slope"].period is None


def test_the_other_examples() -> None:
    (property_plan,) = plan_job(load_job(EXAMPLES / "imovel_car.toml"), TODAY)
    assert property_plan.unit.kind == "property"
    assert property_plan.unit.car == "MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"
    keys = [theme.key for theme in property_plan.themes]
    assert keys[:3] == [LOCATION, LAND_COVER, "slope"]
    assert keys[-1] == CAR
    assert property_plan.themes[1].years == (1985, 2000, 2010, 2020, 2025)
    batch = load_job(EXAMPLES / "lote_zona_da_mata.toml")
    plans = plan_job(batch, TODAY)
    assert [plan.unit.municipality for plan in plans] == ["Juiz de Fora", "Viçosa", "Muriaé"]
    assert batch.output.data is False
    assert plans[0].themes[1].years == (2025,)


def test_a_job_without_themes_draws_what_suits_each_unit() -> None:
    job = parse_job('[[units]]\nregion = "SE"\n[[units]]\nlegal-amazon = true\n')
    region, amazon = plan_job(job, TODAY)
    expected = [LOCATION, LAND_COVER, *THEMES]
    assert [theme.key for theme in region.themes] == expected
    assert [theme.key for theme in amazon.themes] == expected
    assert region.skipped == ()  # nothing was asked by name
    assert amazon.unit.kind == "legal-amazon"


def test_themes_asked_that_do_not_suit_a_unit_are_skipped_with_a_reason() -> None:
    job = parse_job(
        '[[units]]\nmunicipality = "3136702"\n[[units]]\nstate = "MG"\n'
        '[[units]]\nregion = "3"\n'
        "[themes]\nsoils = true\ncar = true\nslope = false\nevi = {}\n"
    )
    town, state, region = plan_job(job, TODAY)
    assert [theme.key for theme in town.themes] == ["evi", "soils", CAR]
    assert [theme.key for theme in state.themes] == ["evi", "soils"]
    assert [key for key, _ in state.skipped] == [CAR]
    assert [key for key, _ in region.skipped] == ["soils", CAR]


def test_a_job_whose_themes_suit_no_unit_stops() -> None:
    job = parse_job('[[units]]\nregion = "SE"\n[themes]\ncar = true\n')
    with pytest.raises(ConfigurationError, match="No theme of the job suits the region SE"):
        plan_job(job, TODAY)


@pytest.mark.parametrize(
    ("key", "kind", "reason"),
    [
        ("soils", "region", "vector themes"),
        ("hydrography", "legal-amazon", "vector themes"),
        ("car", "state", "CAR theme"),
        ("car", "region", "CAR theme"),
        ("soils", "property", None),
        ("car", "municipality", None),
        ("car", "property", None),
        ("location", "legal-amazon", None),
    ],
)
def test_not_for(key: str, kind: str, reason: str | None) -> None:
    found = not_for(key, kind)  # type: ignore[arg-type]
    if reason is None:
        assert found is None
    else:
        assert found is not None
        assert reason in found


def test_options_are_checked_against_the_themes() -> None:
    job = parse_job(
        job_of(
            "[run]\ndate = 2026-12-30\n[themes]\n"
            'ndvi = { period = "2025-08" }\nland-cover = { years = "1985-2025:20" }\n'
            'hydrography = { network = "50k" }\ncar = { source = "parquet" }\n'
        )
    )
    assert job.run.date == TODAY
    (plan,) = plan_job(job)
    by_key = {theme.key: theme for theme in plan.themes}
    assert by_key["ndvi"].period == Period.span(2025, 2025).with_month(8)
    assert by_key[LAND_COVER].years == (1985, 2005, 2025)
    options = by_key["hydrography"].options
    assert isinstance(options, HydrographyOptions)
    assert options.network is DrainageNetwork.COARSE
    assert [key for key, _ in plan.skipped] == [CAR]


@pytest.mark.parametrize(
    ("themes", "message"),
    [
        ('slope = { period = "2020" }', "themes.slope: The slope report has no period"),
        ('land-cover = { years = "1900" }', "themes.land-cover: MapBiomas"),
        ('precipitation = { period = "1970-1990" }', "themes.precipitation: "),
    ],
)
def test_wrong_periods_name_the_theme(themes: str, message: str) -> None:
    job = parse_job(job_of(f"[themes]\n{themes}\n"))
    with pytest.raises(ConfigurationError, match=message):
        plan_job(job, TODAY)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[[units]\nstate = 'MG'", r"bad\.toml is not valid TOML: .*line 1"),
        ('title = "x"', r"bad\.toml: units: Field required"),
        ("units = []", r"job: list at least one unit"),
        ("themes = 'all'\n[[units]]\nstate = 'MG'", r"themes: Input should be a valid dict"),
        (
            "[[units]]\nstate = 'MG'\nregion = 'SE'",
            r"units\.0: give exactly one of .*state, region",
        ),
        ("[[units]]\nuf = 'MG'", r"units\.0: give exactly one of .*\(found: none\)"),
        ("[[units]]\nstate = 'MG'\nuf = 'MG'", "uf only goes with municipality"),
        ("[[units]]\nstate = 'MG'\narchive = 'a.zip'", "archive only goes with car"),
        ("[[units]]\ncar = 'XX-1'", "Invalid CAR code 'XX-1'"),
        ("[[units]]\nstate = ''", r"units\.0\.state: String should have at least 1 character"),
        ("[[units]]\nstate = 'MG'\ncolor = 'red'", r"units\.0\.color: Extra inputs"),
        (job_of("[themes]\ndeclividade = true"), "unknown theme.*declividade; available: loc"),
        (job_of("[themes]\nland-cover = { year = 2000 }"), r"themes\.land-cover\.year: Extra"),
        (job_of("[themes]\nhydrography = { network = '1k' }"), "Input should be '5k' or '50k'"),
        (job_of("[themes]\nslope = 'yes'"), r"themes\.slope: Input should be a valid dict"),
        (job_of("[run]\nworkers = 40"), r"run\.workers: Input should be less than or equal to 16"),
        (job_of("[output]\nlang = 'es'"), r"output\.lang: Input should be 'pt' or 'en'"),
        ("[unit]\nstate = 'MG'\n[[units]]\nstate = 'SP'", r"job: use either \[unit\] or"),
    ],
)
def test_mistakes_are_named_with_their_place(text: str, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        parse_job(text, name="bad.toml")


def test_a_single_unit_table_and_underscored_keys() -> None:
    job = parse_job('[unit]\nmunicipality = "Juiz de Fora"\nuf = "MG"\n[themes]\nland_cover = true')
    (plan,) = plan_job(job, TODAY)
    assert plan.unit.describe() == "municipality Juiz de Fora (MG)"
    assert [theme.key for theme in plan.themes] == [LAND_COVER]


@pytest.mark.parametrize(
    ("unit", "kind", "words"),
    [
        (UnitSpec(municipality="3136702"), "municipality", "municipality 3136702"),
        (UnitSpec(state="MG"), "state", "state MG"),
        (UnitSpec(region="SE"), "region", "region SE"),
        (UnitSpec(legal_amazon=True), "legal-amazon", "Legal Amazon"),
        (
            UnitSpec(car="MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2"),
            "property",
            "CAR property MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2",
        ),
        (
            UnitSpec(car="MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2", archive=Path("i.zip")),
            "property",
            "CAR property MG-3121605-0C5FDE61120E4BB7B3CD1728A97638E2 (zip i.zip)",
        ),
    ],
)
def test_units_know_their_kind(unit: UnitSpec, kind: str, words: str) -> None:
    assert unit.kind == kind
    assert unit.describe() == words


def test_describe_plan_shows_options_away_from_the_defaults() -> None:
    job = parse_job(
        job_of(
            "[themes]\nlocation = { kmz = true }\nland-cover = { maps = false }\n"
            'precipitation = { period = "1991-2020" }\nsoils = true\ncar = true\n'
        )
    )
    lines = describe_plan(plan_job(job, TODAY))
    assert lines == [
        "unit       state MG",
        "themes     location (kmz=true), land-cover (maps=false), "
        "precipitation (period=1991-2020), soils",
        "skipped    car: the CAR theme is made for a municipality or a CAR property",
    ]


def test_load_job_reports_files_it_cannot_read(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Could not read the job file"):
        load_job(tmp_path / "missing.toml")
    latin = tmp_path / "latin.toml"
    latin.write_bytes('title = "Viçosa"\n'.encode("latin-1"))
    with pytest.raises(ConfigurationError, match="Could not read the job file"):
        load_job(latin)
    good = tmp_path / "job.toml"
    good.write_text('[[units]]\nstate = "MG"\n', encoding="utf-8")
    assert load_job(good).units[0].state == "MG"
    bad = tmp_path / "bad.toml"
    bad.write_text("[[units]]\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match=r"bad\.toml: units\.0: give exactly one"):
        load_job(bad)
