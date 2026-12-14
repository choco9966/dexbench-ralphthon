import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
START = REPO / "scripts/site/start_container.sh"
FAKE = REPO / "tests/fake/docker_site.py"


@pytest.fixture
def site(tmp_path):
    dex = tmp_path / "DexBench"
    (dex / "assets").mkdir(parents=True)
    (dex / "outputs/db_conditions").mkdir(parents=True)
    (tmp_path / "home").mkdir()
    env = {**os.environ, "DOCKER": f"{FAKE}", "FAKE_LOG": str(tmp_path / "docker.log"), "FAKE_DEX": str(dex),
           "FAKE_TMP": str(tmp_path / "ctmp"), "FAKE_IMAGE": "dexbench_arena:external", "ACCEPT_EULA": "Y",
           "HOME": str(tmp_path / "home")}
    (tmp_path / "ctmp").mkdir()
    return dex, env, tmp_path


def _start(site, *extra, **env):
    dex, base, _ = site
    return subprocess.run(["bash", str(START), "dexbench_arena:external", str(dex), *extra],
                          capture_output=True, text=True, env={**base, **env}, timeout=60)


def _log(tmp_path):
    return [json.loads(x) for x in (tmp_path / "docker.log").read_text().splitlines()]


def test_dry_run_passes_the_command_as_one_string_with_the_official_mounts(site):
    out = _start(site, "--dry-run").stdout
    assert out.rstrip().endswith("exec\\ sleep\\ infinity")          # one argument for the entrypoint's bash -ic
    for want in ("--init", "--network host", "--ipc host", "dst=/workspaces/dexbench_arena/outputs/db_conditions\\,readonly",
                 "dst=/workspaces/dexbench_arena/assets\\,readonly"):
        assert want in out, want


def test_start_then_probe_as_the_host_user(site):
    dex, _, tmp = site
    done = _start(site)
    assert done.returncode == 0, done.stderr
    assert "P4 PASS" in done.stdout and (dex / "outputs/ours").is_dir()
    execs = [a for a in _log(tmp) if a[0] == "exec"]
    assert execs and all(a[1:3] == ["-u", f"{os.getuid()}:{os.getgid()}"] for a in execs)


def test_a_container_that_exits_fails_with_its_log(site):
    done = _start(site, FAKE_STATE="dead")
    assert done.returncode == 1 and "missing operand" in done.stderr


def test_someone_elses_container_is_not_reused_or_removed(site):
    _, _, tmp = site
    done = _start(site, FAKE_STATE="other")
    assert done.returncode == 1 and "rm -f dexbench" in done.stderr
    assert not any(a[0] in ("run", "rm") for a in _log(tmp))


def test_the_same_container_is_reused(site):
    done = _start(site, FAKE_STATE="match")
    assert done.returncode == 0 and "P4 reuse" in done.stdout


def test_eula_must_be_accepted(site):
    done = _start(site, ACCEPT_EULA="")
    assert done.returncode == 1 and "ACCEPT_EULA" in done.stderr


def test_a_stopped_leftover_shows_its_log(site):
    dex, env, tmp = site
    (tmp / "docker.log.started").touch()                               # a container from an earlier attempt
    done = _start(site, FAKE_STATE="dead")
    assert done.returncode == 1 and "missing operand" in done.stderr and "rm -f" in done.stderr


PRE = REPO / "scripts/site/preflight.sh"


def _pre(site, *args, **env):
    dex, base, tmp = site
    return subprocess.run(["bash", str(PRE), *args], capture_output=True, text=True, timeout=60,
                          env={**base, "DEXBENCH_DIR": str(dex), "PREFLIGHT_LOGS": str(tmp / "logs"), **env})


def test_p5_runs_the_newton_gpu_smoke_as_the_host_user(site):
    _, _, tmp = site
    done = _pre(site, "P5", FAKE_EXEC_STDOUT='SIMULATION_GPU_SMOKE={"ok": true}')
    assert done.returncode == 0, done.stdout
    smoke = [a for a in _log(tmp) if "/opt/dexbench-smoke-simulation.py" in a]
    assert smoke and smoke[0][smoke[0].index("--presets") + 1] == "newton" and smoke[0][1] == "-u"
    assert "PASS GPU smoke (newton)" in (tmp / "logs/steps.log").read_text()


def test_from_stops_at_the_first_failed_step(site):
    done = _pre(site, "--from", "P5", FAKE_EXEC_STDOUT="ImportError", FAKE_EXEC_RC="1")
    assert done.returncode == 1 and "stopped at P5" in done.stdout and "== P6" not in done.stdout


def test_from_rejects_a_step_it_does_not_run(site):
    done = _pre(site, "--from", "P2")
    assert done.returncode == 2 and "P4, P5 or P6" in done.stderr


def test_p5_fails_when_the_smoke_exits_nonzero_even_with_its_marker(site):
    done = _pre(site, "P5", FAKE_EXEC_STDOUT="SIMULATION_GPU_SMOKE={} then a crash", FAKE_SMOKE_RC="3")
    assert done.returncode == 1 and "PASS dexbench_arena registers" in done.stdout and "exit 3" in done.stdout

