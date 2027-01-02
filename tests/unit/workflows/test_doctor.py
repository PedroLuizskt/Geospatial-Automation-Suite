from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pyproj
import pytest
from pyproj.exceptions import CRSError

from geosuite import __version__
from geosuite.adapters.earthengine.session import EarthEngineSession
from geosuite.config import Settings, load_settings
from geosuite.exceptions import DataSourceError
from geosuite.workflows import doctor
from geosuite.workflows.doctor import (
    DRIVERS,
    PROBES,
    Check,
    Probe,
    Status,
    check_cache,
    check_earth_engine,
    check_extras,
    check_fonts,
    check_gdal,
    check_proj,
    check_python,
    check_services,
    format_check,
    run_doctor,
)


@pytest.fixture(autouse=True)
def _no_local_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the project, key and author of this machine (variables or ``.env``) out."""
    for name in (
        "GEOSUITE_EE_PROJECT",
        "GEOSUITE_EE_SERVICE_ACCOUNT_KEY",
        "GEOSUITE_CACHE_DIR",
        "GEOSUITE_CACHE_TTL_DAYS",
        "GEOSUITE_HTTP_TIMEOUT",
        "GEOSUITE_HTTP_RETRIES",
        "GEOSUITE_AUTHOR",
        "GEOSUITE_ORGANIZATION",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # the .env of the repository is read from the working folder


def settings_in(tmp_path: Path, **values: Any) -> Settings:
    return load_settings(cache_dir=tmp_path / "cache", **values)


def statuses(checks: list[Check]) -> list[tuple[str, Status]]:
    return [(check.name, check.status) for check in checks]


def test_python() -> None:
    assert check_python((3, 12, 2)).status is Status.OK
    old = check_python((3, 11, 9))
    assert old.status is Status.ERROR
    assert old.detail.startswith("3.11.9 (")
    assert check_python().detail.endswith(f"geosuite {__version__}")


def test_proj_and_the_variables_installers_leave_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    (clean,) = check_proj({})
    assert clean.status is Status.OK
    assert "EPSG v" in clean.detail
    found = check_proj({"PROJ_LIB": r"C:\Program Files\PostgreSQL\16\share\contrib\proj"})
    assert statuses(found) == [("proj", Status.OK), ("proj_lib", Status.WARNING)]
    assert found[1].hint is not None
    assert "PostGIS" in found[1].hint
    monkeypatch.setattr(doctor, "get_database_metadata", lambda _key: "v11.016")
    (old,) = check_proj({})
    assert old.status is Status.WARNING
    monkeypatch.setattr(doctor, "get_database_metadata", lambda _key: None)
    assert check_proj({})[0].status is Status.WARNING  # an unknown version

    def broken(_code: int) -> pyproj.CRS:
        raise CRSError("proj.db: DATABASE.LAYOUT.VERSION.MINOR = 2 whereas >= 4 is expected")

    monkeypatch.setattr(pyproj.CRS, "from_epsg", broken)
    (failed,) = check_proj({"PROJ_DATA": ""})
    assert failed.status is Status.ERROR
    assert "DATABASE.LAYOUT" in failed.detail


def test_gdal_drivers_and_gdal_data() -> None:
    (bundled,) = check_gdal({})
    assert bundled.status is Status.OK
    assert bundled.detail.endswith(", ".join(DRIVERS))
    lacking = SimpleNamespace(
        __gdal_version_string__="3.4.0",
        __version__="0.6.0",
        list_drivers=lambda: {"GPKG": "rw", "GeoJSON": "r"},
    )
    checks = check_gdal({"GDAL_DATA": "/opt/postgis/gdal-data"}, module=lacking)
    assert statuses(checks) == [("gdal", Status.ERROR), ("gdal_data", Status.WARNING)]
    assert "cannot write GeoJSON, FlatGeobuf, ESRI Shapefile" in checks[0].detail


def test_cache_folder(tmp_path: Path) -> None:
    good = check_cache(settings_in(tmp_path))
    assert good.status is Status.OK
    assert "GiB free" in good.detail
    assert list((tmp_path / "cache").iterdir()) == []  # the probe file is gone
    assert check_cache(settings_in(tmp_path), min_free=2**62).status is Status.WARNING
    blocked = tmp_path / "file"
    blocked.write_text("not a folder", encoding="utf-8")
    assert check_cache(load_settings(cache_dir=blocked)).status is Status.ERROR


def test_fonts_and_extras() -> None:
    assert check_fonts(lambda: "Arial").status is Status.OK
    assert check_fonts(lambda: "DejaVu Sans").status is Status.WARNING
    missing = check_extras(lambda _module: None)
    assert statuses(missing) == [
        ("extra ee", Status.WARNING),
        ("extra parquet", Status.WARNING),
    ]
    assert missing[0].hint == 'needed for the raster and land cover themes: pip install -e ".[ee]"'
    assert {check.status for check in check_extras(lambda module: module)} == {Status.OK}


class FakeEe:
    def __init__(self, *, fails: bool = False) -> None:
        self.fails = fails
        self.initialized = 0

    def Initialize(self, *_args: Any, **_kwargs: Any) -> None:  # noqa: N802 - ee API
        self.initialized += 1

    def Number(self, value: int) -> Any:  # noqa: N802 - ee API
        def get_info() -> int:
            if self.fails:
                raise RuntimeError("project not registered")
            return value

        return SimpleNamespace(getInfo=get_info)


def user_token(tmp_path: Path) -> Path:
    """The file ``earthengine authenticate`` writes (its content is not read)."""
    return write_key(tmp_path / "credentials", scopes=["earthengine"])


def write_key(path: Path, **content: Any) -> Path:
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def test_earth_engine_credentials_and_project(tmp_path: Path) -> None:
    nowhere = tmp_path / "no-credentials"
    none = check_earth_engine(settings_in(tmp_path), credentials=nowhere)
    assert (none.status, none.detail) == (Status.WARNING, "no credentials")
    token = user_token(tmp_path)
    no_project = check_earth_engine(settings_in(tmp_path), credentials=token)
    assert (no_project.status, no_project.detail) == (
        Status.WARNING,
        "user credentials, no project",
    )
    user = check_earth_engine(settings_in(tmp_path, ee_project="demo"), credentials=token)
    assert user.status is Status.OK
    assert user.detail.startswith("project demo, user credentials (not contacted")
    key = write_key(
        tmp_path / "key.json",
        type="service_account",
        client_email="ci@demo.iam.gserviceaccount.com",
        project_id="key-project",
    )
    service = check_earth_engine(settings_in(tmp_path, ee_service_account_key=key))
    assert service.detail.startswith("project key-project, service account ci@demo")
    bad = write_key(tmp_path / "bad.json", type="authorized_user")
    broken = check_earth_engine(settings_in(tmp_path, ee_service_account_key=bad))
    assert broken.status is Status.ERROR
    assert "is not a service account key" in broken.detail


def test_earth_engine_session_on_request(tmp_path: Path) -> None:
    token = user_token(tmp_path)
    settings = settings_in(tmp_path, ee_project="demo")
    fake = FakeEe()
    session = EarthEngineSession("demo", module=fake)
    started = check_earth_engine(settings, connect=True, session=session, credentials=token)
    assert (started.status, started.detail) == (
        Status.OK,
        "project demo, user credentials, session started",
    )
    assert fake.initialized == 1
    failing = EarthEngineSession("demo", module=FakeEe(fails=True))
    refused = check_earth_engine(settings, connect=True, session=failing, credentials=token)
    assert refused.status is Status.ERROR
    assert "RuntimeError: project not registered" in refused.detail


class FakeHttp:
    def __init__(self, down: frozenset[str] = frozenset()) -> None:
        self.down = down
        self.asked: list[tuple[str, Mapping[str, Any] | None]] = []

    def get_bytes(self, url: str, *, params: Mapping[str, Any] | None = None) -> bytes:
        self.asked.append((url, params))
        if url in self.down:
            raise DataSourceError(f"{url}: TLS handshake failed")
        return b"{}"


def test_every_service_gets_one_light_request() -> None:
    sicar = next(probe for probe in PROBES if probe.name == "sicar geoserver")
    http = FakeHttp(down=frozenset({sicar.url}))
    checks = check_services(http)
    assert len(checks) == len(PROBES) == 7
    assert [url for url, _ in http.asked] == [probe.url for probe in PROBES]
    failed = next(check for check in checks if check.status is Status.ERROR)
    assert failed.name == "sicar geoserver"
    assert failed.hint is not None
    assert failed.hint.startswith("CAR perimeters cannot be downloaded now")
    assert checks[0].detail == "answered (2 bytes)"
    assert sicar.params["typeNames"] == "sicar:sicar_imoveis_ac"
    assert isinstance(sicar, Probe)


def test_run_doctor_with_and_without_the_network(tmp_path: Path) -> None:
    settings = settings_in(tmp_path)
    offline = run_doctor(settings, environ={})
    names = [check.name for check in offline]
    assert names[:3] == ["python", "proj", "gdal"]
    assert "earth engine" in names
    assert "ibge malhas" not in names
    online = run_doctor(settings, http=FakeHttp(), environ={"GDAL_DATA": "/x"})
    assert [check.name for check in online][-7:] == [probe.name for probe in PROBES]
    assert "gdal_data" in [check.name for check in online]


def test_format_check() -> None:
    assert format_check(Check("python", Status.OK, "3.12.2")) == [
        "[OK]    python            3.12.2"
    ]
    assert format_check(Check("cache", Status.ERROR, "no room", "free space")) == [
        "[ERRO]  cache             no room",
        "        -> free space",
    ]
