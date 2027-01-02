"""Use case: ``geosuite doctor``, a diagnosis of everything a report depends on.

Each check returns a :class:`Check` with a status (``OK``, ``AVISO`` or
``ERRO``), what was found and, when something is wrong, what to do:

* **Python** and the **geosuite** version;
* **PROJ** (through pyproj): its version, the EPSG database (``EPSG:10857``
  needs EPSG v12) and the ``PROJ_DATA`` / ``PROJ_LIB`` variables. PostGIS and
  QGIS installers on Windows set them to their own, older PROJ, and pyproj
  then loads the wrong ``proj.db`` (the classic ``DATABASE.LAYOUT.VERSION``
  error);
* **GDAL** (bundled in pyogrio): its version, the drivers the exports use
  and the ``GDAL_DATA`` variable, set by the same installers;
* the **settings** (``GEOSUITE_*`` and ``.env``), the **cache** folder (it
  must be writable, with room to grow) and the fonts of the maps;
* the optional **extras** (Earth Engine, DuckDB);
* **Earth Engine**: the project and the credentials; with ``--ee`` the
  session is started and one small request is made;
* the **web services** of every source, one light request each (unless
  ``--offline``), the SICAR through its own TLS settings.

Nothing here changes the environment: the hints say what to change.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import pyproj
from pyproj.database import get_database_metadata
from pyproj.exceptions import ProjError

from geosuite import __version__
from geosuite.adapters.earthengine.session import EarthEngineSession, read_service_account
from geosuite.adapters.http import HttpGetter
from geosuite.adapters.ibge.localidades import IBGE_API
from geosuite.adapters.ibge.malhas import GEOJSON_MEDIA_TYPE, MALHAS_URL
from geosuite.adapters.sicar.consulta import CONSULTA_WFS, THEME_LAYERS, WORKSPACE
from geosuite.adapters.sicar.consulta import WFS_VERSION as CONSULTA_VERSION
from geosuite.adapters.sicar.geoserver import SICAR_WFS, layer_of
from geosuite.adapters.sicar.geoserver import WFS_VERSION as SICAR_VERSION
from geosuite.config import Settings
from geosuite.domain.vector_themes.drainage import ANA_SPR
from geosuite.domain.vector_themes.ibge import IBGE_CREN_WFS
from geosuite.domain.vector_themes.soils import SOIL_ORDERS
from geosuite.exceptions import GeoSuiteError
from geosuite.rendering.styles import sans_serif_family

MIN_PYTHON: Final = (3, 12)
MIN_EPSG_MAJOR: Final = 12
"""EPSG v12 defines SIRGAS 2000 / Brazil Albers (EPSG:10857), the area projection."""
MIN_FREE_BYTES: Final = 2 * 1024**3
"""Below 2 GiB free, a state's Earth Engine pixels and WFS pages may not fit."""
DRIVERS: Final = ("GPKG", "GeoJSON", "FlatGeobuf", "ESRI Shapefile")
"""GDAL drivers the exports write (KML and KMZ are written without GDAL)."""
PROJ_VARIABLES: Final = ("PROJ_DATA", "PROJ_LIB")
EE_CREDENTIALS: Final = Path("~/.config/earthengine/credentials")
"""Where ``earthengine authenticate`` saves the user token (on every OS)."""
ESRI_IMAGERY: Final = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer"


class Status(StrEnum):
    """Outcome of a check, named as the log markers."""

    OK = "OK"
    WARNING = "AVISO"
    ERROR = "ERRO"


@dataclass(frozen=True, slots=True)
class Check:
    """One line of the diagnosis.

    Attributes:
        name: What was checked (``proj``, ``ibge malhas``...).
        status: OK, AVISO or ERRO.
        detail: What was found.
        hint: What to do, when the status is not OK.
    """

    name: str
    status: Status
    detail: str
    hint: str | None = None


def ok(name: str, detail: str) -> Check:
    """A check that passed."""
    return Check(name, Status.OK, detail)


def warning(name: str, detail: str, hint: str) -> Check:
    """A check that found something to look at, which does not stop the reports."""
    return Check(name, Status.WARNING, detail, hint)


def error(name: str, detail: str, hint: str) -> Check:
    """A check that found something a report needs and does not have."""
    return Check(name, Status.ERROR, detail, hint)


def check_python(version: tuple[int, int, int] | None = None) -> Check:
    """The interpreter, and the geosuite version it runs."""
    found = version or (sys.version_info.major, sys.version_info.minor, sys.version_info.micro)
    text = f"{'.'.join(map(str, found))} ({platform.platform()}), geosuite {__version__}"
    if found[:2] < MIN_PYTHON:
        return error("python", text, "geosuite needs Python 3.12 or later")
    return ok("python", text)


