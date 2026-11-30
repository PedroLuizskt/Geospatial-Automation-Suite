"""Shared pytest configuration.

Tests that reach the network or Google Earth Engine are opt-in, so the default
suite stays fast, deterministic and runnable offline and in CI:

* ``@pytest.mark.integration`` runs only with ``--run-integration``.
* ``@pytest.mark.ee`` runs only with ``--run-ee``.
"""

from __future__ import annotations

import pytest

_OPT_IN_MARKERS: dict[str, str] = {
    "integration": "--run-integration",
    "ee": "--run-ee",
}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("geosuite")
    group.addoption(
        "--run-integration",
        action="store_true",
        default=False,
        help="run tests that call external HTTP services",
    )
    group.addoption(
        "--run-ee",
        action="store_true",
        default=False,
        help="run tests that call Google Earth Engine (needs credentials)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for marker, option in _OPT_IN_MARKERS.items():
        if config.getoption(option):
            continue
        skip = pytest.mark.skip(reason=f"opt-in test: pass {option} to run it")
        for item in items:
            if marker in item.keywords:
                item.add_marker(skip)
