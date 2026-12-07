"""Runtime settings, read from ``GEOSUITE_*`` environment variables and ``.env``.

Precedence, highest first: arguments passed to :class:`Settings`, environment
variables, the ``.env`` file in the working directory, then the defaults below.

Example:
    >>> from geosuite.config import load_settings
    >>> settings = load_settings()
    >>> settings.cache_dir  # doctest: +SKIP
    PosixPath('/home/user/.cache/geosuite')
"""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from platformdirs import user_cache_path
from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from geosuite.exceptions import ConfigurationError
from geosuite.log import LogLevel

APP_NAME = "geosuite"
MAX_HTTP_TIMEOUT_S = 600.0
MAX_HTTP_RETRIES = 10


def default_cache_dir() -> Path:
    r"""Return the per-user cache directory of the operating system for ``geosuite``.

    Windows: ``%LOCALAPPDATA%\\geosuite\\Cache``; Linux: ``~/.cache/geosuite``;
    macOS: ``~/Library/Caches/geosuite``.
    """
    return user_cache_path(APP_NAME, appauthor=False)


class Settings(BaseSettings):
    """Validated configuration for one ``geosuite`` run.

    Attributes:
        ee_project: Google Cloud project registered for Earth Engine. ``None`` until
            an Earth Engine analysis needs it.
        ee_service_account_key: JSON key of a service account for Earth Engine
            (CI, servers); ``None`` uses the credentials saved by
            ``earthengine authenticate``.
        cache_dir: Directory for cached downloads and Earth Engine results.
        cache_ttl_days: Age after which a cached download is fetched again;
            ``0`` keeps entries until the cache is cleared.
        http_timeout: Seconds to wait for an HTTP response before retrying.
        http_retries: Extra attempts after a failed HTTP request (0 disables retries).
        log_level: Minimum level written to the console.
        author: Name printed in the stamp of maps and reports; ``None`` leaves it out.
        organization: Organization printed in the stamp; ``None`` leaves it out.
    """

    model_config = SettingsConfigDict(
        env_prefix="GEOSUITE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    ee_project: str | None = Field(default=None, description="Earth Engine Cloud project ID")
    ee_service_account_key: Path | None = Field(
        default=None, description="Service account JSON key for Earth Engine"
    )
    cache_dir: Path = Field(default_factory=default_cache_dir, description="Local cache directory")
    cache_ttl_days: float = Field(default=30.0, ge=0, description="Cache lifetime in days")
    http_timeout: float = Field(
        default=30.0, gt=0, le=MAX_HTTP_TIMEOUT_S, description="HTTP read timeout in seconds"
    )
    http_retries: int = Field(
        default=3, ge=0, le=MAX_HTTP_RETRIES, description="Retries after a failed HTTP request"
    )
    log_level: LogLevel = Field(default="INFO", description="Console log level")
    author: str | None = Field(default=None, description="Author printed in map stamps")
    organization: str | None = Field(default=None, description="Organization printed in map stamps")

    @property
    def cache_ttl(self) -> timedelta | None:
        """Cache lifetime as a ``timedelta``, or ``None`` when entries never expire."""
        return timedelta(days=self.cache_ttl_days) if self.cache_ttl_days > 0 else None

    @field_validator("ee_project", "author", "organization", mode="before")
    @classmethod
    def _blank_is_none(cls, value: Any) -> Any:
        """Treat an empty or whitespace-only value (as in ``.env.example``) as unset."""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @field_validator("ee_service_account_key", mode="before")
    @classmethod
    def _expand_key_path(cls, value: Any) -> Any:
        """Expand ``~``; an empty value means no service account."""
        if isinstance(value, str):
            value = value.strip()
            return Path(value).expanduser() if value else None
        if isinstance(value, Path):
            return value.expanduser()
        return value

    @field_validator("cache_dir", mode="before")
    @classmethod
    def _expand_cache_dir(cls, value: Any) -> Any:
        """Expand ``~``; an empty value falls back to the OS default."""
        if isinstance(value, str):
            if not value.strip():
                return default_cache_dir()
            return Path(value.strip()).expanduser()
        if isinstance(value, Path):
            return value.expanduser()
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: Any) -> Any:
        """Accept the level in any letter case (``info``, ``Info``, ``INFO``)."""
        return value.strip().upper() if isinstance(value, str) else value


def load_settings(**overrides: Any) -> Settings:
    """Build :class:`Settings`, turning validation errors into :class:`ConfigurationError`.

    Args:
        **overrides: Explicit values that take precedence over the environment.

    Returns:
        The validated settings.

    Raises:
        ConfigurationError: If any value is invalid; the message names each field.
    """
    try:
        return Settings(**overrides)
    except ValidationError as exc:
        problems = "; ".join(
            f"GEOSUITE_{'_'.join(str(part) for part in error['loc']).upper()}: {error['msg']}"
            for error in exc.errors()
        )
        raise ConfigurationError(f"Invalid configuration: {problems}") from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings, loaded once.

    Call ``get_settings.cache_clear()`` to reload after changing the environment.
    """
    return load_settings()
