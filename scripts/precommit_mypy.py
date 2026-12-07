"""Run mypy on exactly what is about to be committed: the files in the git index.

pre-commit stashes unstaged changes to tracked files, but untracked files stay
in the working tree. A whole-tree ``mypy`` then sees new files that import code
whose edits are not part of the commit, and fails a commit that is correct on
its own (or passes one that is not). This hook copies the staged version of the
files mypy reads into a fixed folder under ``.mypy_cache`` and checks that copy,
so every commit is type-checked as it will exist in history.

The folder is reused between runs, which lets mypy keep its incremental cache:
an unchanged snapshot is checked in well under a second.

Usage (as the ``mypy`` hook in ``.pre-commit-config.yaml``):
    python scripts/precommit_mypy.py [extra mypy arguments]

The exit code is mypy's (1 when it reports errors), or 2 when git fails.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

SNAPSHOT_PATHS: Final = ("pyproject.toml", "noxfile.py", "src", "tests", "scripts")
"""What mypy reads: its configuration and the ``files`` listed in it."""
SNAPSHOT_DIR: Final = Path(".mypy_cache") / "precommit" / "index"
CACHE_DIR: Final = Path(".mypy_cache") / "precommit" / "cache"


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    completed = subprocess.run(  # noqa: S603 - fixed git command, no shell
        ["git", *args],  # noqa: S607 - git is resolved from PATH like pre-commit does
        cwd=repo,
        input=stdin,
        capture_output=True,
        check=True,
    )
    return completed.stdout


def _prefix(repo: Path, target: Path) -> str:
    """``--prefix`` for git: relative to the repository when possible, always with ``/``."""
    try:
        location = target.resolve().relative_to(repo.resolve())
    except ValueError:
        location = target.resolve()
    return location.as_posix().rstrip("/") + "/"


def staged_files(repo: Path, paths: Sequence[str] = SNAPSHOT_PATHS) -> list[str]:
    """List the files of ``paths`` as they are in the index (staged), not on disk."""
    listing = _git(repo, "ls-files", "-z", "--cached", "--", *paths)
    return [name for name in listing.decode("utf-8").split("\0") if name]


def snapshot_index(repo: Path, target: Path, paths: Sequence[str] = SNAPSHOT_PATHS) -> int:
    """Write the staged version of ``paths`` under ``target``, replacing what was there.

    Args:
        repo: Root of the git working tree.
        target: Folder that receives the snapshot (emptied first).
        paths: Files and folders to copy, relative to ``repo``.

    Returns:
        The number of files written.
    """
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    names = staged_files(repo, paths)
    if names:
        prefix = _prefix(repo, target)
        _git(
            repo,
            "checkout-index",
            "-z",
            "--stdin",
            f"--prefix={prefix}",
            stdin="\0".join(names).encode("utf-8"),
        )
    return len(names)


def main(argv: Sequence[str] | None = None, *, repo: Path | None = None) -> int:
    """Snapshot the index and run mypy on it; return mypy's exit code."""
    extra = list(sys.argv[1:] if argv is None else argv)
    root = repo or Path.cwd()
    snapshot = root / SNAPSHOT_DIR
    try:
        count = snapshot_index(root, snapshot)
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", b"") or b""
        print(f"[ERRO]  could not snapshot the git index: {exc} {detail.decode(errors='replace')}")
        return 2
    print(f"[INFO]  mypy on the staged snapshot ({count} files)")
    command = [
        sys.executable,
        "-m",
        "mypy",
        "--cache-dir",
        str((root / CACHE_DIR).resolve()),
        *extra,
    ]
    return subprocess.run(command, cwd=snapshot, check=False).returncode  # noqa: S603


if __name__ == "__main__":
    sys.exit(main())
