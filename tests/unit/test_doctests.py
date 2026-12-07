"""Every example in the docstrings runs and prints what it shows.

Doctests are documentation first: they are short and readable, and this test
keeps them true. Examples that need the network or credentials are marked
``# doctest: +SKIP`` where they are written.
"""

from __future__ import annotations

import doctest
import importlib
import logging
import pkgutil
from collections.abc import Iterator

import pytest

import geosuite

MODULES = sorted(
    info.name
    for info in pkgutil.walk_packages(geosuite.__path__, f"{geosuite.__name__}.")
    if not info.name.endswith("__main__")
)


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    """Examples may configure the ``geosuite`` logger; put it back afterwards."""
    logger = logging.getLogger("geosuite")
    saved = (list(logger.handlers), logger.level, logger.propagate)
    yield
    logger.handlers[:] = saved[0]
    logger.setLevel(saved[1])
    logger.propagate = saved[2]


def test_every_module_is_listed() -> None:
    assert "geosuite.analyses.land_cover" in MODULES
    assert "geosuite.testing" in MODULES
    assert len(MODULES) > 40


@pytest.mark.parametrize("name", MODULES)
def test_docstring_examples(name: str) -> None:
    module = importlib.import_module(name)
    results = doctest.testmod(module, optionflags=doctest.ELLIPSIS, report=False)
    assert results.failed == 0, f"{results.failed} example(s) failed in {name}"
