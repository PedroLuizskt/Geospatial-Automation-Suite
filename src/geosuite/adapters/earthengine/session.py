"""Earth Engine session: one explicit Google Cloud project, user or service-account credentials.

Earth Engine requires every request to be billed to a Cloud project. v1 relied
on ``ee.Initialize()`` guessing it, which fails or picks the wrong project
depending on how the machine was authenticated. Here the project always comes
from the caller (``GEOSUITE_EE_PROJECT``), or from the service-account key when
one is used, and is never written in the code.

Two kinds of credentials:

* **user** (laptops): the token saved by ``earthengine authenticate``;
* **service account** (CI, servers): a JSON key passed as
  ``GEOSUITE_EE_SERVICE_ACCOUNT_KEY``. Its ``project_id`` is the default project.

``ee`` is imported only when the session starts, so ``geosuite`` installs and
runs without the optional dependency until an Earth Engine analysis is asked for.
The start is guarded by a lock: themes measured at the same time
(:mod:`geosuite.workflows.concurrency`) share one session and initialize it once.
"""

from __future__ import annotations

import importlib
import json
import threading
from pathlib import Path
from typing import Any, Final

from geosuite.adapters.earthengine.errors import translate_initialization
from geosuite.exceptions import ConfigurationError
from geosuite.log import get_logger

log = get_logger(__name__)

INSTALL_HINT: Final = 'pip install "geosuite[ee]"'


def import_earthengine() -> Any:
    """Import and return the ``ee`` module, or explain how to install it.

    Raises:
        ConfigurationError: If ``earthengine-api`` is not installed.
    """
    try:
        return importlib.import_module("ee")
    except ImportError as exc:
        raise ConfigurationError(
            f"Earth Engine analyses need the optional package earthengine-api: {INSTALL_HINT}"
        ) from exc


def read_service_account(key: Path) -> tuple[str, str | None]:
    """Return the ``client_email`` and ``project_id`` of a service-account JSON key.

    Raises:
        ConfigurationError: If the file is missing, is not JSON or is not a service-account key.
    """
    try:
        content = json.loads(key.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigurationError(f"Service account key not found: {key}") from exc
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"Service account key {key} is not readable JSON: {exc}") from exc
    if not isinstance(content, dict) or content.get("type") != "service_account":
        raise ConfigurationError(
            f"{key} is not a service account key (expected type 'service_account')"
        )
    email = content.get("client_email")
    if not isinstance(email, str) or not email:
        raise ConfigurationError(f"Service account key {key} has no client_email")
    project = content.get("project_id")
    return email, project if isinstance(project, str) and project else None


class EarthEngineSession:
    """Initialize Earth Engine once, with an explicit project, and hand out the ``ee`` module."""

    def __init__(
        self,
        project: str | None,
        *,
        service_account_key: Path | None = None,
        module: Any | None = None,
    ) -> None:
        """Prepare a session; nothing is contacted until :meth:`module` is first called.

        Args:
            project: Google Cloud project registered for Earth Engine.
            service_account_key: JSON key of a service account; ``None`` uses the
                credentials saved by ``earthengine authenticate``.
            module: The ``ee`` module to use (tests pass a stand-in); imported when ``None``.
        """
        self._project = project
        self._key = service_account_key
        self._module = module
        self._ready = False
        self._lock = threading.Lock()

    @property
    def project(self) -> str | None:
        """The project requests are billed to (known after :meth:`initialize` for keys)."""
        return self._project

    @property
    def credentials_kind(self) -> str:
        """``"service account"`` or ``"user"``."""
        return "service account" if self._key is not None else "user"

    def initialize(self) -> None:
        """Start the session if needed.

        Raises:
            ConfigurationError: Missing package, project or credentials, or a key
                that is not a service-account key.
            EarthEngineError: Earth Engine failed for another reason.
        """
        if self._ready:
            return
        with self._lock:
            if not self._ready:  # another thread may have started it while this one waited
                self._start()

    def _start(self) -> None:
        ee = self._module if self._module is not None else import_earthengine()
        credentials: Any = None
        if self._key is not None:
            email, key_project = read_service_account(self._key)
            self._project = self._project or key_project
            credentials = ee.ServiceAccountCredentials(email, key_file=str(self._key))
        if not self._project:
            raise ConfigurationError(
                "Earth Engine needs a Google Cloud project: set GEOSUITE_EE_PROJECT "
                "(environment or .env) to a project registered for Earth Engine"
            )
        try:
            if credentials is None:
                ee.Initialize(project=self._project)
            else:
                ee.Initialize(credentials, project=self._project)
        except Exception as exc:  # ee.EEException, google.auth and HTTP errors
            raise translate_initialization(exc, self._project) from exc
        self._module = ee
        self._ready = True
        log.info(
            "Earth Engine session started (project %s, %s credentials)",
            self._project,
            self.credentials_kind,
        )

    def module(self) -> Any:
        """Return the initialized ``ee`` module, starting the session on first use."""
        self.initialize()
        return self._module
