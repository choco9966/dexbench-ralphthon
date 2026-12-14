import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness.run import HarnessConfig

FAKE_DOCKER = Path(__file__).parent / "fake" / "docker.py"
FIXTURES = Path(__file__).parent / "fixtures"

STRATEGY_TOML = """
path = "server"
policy = "dexbench_policy_server.example:HoldPose"
flags = { skills = false }
max_smoke = 2
max_dev = 1
time_box_min = 10
"""

S6_TOML = """
path = "registered"
registered_model = "astra_l1_shapes"
cost_budget_usd = 2.0
max_smoke = 1
max_dev = 0
time_box_min = 15
"""


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    for d in ("policy", "harness", "results", "strategies/s0-smoke", "strategies/s6-official-astra-diag", "prompts"):
        (r / d).mkdir(parents=True)
    (r / "strategies/s0-smoke/strategy.toml").write_text(STRATEGY_TOML)
    (r / "strategies/s6-official-astra-diag/strategy.toml").write_text(S6_TOML)
    (r / "policy/__init__.py").write_text("")
    (r / "harness/run.py").write_text("# stand-in\n")
    (r / "prompts/x.md").write_text("x\n")
    (r / ".gitignore").write_text("runs/\n")
    git(r, "init", "-q", "-b", "main")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "init")
    return r


@pytest.fixture
def cfg(repo, tmp_path, monkeypatch):
    host_out = tmp_path / "outputs"
    host_out.mkdir()
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "docker.log"))
    monkeypatch.setenv("FAKE_HOST_ROOT", str(host_out))
    monkeypatch.setenv("FAKE_CONTAINER_ROOT", "/ws/DexBench/outputs/ours")
    monkeypatch.setenv("FAKE_FIXTURE", str(FIXTURES / "arena_smoke"))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")
    return HarnessConfig(repo=repo, container="dexbench", repo_in_container="/ws/DexBench",
                         host_out_root=host_out, container_out_root="/ws/DexBench/outputs/ours",
                         docker_bin=f"{sys.executable} {FAKE_DOCKER}", python_bin=sys.executable)
