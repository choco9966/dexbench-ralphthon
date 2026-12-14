"""Keep an agent's edits inside the allowed paths, snapshot them before each run, and protect the ledgers.

Everything is decided against ``HEAD`` (not the index the agent can stage into): the index is reset, paths outside
the allowed ones are restored from ``HEAD`` or removed, symlinks are refused, and only allowed paths are committed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

HARNESS_OWNED = ("results/",)
"""Written by the harness itself; protected by :func:`restore_ledgers` instead of being reverted."""
STRATEGY_ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def check_strategy(strategy: str) -> str:
    if not STRATEGY_ID.match(strategy) or ".." in strategy:
        raise ValueError(f"not a strategy id: {strategy!r}")
    return strategy


def allowed_paths(strategy: str) -> tuple[str, ...]:
    return ("policy/", "tests/policy/", f"strategies/{check_strategy(strategy)}/")


def head_files(repo: Path) -> set[str]:
    return set(filter(None, _git(repo, "ls-tree", "-r", "--name-only", "-z", "HEAD").split("\0")))


def changed_paths(repo: Path) -> list[str]:
    """Every path git reports as changed (both sides of a rename), untracked files included, ignored excluded."""
    tokens = _git(repo, "status", "--porcelain", "--untracked-files=all", "-z").split("\0")
    paths, i = [], 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry:
            continue
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in status or "C" in status:  # the source path follows as its own token
            paths.append(tokens[i])
            i += 1
    return paths


def _remove(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)


def revert_outside(repo: Path, allowed: tuple[str, ...]) -> list[str]:
    """Unstage everything, then restore from HEAD (or remove) every changed path outside ``allowed`` and outside
    :data:`HARNESS_OWNED`, and remove symlinks anywhere in ``allowed``. Returns what it undid."""
    undone = restore_ledgers(repo)
    _git(repo, "reset", "-q")
    in_head = head_files(repo)
    for path in dict.fromkeys(changed_paths(repo)):
        if path.startswith(HARNESS_OWNED):
            continue
        if path.startswith(allowed):
            if (repo / path).is_symlink():
                _remove(repo / path)
                undone.append(path + " (symlink)")
            continue
        if path in in_head:
            _git(repo, "checkout", "HEAD", "--", path)
        else:
            _remove(repo / path)
        undone.append(path)
    if undone:
        log = state_dir(repo) / "guard.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as f:
            f.write("reverted: " + " ".join(undone) + "\n")
    return undone


def ensure_identity(repo: Path) -> None:
    """A host without user.email and with a bare hostname makes every ``git commit`` fail: give the repo one."""
    ok = subprocess.run(["git", "-C", str(repo), "var", "GIT_COMMITTER_IDENT"], capture_output=True).returncode == 0
    if not ok:
        _git(repo, "config", "user.name", "dexbench-harness")
        _git(repo, "config", "user.email", "harness@localhost")


def snapshot(repo: Path, allowed: tuple[str, ...], message: str) -> str:
    """Commit what changed inside ``allowed`` (nothing else) and return HEAD."""
    in_head = head_files(repo)
    present = [p for p in allowed if (repo / p).exists() or any(f.startswith(p) for f in in_head)]
    if present:
        _git(repo, "add", "-A", "--", *present)
        if _git(repo, "diff", "--cached", "--name-only").strip():
            ensure_identity(repo)
            _git(repo, "commit", "-q", "--no-verify", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def state_dir(repo: Path) -> Path:
    """Harness state kept outside the repo (shadow ledgers, guard log), out of the agent's working tree."""
    return Path(os.environ.get("HARNESS_STATE_DIR") or repo.resolve().parent / f".{repo.resolve().name}-harness")


def _shadow(repo: Path, ledger: Path) -> Path:
    return state_dir(repo) / "ledger_shadow" / ledger.name


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        path.unlink()
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def append_ledger(repo: Path, ledger: Path, line: str) -> None:
    """Append one line to a ledger and its shadow (the shadow is first seeded from an existing ledger)."""
    shadow = _shadow(repo, ledger)
    if not shadow.exists() and ledger.is_file() and not ledger.is_symlink():
        _atomic_write(shadow, ledger.read_bytes())
    data = (shadow.read_bytes() if shadow.exists() else b"") + (line + "\n").encode()
    _atomic_write(shadow, data)
    _atomic_write(ledger, data)


def restore_ledgers(repo: Path) -> list[str]:
    """Put back any ledger whose content differs from its shadow (an agent edited, replaced or linked it)."""
    restored = []
    shadow_dir = state_dir(repo) / "ledger_shadow"
    for shadow in sorted(shadow_dir.glob("*.jsonl")) if shadow_dir.is_dir() else []:
        ledger = repo / "results" / shadow.name
        if ledger.is_symlink() or not ledger.is_file() or ledger.read_bytes() != shadow.read_bytes():
            _atomic_write(ledger, shadow.read_bytes())
            restored.append(f"results/{shadow.name}")
    return restored


def tag_best(repo: Path, strategy: str, sha: str) -> str:
    """Point ``best/<strategy>`` at ``sha``, keeping the previous one as ``best/<strategy>@<n>``."""
    tag = f"best/{check_strategy(strategy)}"
    old = subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
                         capture_output=True, text=True)
    if old.returncode == 0:
        n = 1
        while subprocess.run(["git", "-C", str(repo), "rev-parse", "-q", "--verify", f"refs/tags/{tag}@{n}"],
                             capture_output=True).returncode == 0:
            n += 1
        _git(repo, "tag", f"{tag}@{n}", old.stdout.strip())
    _git(repo, "tag", "-f", tag, sha)
    return tag