def check_proj(environ: Mapping[str, str] | None = None) -> list[Check]:
    """PROJ, its EPSG database and the variables that can point pyproj elsewhere."""
    environ = os.environ if environ is None else environ
    checks: list[Check] = []
    epsg = get_database_metadata("EPSG.VERSION") or "unknown"
    detail = f"{pyproj.proj_version_str} (pyproj {pyproj.__version__}, EPSG {epsg})"
    try:
        albers = pyproj.CRS.from_epsg(10857)
        pyproj.Transformer.from_crs(4674, albers, always_xy=True).transform(-43.35, -21.76)
    except ProjError as exc:
        checks.append(
            error(
                "proj",
                f"{detail}: {exc}",
                "pyproj cannot read its database; see the PROJ variables below and "
                'reinstall with pip install --force-reinstall "pyproj>=3.8"',
            )
        )
    else:
        major = epsg.removeprefix("v").split(".", 1)[0]
        if not major.isdigit() or int(major) < MIN_EPSG_MAJOR:
            checks.append(
                warning("proj", detail, 'EPSG v12 or later is expected: pip install "pyproj>=3.8"')
            )
        else:
            checks.append(ok("proj", detail))
    for variable in PROJ_VARIABLES:
        value = environ.get(variable)
        if value:
            checks.append(
                warning(
                    variable.lower(),
                    f"{variable}={value}",
                    f"pyproj brings its own PROJ data; this variable (often set by PostGIS or "
                    f"QGIS) makes it read another proj.db. Remove {variable} for geosuite, or "
                    "set it in a separate shell",
                )
            )
    return checks


def check_gdal(environ: Mapping[str, str] | None = None, module: Any | None = None) -> list[Check]:
    """GDAL as bundled in pyogrio, the drivers the exports need and ``GDAL_DATA``."""
    environ = os.environ if environ is None else environ
    gdal: Any = module
    if gdal is None:
        import pyogrio  # noqa: PLC0415 - loads GDAL; only this check needs it

        gdal = pyogrio
    detail = f"{gdal.__gdal_version_string__} (pyogrio {gdal.__version__})"
    drivers = gdal.list_drivers()
    missing = [name for name in DRIVERS if "w" not in str(drivers.get(name, ""))]
    checks = [
        error(
            "gdal",
            f"{detail}; cannot write {', '.join(missing)}",
            'reinstall pyogrio: pip install --force-reinstall "pyogrio>=0.10"',
        )
        if missing
        else ok("gdal", f"{detail}; writes {', '.join(DRIVERS)}")
    ]
    value = environ.get("GDAL_DATA")
    if value:
        checks.append(
            warning(
                "gdal_data",
                f"GDAL_DATA={value}",
                "pyogrio brings its own GDAL data; this variable (often set by PostGIS or "
                "QGIS) may point it to another GDAL. Remove GDAL_DATA for geosuite",
            )
        )
    return checks


def check_cache(settings: Settings, *, min_free: int = MIN_FREE_BYTES) -> Check:
    """The cache folder exists or can be made, is writable and has room."""
    folder = settings.cache_dir
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".doctor-"):
            pass
    except OSError as exc:
        return error(
            "cache",
            f"{folder}: {exc}",
            "set GEOSUITE_CACHE_DIR to a folder you can write to",
        )
    free = shutil.disk_usage(folder).free
    detail = f"{folder} ({free / 1024**3:,.1f} GiB free)"
    if free < min_free:
        return warning(
            "cache",
            detail,
            "free some space or move the cache (GEOSUITE_CACHE_DIR); 'geosuite cache clear "
            "--older-than 90' removes old downloads",
        )
    return ok("cache", detail)


def check_fonts(family: Callable[[], str] = sans_serif_family) -> Check:
    """The sans-serif family of the maps: Arial when installed, else the bundled DejaVu Sans."""
    found = family()
    if found == "Arial":
        return ok("fonts", "Arial (as the v1 maps)")
    return warning(
        "fonts",
        f"{found} (Arial not installed)",
        "maps are printed with DejaVu Sans; install Arial (ttf-mscorefonts) for the v1 look",
    )


def check_extras(find: Callable[[str], object] = importlib.util.find_spec) -> list[Check]:
    """The optional dependencies: Earth Engine for the raster themes, DuckDB for GeoParquet."""
    extras = (
        ("extra ee", "ee", "earthengine-api", "the raster and land cover themes"),
        ("extra parquet", "duckdb", "duckdb", "the CAR read from the GeoParquet copy"),
    )
    checks: list[Check] = []
    for name, module, distribution, used in extras:
        extra = name.split()[-1]
        if find(module) is None:
            checks.append(
                warning(
                    name,
                    f"{distribution} not installed",
                    f'needed for {used}: pip install -e ".[{extra}]"',
                )
            )
        else:
            checks.append(ok(name, f"{distribution} installed, for {used}"))
    return checks


