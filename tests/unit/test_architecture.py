"""Dependency rules between layers, checked statically on the source tree.

Dependencies point inwards (hexagonal architecture)::

    cli -> workflows -> adapters -> ports -> domain -> core
                     -> analyses --> ports
                     -> reporting ----------> domain
                     -> rendering ----------> domain
    testing (fakes) --------------> ports

core       pure functions; imports only exceptions
domain     immutable models, catalogs and pure services (gazetteer); never I/O
ports      protocols the application depends on; no implementation
adapters   HTTP, cache, IBGE, Earth Engine; never workflows, reporting or the CLI
analyses   computations on ports (land cover); never a concrete adapter
reporting  writes files from domain objects and figures; never fetches data
rendering  draws maps (matplotlib) from geometries; never fetches data or writes files
workflows  use cases and the composition root; never the CLI
testing    in-memory implementations of the ports, for tests and examples

The CLI may import anything, so it has no rule.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "geosuite"

_BASE = {"geosuite.core", "geosuite.domain", "geosuite.exceptions"}

ALLOWED: dict[str, set[str]] = {
    "core": {"geosuite.core", "geosuite.exceptions"},
    "domain": _BASE,
    "ports": {*_BASE, "geosuite.ports"},
    "adapters": {*_BASE, "geosuite", "geosuite.ports", "geosuite.adapters", "geosuite.log"},
    "analyses": {*_BASE, "geosuite.ports", "geosuite.analyses", "geosuite.log"},
    "reporting": {*_BASE, "geosuite.reporting", "geosuite.log"},
    "rendering": {*_BASE, "geosuite.rendering", "geosuite.log"},
    "workflows": {
        *_BASE,
        "geosuite",
        "geosuite.ports",
        "geosuite.adapters",
        "geosuite.analyses",
        "geosuite.config",
        "geosuite.log",
        "geosuite.reporting",
        "geosuite.rendering",
        "geosuite.workflows",
    },
    "testing": {*_BASE, "geosuite.ports", "geosuite.testing"},
}


def _geosuite_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return {name for name in found if name == "geosuite" or name.startswith("geosuite.")}


ROOT = "geosuite"


def _allowed(module: str, prefixes: set[str]) -> bool:
    """``"geosuite"`` in a rule allows the root module only (``__version__``), not every child."""
    if module == ROOT:
        return ROOT in prefixes
    return any(
        module == prefix or module.startswith(f"{prefix}.") for prefix in prefixes if prefix != ROOT
    )


def _layer_files(layer: str) -> list[Path]:
    """A layer is a sub-package (``core/``) or a single module (``ports.py``)."""
    package = PACKAGE / layer
    if package.is_dir():
        return sorted(package.rglob("*.py"))
    module = PACKAGE / f"{layer}.py"
    return [module] if module.is_file() else []


@pytest.mark.parametrize("layer", sorted(ALLOWED))
def test_layer_imports_only_allowed_modules(layer: str) -> None:
    files = _layer_files(layer)
    assert files, f"layer {layer} has no modules"
    violations = {
        f"{path.relative_to(PACKAGE)} imports {module}"
        for path in files
        for module in _geosuite_imports(path)
        if not _allowed(module, ALLOWED[layer])
    }
    assert not violations, sorted(violations)


def test_inner_layers_never_reach_the_cli_or_adapters() -> None:
    for layer in ("core", "domain", "ports"):
        assert not _allowed("geosuite.adapters.http", ALLOWED[layer])
        assert not _allowed("geosuite.cli", ALLOWED[layer])
    assert not _allowed("geosuite.workflows.aoi", ALLOWED["adapters"])
    assert not _allowed("geosuite.adapters.cache", ALLOWED["reporting"])
    assert not _allowed("geosuite.adapters.http", ALLOWED["rendering"])
    assert not _allowed("geosuite.reporting.documents", ALLOWED["rendering"])
    assert not _allowed("geosuite.adapters.earthengine.client", ALLOWED["analyses"])
    assert not _allowed("geosuite.adapters.earthengine.client", ALLOWED["testing"])
    assert not _allowed("geosuite.workflows.land_cover", ALLOWED["analyses"])


def test_rule_detects_a_forbidden_import(tmp_path: Path) -> None:
    sample = tmp_path / "bad.py"
    sample.write_text("from geosuite.cli import app\nimport geosuite.core.text\n", encoding="utf-8")
    imports = _geosuite_imports(sample)
    assert imports == {"geosuite.cli", "geosuite.core.text"}
    assert not _allowed("geosuite.cli", ALLOWED["core"])
    assert _allowed("geosuite.core.text", ALLOWED["core"])
