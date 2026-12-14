import os

from harness import guard
from tests.conftest import git

ALLOWED = guard.allowed_paths("s0-smoke")


def test_rename_out_of_harness_is_undone(repo):
    git(repo, "mv", "harness/run.py", "policy/stolen.py")
    guard.revert_outside(repo, ALLOWED)
    sha = guard.snapshot(repo, ALLOWED, "x")
    assert "harness/run.py" in git(repo, "ls-tree", "-r", "--name-only", sha)
    assert (repo / "harness/run.py").read_text() == "# stand-in\n"


def test_rm_cached_does_not_delete_or_commit_removal(repo):
    git(repo, "rm", "-q", "--cached", "harness/run.py")
    guard.revert_outside(repo, ALLOWED)
    sha = guard.snapshot(repo, ALLOWED, "x")
    assert (repo / "harness/run.py").exists()
    assert "harness/run.py" in git(repo, "ls-tree", "-r", "--name-only", sha)


def test_staged_new_file_outside_is_removed_without_crash(repo):
    (repo / "prompts/evil.md").write_text("e")
    git(repo, "add", "prompts/evil.md")
    undone = guard.revert_outside(repo, ALLOWED)
    assert "prompts/evil.md" in undone and not (repo / "prompts/evil.md").exists()


def test_symlink_in_policy_is_removed(repo):
    os.symlink("../results", repo / "policy/leak")
    undone = guard.revert_outside(repo, ALLOWED)
    assert not (repo / "policy/leak").exists() and any("symlink" in u for u in undone)


def test_untracked_dir_outside_is_removed(repo):
    (repo / "prompts/sub").mkdir()
    (repo / "prompts/sub/a.md").write_text("a")
    guard.revert_outside(repo, ALLOWED)
    assert not (repo / "prompts/sub/a.md").exists()


def test_snapshot_commits_only_allowed(repo):
    (repo / "policy/a.py").write_text("A=1\n")
    (repo / "results/dev.jsonl").write_text("{}\n")
    sha = guard.snapshot(repo, ALLOWED, "x")
    files = git(repo, "show", "--name-only", "--format=", sha)
    assert "policy/a.py" in files and "results" not in files


def test_shadow_seeded_from_existing_ledger_and_lives_outside_repo(repo):
    ledger = repo / "results/dev.jsonl"
    ledger.write_text('{"old": 1}\n')
    guard.append_ledger(repo, ledger, '{"new": 2}')
    assert ledger.read_text() == '{"old": 1}\n{"new": 2}\n'
    assert not str(guard.state_dir(repo)).startswith(str(repo.resolve()) + "/")
    ledger.write_text('{"forged": 1}\n')
    assert guard.restore_ledgers(repo) == ["results/dev.jsonl"]
    assert ledger.read_text() == '{"old": 1}\n{"new": 2}\n'
