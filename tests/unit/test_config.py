from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest

from geosuite import config
from geosuite.exceptions import ConfigurationError

_VARIABLES = (
    "GEOSUITE_EE_PROJECT",
    "GEOSUITE_EE_SERVICE_ACCOUNT_KEY",
    "GEOSUITE_CACHE_DIR",
    "GEOSUITE_CACHE_TTL_DAYS",
    "GEOSUITE_HTTP_TIMEOUT",
    "GEOSUITE_HTTP_RETRIES",
    "GEOSUITE_LOG_LEVEL",
    "GEOSUITE_AUTHOR",
    "GEOSUITE_ORGANIZATION",
)


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    for name in _VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)  # no stray .env from the repository
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_defaults() -> None:
    settings = config.load_settings()
    assert settings.ee_project is None
    assert settings.log_level == "INFO"
    assert settings.cache_dir == config.default_cache_dir()
    assert settings.cache_dir.name in {"geosuite", "Cache"}
    assert settings.cache_ttl == timedelta(days=30)
    assert (settings.http_timeout, settings.http_retries) == (30.0, 3)
    assert (settings.author, settings.organization) == (None, None)
    assert settings.ee_service_account_key is None


def test_environment_variables_override_defaults(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "  my-gcp-project  ")
    monkeypatch.setenv("GEOSUITE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("GEOSUITE_LOG_LEVEL", "debug")
    settings = config.load_settings()
    assert settings.ee_project == "my-gcp-project"
    assert settings.cache_dir == tmp_path / "cache"
    assert settings.log_level == "DEBUG"


def test_dotenv_file_is_read_and_blank_values_fall_back(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "GEOSUITE_EE_PROJECT=\nGEOSUITE_CACHE_DIR=\nGEOSUITE_LOG_LEVEL=warning\n", encoding="utf-8"
    )
    settings = config.load_settings()
    assert settings.ee_project is None
    assert settings.cache_dir == config.default_cache_dir()
    assert settings.log_level == "WARNING"


def test_environment_wins_over_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GEOSUITE_EE_PROJECT=from-file\n", encoding="utf-8")
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "from-env")
    assert config.load_settings().ee_project == "from-env"


def test_explicit_overrides_win_and_expand_home() -> None:
    settings = config.load_settings(ee_project="explicit", cache_dir=Path("~") / "geo-cache")
    assert settings.ee_project == "explicit"
    assert settings.cache_dir == Path.home() / "geo-cache"
    assert config.load_settings(cache_dir="~/other").cache_dir == Path.home() / "other"


def test_invalid_value_raises_configuration_error_naming_the_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_LOG_LEVEL", "verbose")
    with pytest.raises(ConfigurationError, match="GEOSUITE_LOG_LEVEL") as excinfo:
        config.load_settings()
    assert excinfo.value.exit_code == 78


def test_network_and_cache_settings_come_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_CACHE_TTL_DAYS", "0.5")
    monkeypatch.setenv("GEOSUITE_HTTP_TIMEOUT", "12.5")
    monkeypatch.setenv("GEOSUITE_HTTP_RETRIES", "0")
    settings = config.load_settings()
    assert settings.cache_ttl == timedelta(hours=12)
    assert (settings.http_timeout, settings.http_retries) == (12.5, 0)


def test_zero_ttl_means_entries_never_expire() -> None:
    assert config.load_settings(cache_ttl_days=0).cache_ttl is None


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("GEOSUITE_CACHE_TTL_DAYS", "-1"),
        ("GEOSUITE_HTTP_TIMEOUT", "0"),
        ("GEOSUITE_HTTP_TIMEOUT", "601"),
        ("GEOSUITE_HTTP_RETRIES", "11"),
        ("GEOSUITE_HTTP_RETRIES", "three"),
    ],
)
def test_out_of_range_network_settings_are_rejected(
    monkeypatch: pytest.MonkeyPatch, variable: str, value: str
) -> None:
    monkeypatch.setenv(variable, value)
    with pytest.raises(ConfigurationError, match=variable):
        config.load_settings()


def test_cache_dir_of_the_wrong_type_is_a_configuration_error() -> None:
    with pytest.raises(ConfigurationError, match="GEOSUITE_CACHE_DIR"):
        config.load_settings(cache_dir=None)


def test_settings_are_frozen() -> None:
    settings = config.load_settings()
    with pytest.raises(ValueError, match="frozen"):
        settings.log_level = "DEBUG"  # type: ignore[misc]


def test_get_settings_is_cached_until_cleared(monkeypatch: pytest.MonkeyPatch) -> None:
    first = config.get_settings()
    monkeypatch.setenv("GEOSUITE_EE_PROJECT", "changed")
    assert config.get_settings() is first
    config.get_settings.cache_clear()
    assert config.get_settings().ee_project == "changed"


def test_stamp_fields_come_from_the_environment_and_blank_means_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEOSUITE_AUTHOR", "  Pedro Luiz  ")
    monkeypatch.setenv("GEOSUITE_ORGANIZATION", "   ")
    settings = config.load_settings()
    assert settings.author == "Pedro Luiz"
    assert settings.organization is None


def test_service_account_key_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEOSUITE_EE_SERVICE_ACCOUNT_KEY", " ~/keys/ee.json ")
    assert config.load_settings().ee_service_account_key == Path("~/keys/ee.json").expanduser()
    monkeypatch.setenv("GEOSUITE_EE_SERVICE_ACCOUNT_KEY", "   ")
    assert config.load_settings().ee_service_account_key is None
    key = Path("~/k.json")
    assert (
        config.load_settings(ee_service_account_key=key).ee_service_account_key == key.expanduser()
    )
