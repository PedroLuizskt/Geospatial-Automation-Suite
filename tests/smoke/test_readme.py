"""The Python examples in the READMEs must keep running as the API evolves."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
READMES = ("README.md", "README.pt-BR.md")
PYTHON_BLOCK = re.compile(r"^```python\n(.*?)^```", re.DOTALL | re.MULTILINE)


def _python_blocks(name: str) -> list[str]:
    return PYTHON_BLOCK.findall((ROOT / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", READMES)
def test_readme_has_python_examples(name: str) -> None:
    assert _python_blocks(name), f"{name} has no ```python example"


@pytest.mark.parametrize("name", READMES)
def test_readme_python_examples_run(name: str) -> None:
    for index, block in enumerate(_python_blocks(name)):
        namespace: dict[str, object] = {"__name__": f"readme_example_{index}"}
        exec(compile(block, f"{name}[python block {index}]", "exec"), namespace)  # noqa: S102
