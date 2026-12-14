import json
import subprocess

import numpy as np
from PIL import Image

from harness import onsite as O
from harness.run import RunRecord


def _rec(run_id, status="ok", completed=2, planned=2, wall_s=360.0):
    return RunRecord(run_key="k", run_id=run_id, spec={}, git_sha="s", started="t", wall_s=wall_s, status=status,
                     attempts=1, planned=planned, completed=completed, successes=0)


def _sh(gpu="NVIDIA L40S", running="true", rows_rc=0):
    def sh(argv):
        if argv[0] == "nvidia-smi":
            return subprocess.CompletedProcess(argv, 0, gpu + "\n", "")
        if "inspect" in argv:
            return subprocess.CompletedProcess(argv, 0, running + "\n", "")
        return subprocess.CompletedProcess(argv, rows_rc, "", "")
    return sh


def _ok_transport(payload, timeout):
    return {"output": [{"type": "function_call", "name": "ready", "arguments": '{"ready": true}'}],
            "usage": {"input_tokens": 10, "output_tokens": 5}}


def test_all_gates_pass_and_report_feeds_the_conductor(cfg):
    def run(strategy):
        rid = f"r-{strategy}"
        frames = cfg.runs_dir / rid / "frames"
        frames.mkdir(parents=True)
        Image.fromarray(np.full((8, 8, 3), 90, np.uint8)).save(frames / "a.png")
        return _rec(rid)
    report = O.check(cfg, ["G1", "G2", "G3", "G4", "G5"], run=run, sh=_sh(), transport=_ok_transport)
    assert all(g["pass"] for g in report["gates"].values())
    assert report["sec_per_episode"] == 120.0          # (360 - 120) / 2
    assert report["policy_path"] == "A" and report["astra_ok"] is True
    assert json.loads((cfg.runs_dir / "onsite/report.json").read_text())["policy_path"] == "A"


def test_black_frames_fail_g2_and_failed_g3_means_path_b(cfg):
    def run(strategy):
        rid = f"r-{strategy}"
        frames = cfg.runs_dir / rid / "frames"
        frames.mkdir(parents=True)
        Image.fromarray(np.zeros((8, 8, 3), np.uint8)).save(frames / "a.png")
        return _rec(rid, status="infra_fail", completed=0) if strategy == "s0-inproc" else _rec(rid)
    report = O.check(cfg, ["G2", "G3"], run=run)
    assert not report["gates"]["G2"]["pass"] and not report["gates"]["G3"]["pass"]
    assert report["policy_path"] == "UNKNOWN"


def test_gates_are_kept_across_calls_and_a_crash_is_a_failure(cfg):
    def run(strategy):
        raise RuntimeError("docker down")
    O.check(cfg, ["G1"], sh=_sh(gpu="Apple M4"))
    report = O.check(cfg, ["G4"], run=run)
    assert set(report["gates"]) == {"G1", "G4"} and not report["gates"]["G1"]["pass"]
    assert "docker down" in report["gates"]["G4"]["error"]
