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
        Image.fromarray(np.tile(np.array([60, 120], np.uint8), (8, 4))[..., None].repeat(3, 2)).save(frames / "a.png")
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


def _frames(cfg, rid, img):
    frames = cfg.runs_dir / rid / "frames"
    frames.mkdir(parents=True)
    Image.fromarray(img).save(frames / "a.png")


def test_a_uniform_render_fails_g2(cfg):
    def run(strategy):
        _frames(cfg, f"r-{strategy}", np.full((8, 8, 3), 90, np.uint8))   # lit but blank
        return _rec(f"r-{strategy}")
    report = O.check(cfg, ["G2"], run=run)
    assert not report["gates"]["G2"]["pass"] and report["gates"]["G2"]["contrast"] == 0.0


def test_g4_is_skipped_when_astra_failed_and_g3_gives_sec_ep_without_g2(cfg):
    def run(strategy):
        _frames(cfg, f"r-{strategy}", np.zeros((8, 8, 3), np.uint8))       # G2 fails on black frames
        return _rec(f"r-{strategy}", wall_s=320.0)
    called = []
    report = O.check(cfg, ["G2", "G3", "G5", "G4"], run=lambda s: called.append(s) or run(s),
                     transport=lambda payload, timeout: {"output": [], "usage": {}})
    assert report["gates"]["G4"].get("skipped") and "s0-slow" not in called
    assert report["sec_per_episode"] == 100.0 and report["policy_path"] == "A"   # (320 - 120) / 2, from G3


def test_site_gates_run_fresh(cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(O, "run_cell", lambda spec, c, fresh=False: seen.append(fresh) or _rec("r"))
    monkeypatch.setattr(O, "load_spec", lambda repo, strategy, tier: object())
    O.check(cfg, ["G3"])
    assert seen == [True]


class _Agent:
    """Writes a ledger line and the HANDOFF on its second poll, then reports complete."""
    def __init__(self, cfg, final="complete", write=True, run_status="ok"):
        self.cfg, self.final, self.write, self.polls, self.stopped, self.goal = cfg, final, write, 0, False, None
        self.run_status = run_status

    def start(self, strategy, goal):
        self.goal = (strategy, goal)

    def status(self):
        self.polls += 1
        if self.polls == 2 and self.write:
            self.cfg.results_dir.mkdir(exist_ok=True)
            with (self.cfg.results_dir / "dev.jsonl").open("a") as f:
                f.write(json.dumps({"run_id": "g6", "strategy": "s0-smoke", "status": self.run_status,
                                    "planned": 2, "completed": 2 if self.run_status == "ok" else 0}) + "\n")
            (self.cfg.repo / "strategies/s0-smoke/HANDOFF.md").write_text("```yaml\nstrategy: s0-smoke\n```\n")
        return self.final if self.polls >= 2 else "active"

    def stop(self):
        self.stopped = True

    def screen(self):
        return "codex: waiting for approval"


def _clock():
    t = [0.0]
    return (lambda: t[0]), (lambda s: t.__setitem__(0, t[0] + s))


def test_g6_passes_on_a_new_ledger_line_and_complete_and_removes_its_note(cfg):
    import shutil
    from pathlib import Path
    shutil.copytree(Path(__file__).resolve().parents[1] / "prompts", cfg.repo / "prompts", dirs_exist_ok=True)
    agent = _Agent(cfg)
    clock, sleep = _clock()
    out = O.g6(cfg, agent, clock=clock, sleep=sleep)
    assert out["pass"] and out["new_lines"] == 1 and agent.stopped
    assert agent.goal[0] == "s0-smoke" and "--fresh" in agent.goal[1] and "\n" not in agent.goal[1]
    assert not (cfg.repo / "strategies/s0-smoke/HANDOFF.md").exists()


def test_g6_times_out_with_the_screen(cfg):
    import shutil
    from pathlib import Path
    shutil.copytree(Path(__file__).resolve().parents[1] / "prompts", cfg.repo / "prompts", dirs_exist_ok=True)
    agent = _Agent(cfg, final="active", write=False)
    clock, sleep = _clock()
    out = O.g6(cfg, agent, timeout_s=60, clock=clock, sleep=sleep)
    assert not out["pass"] and "approval" in out["screen_tail"] and agent.stopped


def test_g6_fails_fast_when_the_smoke_failed_or_never_ran(cfg):
    import shutil
    from pathlib import Path
    shutil.copytree(Path(__file__).resolve().parents[1] / "prompts", cfg.repo / "prompts", dirs_exist_ok=True)
    for agent in (_Agent(cfg, run_status="infra_fail"), _Agent(cfg, write=False)):
        clock, sleep = _clock()
        out = O.g6(cfg, agent, poll_s=10, clock=clock, sleep=sleep)
        assert not out["pass"] and out["status"] == "complete" and out["wall_s"] <= 30 and "screen_tail" in out
