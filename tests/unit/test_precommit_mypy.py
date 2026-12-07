"""Unit tests for ``scripts/precommit_mypy.py`` against a throwaway git repository."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "precommit_mypy.py"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture(scope="module")
def hook() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("precommit_mypy", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed git command in a temporary folder
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[tool.mypy]\nfiles = ['src']\n", encoding="utf-8")
    (root / "src" / "pkg" / "__init__.py").write_text("VALUE: int = 1\n", encoding="utf-8")
    (root / "README.md").write_text("not checked\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root


def test_snapshot_holds_the_staged_version_only(hook: ModuleType, repo: Path) -> None:
    module = repo / "src" / "pkg" / "__init__.py"
    module.write_text("VALUE: int = 2\n", encoding="utf-8")
    git(repo, "add", "src/pkg/__init__.py")
    module.write_text("VALUE: int = 'unstaged'\n", encoding="utf-8")  # not part of the commit
    (repo / "src" / "pkg" / "new.py").write_text("BROKEN: int = 'x'\n", encoding="utf-8")

    target = repo / ".mypy_cache" / "snapshot"
    count = hook.snapshot_index(repo, target)

    assert count == 2  # pyproject.toml and the staged module
    assert (target / "src" / "pkg" / "__init__.py").read_text(
        encoding="utf-8"
    ) == "VALUE: int = 2\n"
    assert not (target / "src" / "pkg" / "new.py").exists()  # untracked
    assert not (target / "README.md").exists()  # outside the checked paths


def test_snapshot_replaces_the_previous_one(hook: ModuleType, repo: Path) -> None:
    target = repo / "snapshot"
    (target / "stale").mkdir(parents=True)
    (target / "stale" / "old.py").write_text("x = 1\n", encoding="utf-8")
    hook.snapshot_index(repo, target)
    assert not (target / "stale").exists()


def test_snapshot_outside_the_repository(hook: ModuleType, repo: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    assert hook.snapshot_index(repo, target) == 2
    assert (target / "pyproject.toml").is_file()


def test_empty_selection(hook: ModuleType, repo: Path) -> None:
    assert hook.snapshot_index(repo, repo / "snapshot", ("nothing-here",)) == 0


def test_main_runs_mypy_in_the_snapshot(
    hook: ModuleType, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[list[str], Path]] = []

    class Completed:
        returncode = 1

    def fake_run(command: list[str], *, cwd: Path, check: bool) -> Completed:
        assert check is False
        calls.append((command, cwd))
        return Completed()

    monkeypatch.setattr(hook.subprocess, "run", fake_run)
    monkeypatch.setattr(hook, "snapshot_index", lambda *_args: 3)
    assert hook.main(["--no-color-output"], repo=repo) == 1
    command, cwd = calls[0]
    assert command[1:3] == ["-m", "mypy"]
    assert command[-1] == "--no-color-output"
    assert cwd == repo / hook.SNAPSHOT_DIR


def test_main_reports_git_failures(
    hook: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert hook.main([], repo=tmp_path) == 2  # not a git repository
    assert "[ERRO]  could not snapshot the git index" in capsys.readouterr().out
