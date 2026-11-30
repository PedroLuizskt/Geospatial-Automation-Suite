"""Developer tasks, runnable the same way on Windows (PowerShell), Linux and CI.

Usage:
    nox                      # lint, typecheck and tests (the CI gate)
    nox -s tests -- -k cli   # extra arguments after ``--`` go to pytest
    nox -s endpoints         # smoke-check the external services
"""

from __future__ import annotations

import nox

nox.options.default_venv_backend = "uv|virtualenv"
nox.options.reuse_venv = "yes"
nox.options.sessions = ["lint", "typecheck", "tests"]

DEV_INSTALL = ("-e", ".[dev]")


@nox.session
def lint(session: nox.Session) -> None:
    """Run the ruff linter and check formatting."""
    session.install(*DEV_INSTALL)
    session.run("ruff", "check", ".")
    session.run("ruff", "format", "--check", ".")


@nox.session
def typecheck(session: nox.Session) -> None:
    """Run mypy in strict mode over src, tests, scripts and this file."""
    session.install(*DEV_INSTALL)
    session.run("mypy")


@nox.session
def tests(session: nox.Session) -> None:
    """Run the test suite with branch coverage (fails under the configured threshold)."""
    session.install(*DEV_INSTALL)
    session.run(
        "pytest",
        "--cov",
        "--cov-report=term-missing",
        "--cov-report=xml",
        *session.posargs,
    )


@nox.session
def endpoints(session: nox.Session) -> None:
    """Smoke-check the external endpoints planned for the data adapters."""
    session.install(*DEV_INSTALL)
    session.run("python", "scripts/check_endpoints.py", *session.posargs)