def check_earth_engine(
    settings: Settings,
    *,
    connect: bool = False,
    session: EarthEngineSession | None = None,
    credentials: Path = EE_CREDENTIALS,
) -> Check:
    """The project and credentials of Earth Engine; ``connect`` also starts the session.

    Args:
        settings: Project and service-account key.
        connect: Start the session and make one small request.
        session: The session to start (tests pass one on a fake module).
        credentials: Where the user token of ``earthengine authenticate`` is saved.
    """
    key = settings.ee_service_account_key
    project = settings.ee_project
    if key is not None:
        try:
            email, key_project = read_service_account(key)
        except GeoSuiteError as exc:
            return error("earth engine", str(exc), "fix GEOSUITE_EE_SERVICE_ACCOUNT_KEY")
        project = project or key_project
        who = f"service account {email}"
    elif credentials.expanduser().is_file():
        who = "user credentials"
    else:
        return warning(
            "earth engine",
            "no credentials",
            "run 'earthengine authenticate' once (or set GEOSUITE_EE_SERVICE_ACCOUNT_KEY); "
            "reports read from the cache need none",
        )
    if not project:
        return warning(
            "earth engine",
            f"{who}, no project",
            "set GEOSUITE_EE_PROJECT to a Cloud project registered for Earth Engine",
        )
    detail = f"project {project}, {who}"
    if not connect:
        return ok("earth engine", f"{detail} (not contacted; --ee to start a session)")
    started = session or EarthEngineSession(project, service_account_key=key)
    try:
        ee = started.module()
        ee.Number(1).getInfo()
    except Exception as exc:  # GeoSuiteError, ee.EEException, google.auth and HTTP errors
        return error(
            "earth engine",
            f"{detail}: {type(exc).__name__}: {exc}",
            "check the project registration at https://code.earthengine.google.com/register",
        )
    return ok("earth engine", f"{detail}, session started")


@dataclass(frozen=True, slots=True)
class Probe:
    """One light request to a web service.

    Attributes:
        name: The service.
        url: Address requested.
        params: Query parameters.
        used: What the service is used for, for the hint.
    """

    name: str
    url: str
    params: Mapping[str, str]
    used: str


PROBES: Final[tuple[Probe, ...]] = (
    Probe("ibge localidades", f"{IBGE_API}/v1/localidades/regioes", {}, "names and codes"),
    Probe(
        "ibge malhas",
        f"{MALHAS_URL}/regioes/3",
        {"formato": GEOJSON_MEDIA_TYPE, "qualidade": "minima"},
        "every boundary",
    ),
    Probe(
        "ibge geoserver",
        IBGE_CREN_WFS,
        {
            "service": "WFS",
            "version": "2.0.0",
            "request": "DescribeFeatureType",
            "typeNames": SOIL_ORDERS.name,
        },
        "soils, geomorphology, vegetation and biomes",
    ),
    Probe("ana snirh", ANA_SPR, {"f": "json"}, "hydrography"),
    Probe(
        "sicar geoserver",
        SICAR_WFS,
        {
            "service": "WFS",
            "version": SICAR_VERSION,
            "request": "DescribeFeatureType",
            "typeNames": layer_of("AC"),
        },
        "CAR perimeters",
    ),
    Probe(
        "sicar consulta",
        CONSULTA_WFS,
        {
            "service": "WFS",
            "version": CONSULTA_VERSION,
            "request": "DescribeFeatureType",
            "typeName": f"{WORKSPACE}:{THEME_LAYERS[0][0]}",
        },
        "the declared themes of a CAR property",
    ),
    Probe("esri imagery", ESRI_IMAGERY, {"f": "json"}, "the satellite basemap"),
)
"""Every web service of the reports, with a request that answers in a few kilobytes."""


def check_services(http: HttpGetter, probes: Sequence[Probe] = PROBES) -> list[Check]:
    """One light request to each service; a failure says which reports it affects."""
    checks: list[Check] = []
    for probe in probes:
        try:
            body = http.get_bytes(probe.url, params=probe.params)
        except GeoSuiteError as exc:
            checks.append(
                error(
                    probe.name,
                    str(exc),
                    f"{probe.used} cannot be downloaded now; cached copies still work (--offline)",
                )
            )
        else:
            checks.append(ok(probe.name, f"answered ({len(body):,} bytes)"))
    return checks


def run_doctor(
    settings: Settings,
    *,
    http: HttpGetter | None = None,
    connect_ee: bool = False,
    environ: Mapping[str, str] | None = None,
) -> list[Check]:
    """Every check, in order; the web services only when ``http`` is given.

    Args:
        settings: Settings in effect.
        http: Client for the service probes; ``None`` skips them (``--offline``).
        connect_ee: Start an Earth Engine session.
        environ: Environment variables (the process environment by default).
    """
    checks = [check_python(), *check_proj(environ), *check_gdal(environ)]
    checks += [check_cache(settings), check_fonts(), *check_extras()]
    checks.append(check_earth_engine(settings, connect=connect_ee))
    if http is not None:
        checks += check_services(http)
    return checks


def format_check(check: Check) -> list[str]:
    """The lines of a check: marker, name and detail, then the hint indented.

    Example:
        >>> format_check(warning("fonts", "DejaVu Sans", "install Arial"))
        ['[AVISO] fonts             DejaVu Sans', '        -> install Arial']
    """
    lines = [f"{f'[{check.status.value}]':<7} {check.name:<17} {check.detail}"]
    if check.hint:
        lines.append(f"        -> {check.hint}")
    return lines
