"""Keep an agent's edits inside the allowed paths and snapshot them before each run."""

from __future__ import annotations

import subprocess
from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def allowed_paths(strategy: str) -> tuple[str, ...]:
    return ("policy/", "tests/policy/", f"strategies/{strategy}/")


def changed_paths(repo: Path) -> list[str]:
    """Tracked changes and untracked files (gitignored ones excluded), relative to the repo."""
    out = _git(repo, "status", "--porcelain", "--untracked-files=all", "-z")
    paths = []
    for entry in filter(None, out.split("\0")):
        paths.append(entry[3:])
    return paths


HARNESS_OWNED = ("results/",)
"""Written by the harness itself; protected by :func:`restore_ledgers` instead of being reverted."""


def revert_outside(repo: Path, allowed: tuple[str, ...]) -> list[str]:
    """Undo every change outside ``allowed`` (and outside :data:`HARNESS_OWNED`): restore tracked files, delete
    untracked ones. Returns what it undid."""
    undone = restore_ledgers(repo)
    tracked = set(filter(None, _git(repo, "ls-files", "-z").split("\0")))
    for path in changed_paths(repo):
        if path.startswith(allowed) or path.startswith(HARNESS_OWNED):
            continue
        if path in tracked:
            _git(repo, "checkout", "HEAD", "--", path)
        else:
            (repo / path).unlink(missing_ok=True)
        undone.append(path)
    if undone:
        log = repo / "runs" / "guard.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as f:
            f.write("reverted: " + " ".join(undone) + "\n")
    return undone


def snapshot(repo: Path, allowed: tuple[str, ...], message: str) -> str:
    """Commit what changed inside ``allowed`` (nothing else) and return HEAD."""
    if changed_paths(repo):
        _git(repo, "add", "-A", "--", *allowed_existing(repo, allowed))
        if _git(repo, "diff", "--cached", "--name-only").strip():
            _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def allowed_existing(repo: Path, allowed: tuple[str, ...]) -> list[str]:
    return [p for p in allowed if (repo / p).exists()]


def _shadow(repo: Path, ledger: Path) -> Path:
    return repo / "runs" / "ledger_shadow" / ledger.name


def append_ledger(repo: Path, ledger: Path, line: str) -> None:
    """Append to a ledger and to its shadow copy under ``runs/`` (outside git, outside the agent's allowed paths)."""
    for path in (ledger, _shadow(repo, ledger)):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as f:
            f.write(line + "\n")


def restore_ledgers(repo: Path) -> list[str]:
    """Put back any ledger whose content differs from its shadow (an agent edited the results)."""
    restored = []
    shadow_dir = repo / "runs" / "ledger_shadow"
    for shadow in sorted(shadow_dir.glob("*.jsonl")) if shadow_dir.is_dir() else []:
        ledger = repo / "results" / shadow.name
        if not ledger.is_file() or ledger.read_bytes() != shadow.read_bytes():
            ledger.parent.mkdir(parents=True, exist_ok=True)
            ledger.write_bytes(shadow.read_bytes())
            restored.append(f"results/{shadow.name}")
    return restored
