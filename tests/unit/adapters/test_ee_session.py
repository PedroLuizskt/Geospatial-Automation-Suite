from __future__ import annotations

import json
import logging
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from geosuite.adapters.earthengine import session as session_module
from geosuite.adapters.earthengine.session import (
    INSTALL_HINT,
    EarthEngineSession,
    import_earthengine,
    read_service_account,
)
from geosuite.exceptions import ConfigurationError, EarthEngineError

EMAIL = "geosuite@demo-project.iam.gserviceaccount.com"


class FakeEe:
    """Records ``Initialize`` calls like the ``ee`` module would receive them."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.initialized: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.credentials: list[tuple[str, str]] = []

    def ServiceAccountCredentials(self, email: str, key_file: str) -> str:  # noqa: N802 - ee API
        self.credentials.append((email, key_file))
        return f"credentials:{email}"

    def Initialize(self, *args: Any, **kwargs: Any) -> None:  # noqa: N802 - ee API
        self.initialized.append((args, kwargs))
        if self.error is not None:
            raise self.error


def write_key(path: Path, **content: Any) -> Path:
    path.write_text(json.dumps(content), encoding="utf-8")
    return path


def service_key(tmp_path: Path, project: str | None = "key-project") -> Path:
    fields: dict[str, Any] = {"type": "service_account", "client_email": EMAIL}
    if project is not None:
        fields["project_id"] = project
    return write_key(tmp_path / "key.json", **fields)


def test_user_credentials_initialize_once_with_the_project(
    caplog: pytest.LogCaptureFixture,
) -> None:
    ee = FakeEe()
    session = EarthEngineSession("demo-project", module=ee)
    assert session.project == "demo-project"
    assert session.credentials_kind == "user"
    with caplog.at_level(logging.INFO, logger="geosuite"):
        assert session.module() is ee
        assert session.module() is ee
    assert ee.initialized == [((), {"project": "demo-project"})]
    assert "Earth Engine session started (project demo-project, user credentials)" in caplog.text


def test_service_account_takes_the_project_of_the_key(tmp_path: Path) -> None:
    ee = FakeEe()
    key = service_key(tmp_path)
    session = EarthEngineSession(None, service_account_key=key, module=ee)
    assert session.credentials_kind == "service account"
    session.initialize()
    assert session.project == "key-project"
    assert ee.credentials == [(EMAIL, str(key))]
    assert ee.initialized == [((f"credentials:{EMAIL}",), {"project": "key-project"})]


def test_an_explicit_project_wins_over_the_key(tmp_path: Path) -> None:
    ee = FakeEe()
    EarthEngineSession("billing", service_account_key=service_key(tmp_path), module=ee).initialize()
    assert ee.initialized[0][1] == {"project": "billing"}


@pytest.mark.parametrize("key_project", [None, ""])
def test_a_project_is_required(tmp_path: Path, key_project: str | None) -> None:
    key = service_key(tmp_path, project=key_project)
    session = EarthEngineSession(None, service_account_key=key, module=FakeEe())
    with pytest.raises(ConfigurationError, match="GEOSUITE_EE_PROJECT"):
        session.initialize()
    with pytest.raises(ConfigurationError, match="GEOSUITE_EE_PROJECT"):
        EarthEngineSession("", module=FakeEe()).initialize()


def test_authentication_failures_explain_the_fix() -> None:
    ee = FakeEe(RuntimeError("Please run earthengine authenticate first."))
    session = EarthEngineSession("demo-project", module=ee)
    with pytest.raises(ConfigurationError, match="earthengine authenticate") as excinfo:
        session.initialize()
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    with pytest.raises(ConfigurationError):  # not marked ready: the next call tries again
        session.module()
    assert len(ee.initialized) == 2


def test_other_start_failures_are_earth_engine_errors() -> None:
    session = EarthEngineSession("demo-project", module=FakeEe(RuntimeError("Backend error")))
    with pytest.raises(EarthEngineError, match="Earth Engine failed on the session start"):
        session.initialize()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("not json", "is not readable JSON"),
        ('["a list"]', "is not a service account key"),
        ('{"type": "authorized_user"}', "is not a service account key"),
        ('{"type": "service_account"}', "has no client_email"),
        ('{"type": "service_account", "client_email": ""}', "has no client_email"),
    ],
)
def test_invalid_keys_are_rejected(tmp_path: Path, content: str, message: str) -> None:
    key = tmp_path / "key.json"
    key.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=message):
        read_service_account(key)


def test_missing_and_unreadable_keys_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Service account key not found"):
        read_service_account(tmp_path / "missing.json")
    with pytest.raises(ConfigurationError, match="is not readable JSON"):
        read_service_account(tmp_path)  # a folder: OSError on read


def test_read_service_account_returns_email_and_project(tmp_path: Path) -> None:
    assert read_service_account(service_key(tmp_path)) == (EMAIL, "key-project")
    assert read_service_account(service_key(tmp_path, project=None)) == (EMAIL, None)


def test_import_earthengine_explains_how_to_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "ee", None)  # makes ``import ee`` raise ImportError
    with pytest.raises(ConfigurationError, match=INSTALL_HINT.replace("[", r"\[")):
        import_earthengine()


def test_import_earthengine_returns_the_module(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = types.ModuleType("ee")
    monkeypatch.setitem(sys.modules, "ee", fake)
    assert import_earthengine() is fake


def test_the_module_is_imported_when_not_given(monkeypatch: pytest.MonkeyPatch) -> None:
    ee = FakeEe()
    monkeypatch.setattr(session_module, "import_earthengine", lambda: ee)
    assert EarthEngineSession("demo-project").module() is ee


def test_threads_share_one_start(monkeypatch: pytest.MonkeyPatch) -> None:
    ee = FakeEe()
    started = threading.Barrier(4)
    original = ee.Initialize

    def slow(*args: Any, **kwargs: Any) -> None:
        time.sleep(0.05)
        original(*args, **kwargs)

    monkeypatch.setattr(ee, "Initialize", slow)
    session = EarthEngineSession("demo-project", module=ee)

    def start() -> Any:
        started.wait()
        return session.module()

    with ThreadPoolExecutor(max_workers=4) as pool:
        modules = list(pool.map(lambda _: start(), range(4)))
    assert modules == [ee] * 4
    assert len(ee.initialized) == 1
