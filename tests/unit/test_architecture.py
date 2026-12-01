"""Dependency rules between layers, checked statically on the source tree.

core    -> may import nothing else from geosuite except exceptions
domain  -> may import core and exceptions, never adapters, rendering or the CLI
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "geosuite"

ALLOWED: dict[str, set[str]] = {
    "core": {"geosuite.core", "geosuite.exceptions"},
    "domain": {"geosuite.core", "geosuite.domain", "geosuite.exceptions"},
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


def _allowed(module: str, prefixes: set[str]) -> bool:
    return any(module == prefix or module.startswith(f"{prefix}.") for prefix in prefixes)


@pytest.mark.parametrize("layer", sorted(ALLOWED))
def test_layer_imports_only_allowed_modules(layer: str) -> None:
    files = sorted((PACKAGE / layer).rglob("*.py"))
    assert files, f"layer {layer} has no modules"
    violations = {
        f"{path.relative_to(PACKAGE)} imports {module}"
        for path in files
        for module in _geosuite_imports(path)
        if not _allowed(module, ALLOWED[layer])
    }
    assert not violations, sorted(violations)


def test_rule_detects_a_forbidden_import(tmp_path: Path) -> None:
    sample = tmp_path / "bad.py"
    sample.write_text("from geosuite.cli import app\nimport geosuite.core.text\n", encoding="utf-8")
    imports = _geosuite_imports(sample)
    assert imports == {"geosuite.cli", "geosuite.core.text"}
    assert not _allowed("geosuite.cli", ALLOWED["core"])
    assert _allowed("geosuite.core.text", ALLOWED["core"])
