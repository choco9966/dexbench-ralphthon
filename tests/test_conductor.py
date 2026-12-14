import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from harness import conductor as C
from tests.conftest import git

REPO = Path(__file__).resolve().parents[1]
DAY = datetime(2026, 12, 15, 10, 45)


def rec(strategy, tier, successes, rows=None, status="ok", planned=None, run_id=None):
    rows = rows or [{"success": i < successes, "failure_type": None if i < successes else "grasp_miss",
                     "stage": "SETTLE" if i < successes else "GRASP"} for i in range(10 if tier == "dev" else 2)]
    n = len(rows)
    return {"strategy": strategy, "tier": tier, "planned": planned or n, "completed": n, "successes": successes,
            "status": status, "rows": rows, "run_id": run_id or f"{strategy}-{tier}-{successes}-{id(rows)}",
            "task": "l2"}


# ---------- text ----------

def test_render_strict_and_goal_templates_fit_rules():
    with pytest.raises(KeyError):
        C.render("x {{missing}}", {})
    values = {"B": 4, "target": 6, "baseline_ref": "best/s1-skills", "policy_path": "A", "astra_model": "gpt-6-astra",
              "deadline_kst": "12:00", "freeze_at_kst": "14:00", "blocker_evidence": "x"}
    for strategy in C.ORDER:
        text = C.one_line(C.render((REPO / "prompts/goals" / f"{strategy}.md").read_text(), values))
        assert "{{" not in text and len(text) <= 1200, strategy
        assert not any(f in text for f in C.FORBIDDEN), strategy


def test_every_steer_template_renders_with_conductor_values():
    for path in (REPO / "prompts/steers").glob("*.md"):
        out = C._lenient(path.read_text(), {})
        assert "{{" not in out and out.startswith("[STEER:")


# ---------- numbers ----------

def test_target_for():
    assert C.target_for("s1-skills", None) == 4
    assert (C.target_for("s2-verifier", 4), C.target_for("s3-astra-recovery", 4)) == (6, 6)
    assert (C.target_for("s2-verifier", 8), C.target_for("s3-astra-recovery", 8)) == (9, 9)
    assert (C.target_for("s2-verifier", None), C.target_for("s3-astra-recovery", None)) == (3, 4)
    assert C.target_for("s4-perception", 9) == 10


def test_freeze_at_moves_earlier_when_episodes_are_slow():
    assert C.freeze_at(DAY, 60).strftime("%H:%M") == "14:00"           # 20 rows * 72 s = 24 min fits
    assert C.freeze_at(DAY, 180).strftime("%H:%M") == "13:43"          # 15:05 - 72 min - 10 min


def test_time_box_grows_with_slow_episodes():
    assert C.time_box("s1-skills", 60) == timedelta(minutes=45)
    assert C.time_box("s1-skills", 180) > timedelta(minutes=45)
    assert C.time_box("s3-astra-recovery", 120) > C.time_box("s3-astra-recovery", 60)


# ---------- decide ----------

def ctx(**kw):
    base = dict(now=DAY, strategy="s2-verifier", goal_status="active", records=[], B=4, target=6,
                box_end=DAY + timedelta(minutes=40), freeze_at=DAY.replace(hour=14, minute=0), hard_stop=DAY.replace(hour=14, minute=30),
                astra_committed_usd=0.0, idle_min=0.0, evaluating=False, sent=set())
    base.update(kw)
    return C.Ctx(**base)


def test_decide_global_order():
    assert C.decide(ctx(now=DAY.replace(hour=14, minute=31))).kind == "STOP_ALL"
    assert C.decide(ctx(now=DAY.replace(hour=14, minute=1))).kind == "FREEZE"
    assert C.decide(ctx(astra_committed_usd=41)).steer == "budget_warning"
    assert C.decide(ctx(astra_committed_usd=41, sent={"budget"})).kind == "WAIT"


@pytest.mark.parametrize("status,kind", [("complete", "NEXT"), ("blocked", "ROUTE_BLOCKED"),
                                         ("usage_limited", "HALT"), ("budget_limited", "NEXT")])
def test_decide_goal_status(status, kind):
    assert C.decide(ctx(goal_status=status)).kind == kind


def test_target_met_needs_full_valid_dev():
    nine = rec("s2-verifier", "dev", 9)
    nine["completed"] = 9
    assert C.decide(ctx(records=[nine], sent={f"s2-verifier:dev:{nine['run_id']}"})).kind == "WAIT"
    six = rec("s2-verifier", "dev", 6)
    a = C.decide(ctx(records=[six]))
    assert a.kind == "HANDOFF" and a.reason == "TARGET_MET"


def test_caps_and_time_box():
    devs = [rec("s2-verifier", "dev", 2), rec("s2-verifier", "dev", 3)]
    assert C.decide(ctx(records=devs)).reason == "EXHAUSTED"
    assert C.decide(ctx(now=DAY + timedelta(minutes=41))).reason == "TIME_LIMIT"


def test_repeated_failure_steers_once_per_pair():
    a, b = rec("s2-verifier", "smoke", 0, run_id="r1"), rec("s2-verifier", "smoke", 0, run_id="r2")
    first = C.decide(ctx(records=[a, b]))
    assert first.steer == "repeated_failure"
    assert C.decide(ctx(records=[a, b], sent={first.key})).kind == "WAIT"


def test_idle_progress_then_handoff():
    a = C.decide(ctx(idle_min=11))
    assert a.steer == "progress_check"
    assert C.decide(ctx(idle_min=4, sent={a.key})).kind == "WAIT"        # idle restarts at the steer
    assert C.decide(ctx(idle_min=6, sent={a.key})).reason == "STALLED"
    assert C.decide(ctx(idle_min=30, evaluating=True)).kind == "WAIT"


# ---------- entry ----------

def test_entry_conditions():
    late = DAY.replace(hour=13, minute=55)
    freeze = DAY.replace(hour=14, minute=0)
    assert not C.entry_check("s1-skills", [], {}, late, freeze, 60, True)[0]
    assert not C.entry_check("s2-verifier", [rec("s1-skills", "smoke", 0)], {}, DAY, freeze, 60, True)[0]
    grasped = rec("s1-skills", "smoke", 0, rows=[{"success": False, "stage": "LIFT_VERIFY", "failure_type": "lift_fail"}] * 2)
    assert C.entry_check("s2-verifier", [grasped], {}, DAY, freeze, 60, True)[0]
    assert not C.entry_check("s3-astra-recovery", [grasped], {}, DAY, freeze, 60, False)[0]
    few_grasp = rec("s1-skills", "dev", 5, rows=[{"success": True, "stage": "SETTLE"}] * 5 + [
        {"success": False, "stage": "TRANSFER", "failure_type": "transfer_drop"}] * 4 + [
        {"success": False, "stage": "GRASP", "failure_type": "grasp_miss"}])
    assert not C.entry_check("s2-verifier", [few_grasp], {}, DAY, freeze, 60, True)[0]   # only 1 grasp-family failure
    many_grasp = rec("s1-skills", "dev", 5, rows=[{"success": True, "stage": "SETTLE"}] * 5 + [
        {"success": False, "stage": "LIFT_VERIFY", "failure_type": "grasp_slip"}] * 2 + [
        {"success": False, "stage": "TRANSFER", "failure_type": "transfer_drop"}] * 3)
    assert C.entry_check("s2-verifier", [many_grasp], {}, DAY, freeze, 60, True)[0]
    ten = rec("s1-skills", "dev", 10)
    assert not C.entry_check("s2-verifier", [ten], {}, DAY, freeze, 60, True)[0]
    pos = rec("s3-astra-recovery", "dev", 5, rows=[{"success": True}] * 5 + [
        {"success": False, "failure_type": "approach_miss"}] * 3 + [{"success": False, "failure_type": "grasp_slip"}] * 2)
    assert C.entry_check("s4-perception", [pos], {}, DAY, freeze, 60, True)[0]
    assert not C.entry_check("s5-h1-planb", [pos], {}, DAY, freeze, 60, True)[0]
    lost = rec("s1-skills", "smoke", 0, status="infra_fail", rows=[{"run": "train_0", "index": 10, "success": None}])
    assert C.entry_check("s5-h1-planb", [lost], {"s1-skills": {"blocker": "l2_env"}}, DAY, freeze, 60, True)[0]


# ---------- drivers ----------

def test_goal_store_reads_latest_since(tmp_path):
    db = tmp_path / "goals.sqlite"
    with sqlite3.connect(db) as c:
        c.execute("CREATE TABLE thread_goals (thread_id TEXT, goal_id TEXT, objective TEXT, status TEXT, "
                  "created_at_ms INTEGER, updated_at_ms INTEGER)")
        c.execute("INSERT INTO thread_goals VALUES ('old', 'g', 'o', 'complete', 100, 100)")
        c.execute("INSERT INTO thread_goals VALUES ('new', 'g', 'o', 'active', 200, 200)")
    store = C.GoalStore(db)
    assert store.latest_since(150) == ("new", "active")
    assert store.latest_since(300) is None
    assert C.GoalStore(tmp_path / "none.sqlite").latest_since(0) is None


def test_tmux_driver_commands(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setenv("CONDUCTOR_TUI_WAIT_S", "0")
    T = ["tmux", "-L", "dexbench"]
    found = [None]

    class Store:
        def latest_since(self, ms):
            return found[0]

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1 if "fail" in " ".join(argv) else 0)

    d = C.TmuxGoalDriver(tmp_path, "gpt-6-astra", store=Store(), run=run, log=lambda m: None)
    d.start("s1-skills", "목표 한 줄")
    assert any("new-session" in c and any("gpt-6-astra" in x for x in c) for c in calls)
    assert [*T, "send-keys", "-t", "dexbench-s1-skills", "-l", "/goal 목표 한 줄"] in calls
    d.steer("before thread")  # thread unknown yet -> typed
    assert [*T, "send-keys", "-t", "dexbench-s1-skills", "-l", "before thread"] in calls
    monkeypatch.setenv("CONDUCTOR_GOAL_WAIT_S", "0")
    assert d.status() is None                                     # no goal row: /goal typed once more
    assert sum(c == [*T, "send-keys", "-t", "dexbench-s1-skills", "-l", "/goal 목표 한 줄"] for c in calls) == 2
    found[0] = ("thread-1", "active")
    assert d.status() == "active"
    d.steer("[STEER: X] hi")
    assert ["codex", "queue", "--thread", "thread-1", "--message", "[STEER: X] hi"] in calls
    d.steer("[STEER: fail] x")                                    # queue failed -> typed
    assert [*T, "send-keys", "-t", "dexbench-s1-skills", "-l", "[STEER: fail] x"] in calls


def test_exec_driver_status_and_resume(tmp_path):
    started = []

    class P:
        running = False

        def __init__(self, argv, **kw):
            started.append(argv)
            assert kw.get("stdin") is subprocess.DEVNULL      # codex exec reads an open stdin and never starts
            self.terminated = False

        def poll(self):
            return None if P.running and not self.terminated else 0

        def terminate(self):
            self.terminated = True

    d = C.ExecResumeDriver(tmp_path, "m", popen=P)
    d.start("s1-skills", "goal text")
    assert started[0][:2] == ["codex", "exec"] and started[0][-1] == "goal text"
    (tmp_path / "runs/codex_s1-skills_0.log").write_text("session id: 0199a7a0-1111-2222-3333-444455556666\n")
    d.steer("[STEER: A]")
    assert d.status() == "active"
    assert started[1][2] == "resume" and "--dangerously-bypass-approvals-and-sandbox" in started[1]
    assert "0199a7a0-1111-2222-3333-444455556666" in started[1] and "[STEER: A]" in started[1][-1]
    assert d.status() == "active" and d.status() == "active"      # resumed up to MAX_RESUMES (3) times
    assert d.status() == "blocked"
    P.running = True
    d.start("s1-skills", "again")
    d.steer("[STEER: HANDOFF_REQUIRED] stop")                     # urgent: the running exec is stopped
    assert d.proc.terminated and d.status() == "active" and "HANDOFF_REQUIRED" in started[-1][-1]
    P.running = False
    (tmp_path / "strategies/s1-skills").mkdir(parents=True)
    (tmp_path / "strategies/s1-skills/HANDOFF.md").write_text("outcome: STALLED\n")
    assert d.status() == "complete"


# ---------- the loop ----------

class FakeDriver:
    def __init__(self, script):
        self.script, self.goal, self.steers, self.stopped = list(script), None, [], False

    def start(self, strategy, goal_line):
        self.goal = goal_line

    def status(self):
        return self.script.pop(0) if self.script else "active"

    def steer(self, text):
        self.steers.append(text)

    def stop(self):
        self.stopped = True


@pytest.fixture
def crepo(repo):
    shutil.copytree(REPO / "prompts", repo / "prompts", dirs_exist_ok=True)
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "prompts")
    return repo


def make(crepo, driver, minutes_per_poll=1, plan=None):
    t = [DAY]

    def sleep(_):
        t[0] += timedelta(minutes=minutes_per_poll)

    plan = plan or C.Plan(order=["s1-skills"], model="m", sec_per_episode=60, poll_s=0, astra_ok=True)
    return C.Conductor(crepo, plan, lambda: driver, now=lambda: t[0], sleep=sleep, evaluating=lambda s: False), t


def test_loop_sends_rendered_goal_and_moves_on_complete(crepo, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "t"); monkeypatch.setenv("GIT_AUTHOR_EMAIL", "t@t")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "t"); monkeypatch.setenv("GIT_COMMITTER_EMAIL", "t@t")
    d = FakeDriver(["active", "complete"])
    cond, _ = make(crepo, d)
    assert cond.run_strategy("s1-skills") == "NEXT"
    assert "{{" not in d.goal and "s1-skills" in d.goal and "\n" not in d.goal
    assert git(crepo, "rev-parse", "--abbrev-ref", "HEAD") == "strategy/s1-skills"
    assert git(crepo, "rev-parse", "-q", "--verify", "refs/tags/start/s1-skills")
    handoff = C.read_handoff(crepo, "s1-skills")
    assert handoff["strategy"] == "s1-skills" and d.stopped
    state = json.loads((crepo / "runs/conductor_state.json").read_text())
    assert state["target"] == 4 and state["freeze_at_kst"] == "14:00"


def test_loop_target_met_sends_handoff_then_waits_for_complete(crepo, monkeypatch):
    for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(k, "t")
    for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(k, "t@t")
    d = FakeDriver(["active", "active", "active", "complete"])
    cond, _ = make(crepo, d)
    (crepo / "results").mkdir(exist_ok=True)
    real_read = C.read_records
    calls = [0]

    def records(repo):
        calls[0] += 1
        return [] if calls[0] == 1 else [rec("s1-skills", "dev", 5, run_id="dev1")]

    monkeypatch.setattr(C, "read_records", records)
    assert cond.run_strategy("s1-skills") == "NEXT"
    assert any(s.startswith("[STEER: HANDOFF_REQUIRED]") for s in d.steers)
    assert sum(s.startswith("[STEER: HANDOFF_REQUIRED]") for s in d.steers) == 1
    monkeypatch.setattr(C, "read_records", real_read)


def test_loop_skips_when_entry_fails(crepo):
    d = FakeDriver([])
    cond, _ = make(crepo, d)
    assert cond.run_strategy("s2-verifier") == "SKIPPED" and d.goal is None


# ---------- review fixes (T4–T7 review) ----------

def _gitenv(monkeypatch):
    for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(k, "t")
    for k in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(k, "t@t")


def test_old_files_do_not_make_a_fresh_strategy_idle(crepo, monkeypatch):
    _gitenv(monkeypatch)
    d = FakeDriver(["active"] * 9 + ["complete"])
    cond, _ = make(crepo, d)
    assert cond.run_strategy("s1-skills") == "NEXT"
    assert d.steers == []                      # nothing in 9 minutes: no progress check, no handoff


def test_idle_after_start_checks_then_hands_off_as_stalled(crepo, monkeypatch):
    _gitenv(monkeypatch)
    d = FakeDriver(["active"] * 40)
    cond, _ = make(crepo, d)
    assert cond.run_strategy("s1-skills") == "NEXT"
    kinds = [s.split("]")[0] for s in d.steers]
    assert kinds == ["[STEER: PROGRESS_CHECK", "[STEER: HANDOFF_REQUIRED"]
    assert "최근 10분" in d.steers[0]
    assert C.read_handoff(crepo, "s1-skills")["outcome"] == "STALLED"


def test_next_strategy_starts_from_the_baseline_best_not_the_last_tip(crepo, monkeypatch):
    _gitenv(monkeypatch)
    git(crepo, "checkout", "-q", "-b", "strategy/s1-skills")
    (crepo / "policy/p.py").write_text("GOOD\n")
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "good"); git(crepo, "tag", "best/s1-skills")
    (crepo / "policy/p.py").write_text("WORSE\n")
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "worse")
    git(crepo, "branch", "strategy/s2-verifier", "main")
    git(crepo, "checkout", "-q", "strategy/s2-verifier")
    (crepo / "strategies/s2-verifier").mkdir(parents=True)
    (crepo / "strategies/s2-verifier/strategy.toml").write_text('path = "server"\npolicy = "policy.p:P"\n')
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "s2 files")
    git(crepo, "checkout", "-q", "strategy/s1-skills")
    (crepo / "policy/p.py").write_text("UNCOMMITTED\n")
    (crepo / "policy/stray.py").write_text("x\n")
    note = C.prepare_branch(crepo, "s2-verifier", "best/s1-skills", "A")
    assert (crepo / "policy/p.py").read_text() == "GOOD\n" and not (crepo / "policy/stray.py").exists()
    assert 'path = "inproc"' in (crepo / "strategies/s2-verifier/strategy.toml").read_text() and "inproc" in note
    assert git(crepo, "rev-parse", "--abbrev-ref", "HEAD") == "strategy/s2-verifier"
    assert git(crepo, "rev-parse", "start/s2-verifier") == git(crepo, "rev-parse", "HEAD")
    assert git(crepo, "status", "--porcelain") == ""


def test_entry_l2_env_s1_gates_s3_share_and_infra_rows():
    freeze = DAY.replace(hour=14, minute=0)
    grasped = rec("s1-skills", "smoke", 0, rows=[{"success": False, "stage": "LIFT_VERIFY", "failure_type": "lift_fail"}] * 2)
    broken = {"s1-skills": {"blocker": "l2_env"}}
    one_lost = rec("s1-skills", "smoke", 0, status="infra_fail", rows=[{"run": "train_0", "index": 10, "success": None}])
    assert not C.entry_check("s3-astra-recovery", [grasped, one_lost], broken, DAY, freeze, 60, True)[0]
    assert not C.entry_check("s1-skills", [], {}, DAY, freeze, 60, True, "UNKNOWN")[0]
    assert C.entry_check("s1-skills", [], {}, DAY, freeze, 60, True, "B")[0]
    # 12:50 with sec_ep 120: S3's share (15 + 2*6.8 + 27*... min) is reserved, so S2 cannot start; S3 can
    late = DAY.replace(hour=12, minute=50)
    assert not C.entry_check("s2-verifier", [grasped], {}, late, freeze, 120, True)[0]
    assert C.entry_check("s2-verifier", [grasped], {}, late, freeze, 120, False)[0]
    lost = rec("s1-skills", "smoke", 0, status="infra_fail",
               rows=[{"run": "train_0", "index": 10, "success": None}, {"run": "train_1", "index": 10, "success": None}])
    assert C.infra_rows([lost, dict(lost, run_id="again")]) == 2
    assert C.entry_check("s5-h1-planb", [lost], {}, DAY, freeze, 60, True)[0]


def test_every_steer_renders_strictly_with_the_values_the_conductor_computes():
    mine = [rec("s2-verifier", "smoke", 0, run_id="r1"), rec("s2-verifier", "dev", 5, run_id="r2")]
    values = {"B": 4, "target": 6, "baseline_ref": "best/s1-skills", "policy_path": "A", "astra_model": "m",
              "deadline_kst": "12:00", "freeze_at_kst": "14:00", "blocker_evidence": "x"}
    vals = C.steer_values(values, "s2-verifier", mine, C.Action("STEER", "dev result"), DAY,
                          DAY - timedelta(minutes=20), DAY + timedelta(minutes=15), 11.4, (30.0, 2.5), "s3-astra-recovery")
    for path in (REPO / "prompts/steers").glob("*.md"):
        text = C.render(path.read_text(), vals)          # strict: a missing value raises
        assert "{{" not in text
    assert vals["delta"] == "+1" and vals["remaining_min"] == 15 and vals["pct"] == 65
    assert vals["first_failed_stage"] == "GRASP" and vals["failure_summary"] == "grasp_miss 5"


def test_handoff_reads_only_the_yaml_block_and_keeps_agent_text(crepo, monkeypatch):
    _gitenv(monkeypatch)
    class Writes(FakeDriver):
        def status(self):  # the agent writes a HANDOFF.md without the YAML block, then completes
            (crepo / "strategies/s1-skills").mkdir(parents=True, exist_ok=True)
            (crepo / "strategies/s1-skills/HANDOFF.md").write_text("에이전트 메모\noutcome: whatever\n")
            return "complete"
    cond, _ = make(crepo, Writes([]))
    cond.run_strategy("s1-skills")
    text = (crepo / "strategies/s1-skills/HANDOFF.md").read_text()
    h = C.read_handoff(crepo, "s1-skills")
    assert h["outcome"] == "STALLED" and h["best_ref"] == "UNKNOWN" and "에이전트 메모" in text


def test_running_eval_is_stopped_before_moving_on(crepo, monkeypatch):
    _gitenv(monkeypatch)
    stopped = []
    d = FakeDriver(["active", "complete"])
    t = [DAY]
    cond = C.Conductor(crepo, C.Plan(order=["s1-skills"], model="m", sec_per_episode=60, poll_s=0, astra_ok=True),
                       lambda: d, now=lambda: t[0], sleep=lambda _: t.__setitem__(0, t[0] + timedelta(minutes=1)),
                       evaluating=lambda s: True, stop=lambda: stopped.append(1))
    assert cond.run_strategy("s1-skills") == "NEXT" and stopped == [1]


def test_freeze_moves_earlier_when_s3_holds_the_best(crepo):
    cond, _ = make(crepo, FakeDriver([]), plan=C.Plan(order=["s3-astra-recovery"], model="m", sec_per_episode=180,
                                                       poll_s=0, astra_ok=True))
    s1 = rec("s1-skills", "dev", 3)
    s3 = rec("s3-astra-recovery", "dev", 6)
    assert cond._freeze_now([s1]).strftime("%H:%M") == "13:43"        # 15:05 - 20*180*1.2 s - 10 min
    assert cond._freeze_now([s1, s3]).strftime("%H:%M") == "13:07"    # x1.5: 15:05 - 20*270*1.2 s - 10 min


def test_paused_twice_sends_one_resume(crepo, monkeypatch):
    _gitenv(monkeypatch)
    d = FakeDriver(["paused", "paused", "paused", "complete"])
    cond, _ = make(crepo, d)
    cond.run_strategy("s1-skills")
    assert sum(s.startswith("[STEER: RESUME]") for s in d.steers) == 1


def test_restart_skips_finished_strategies_and_resumes_the_current_one(crepo, monkeypatch):
    _gitenv(monkeypatch)
    (crepo / "runs").mkdir(exist_ok=True)
    (crepo / "runs/conductor_done.json").write_text('{"date": "2026-12-15", "root": "main", "done": {"s1-skills": "NEXT"}}')
    d = FakeDriver(["complete"])
    cond, _ = make(crepo, d, plan=C.Plan(order=["s1-skills", "s2-verifier"], model="m", sec_per_episode=60,
                                         poll_s=0, astra_ok=True))
    (crepo / "runs/conductor_state.json").write_text(json.dumps(
        {"date": "2026-12-15", "strategy": "s2-verifier", "started_at": DAY.isoformat(), "deadline_at": (DAY + timedelta(minutes=35)).isoformat(),
         "ledger_lines_before": 0}))
    assert cond.run_all() == "DONE"
    assert json.loads((crepo / "runs/conductor_done.json").read_text())["done"]["s2-verifier"] == "NEXT"
    assert "s2-verifier" in d.goal                     # resumed without entry check or a new branch


# ---------- re-review fixes ----------

def test_s5_preflight_reads_its_toml_from_the_strategy_branch(crepo, monkeypatch, cfg):
    _gitenv(monkeypatch)
    assert C.h1_preflight(crepo, cfg)[0] is False                    # no branch: a clear reason, not a crash
    git(crepo, "checkout", "-q", "-b", "strategy/s5-h1-planb")
    (crepo / "strategies/s5-h1-planb").mkdir(parents=True)
    (crepo / "strategies/s5-h1-planb/strategy.toml").write_text('path = "server"\npolicy = "policy.h1.main:Policy"\n')
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "s5"); git(crepo, "checkout", "-q", "main")
    ok, why = C.h1_preflight(crepo, cfg)                              # fake docker exits 0
    assert ok, why
    log = (cfg.repo.parent / "docker.log").read_text() if (cfg.repo.parent / "docker.log").exists() else ""
    assert "--prepare_only" in log and "h1" in log


def test_another_days_conductor_files_are_ignored(crepo, monkeypatch):
    _gitenv(monkeypatch)
    (crepo / "runs").mkdir(exist_ok=True)
    (crepo / "runs/conductor_done.json").write_text('{"date": "2026-12-14", "root": "x", "done": {"s1-skills": "NEXT"}}')
    (crepo / "runs/conductor_state.json").write_text(json.dumps(
        {"date": "2026-12-14", "strategy": "s1-skills", "started_at": "2026-12-14T09:00:00",
         "deadline_at": "2026-12-14T09:45:00", "ledger_lines_before": 0}))
    d = FakeDriver(["complete"])
    cond, _ = make(crepo, d)
    assert cond.run_all() == "DONE" and d.goal and "s1-skills" in d.goal   # ran today, not skipped or resumed


def test_restart_reloads_finished_handoffs_for_l2_env_routing(crepo, monkeypatch):
    _gitenv(monkeypatch)
    git(crepo, "checkout", "-q", "-b", "strategy/s1-skills")
    (crepo / "strategies/s1-skills").mkdir(parents=True)
    (crepo / "strategies/s1-skills/HANDOFF.md").write_text("```yaml\nstrategy: s1-skills\noutcome: BLOCKED\nblocker: l2_env\n```\n")
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "h"); git(crepo, "checkout", "-q", "main")
    (crepo / "runs").mkdir(exist_ok=True)
    (crepo / "runs/conductor_done.json").write_text('{"date": "2026-12-15", "root": "main", "done": {"s1-skills": "ROUTE_BLOCKED"}}')
    cond, _ = make(crepo, FakeDriver([]))
    assert cond.handoffs["s1-skills"]["blocker"] == "l2_env"


def test_prepare_branch_keeps_harness_hotfix_and_earlier_handoffs(crepo, monkeypatch):
    _gitenv(monkeypatch)
    git(crepo, "checkout", "-q", "-b", "strategy/s1-skills")
    (crepo / "policy/p.py").write_text("S1\n")
    (crepo / "strategies/s1-skills").mkdir(parents=True)
    (crepo / "strategies/s1-skills/HANDOFF.md").write_text("```yaml\nstrategy: s1-skills\noutcome: STALLED\n```\n")
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "s1"); git(crepo, "tag", "best/s1-skills")
    git(crepo, "checkout", "-q", "main")
    (crepo / "harness/run.py").write_text("# hotfix\n")
    git(crepo, "commit", "-qam", "hotfix on main")
    git(crepo, "checkout", "-q", "strategy/s1-skills")
    (crepo / "prompts/x.md").write_text("uncommitted harness edit\n")
    note = C.prepare_branch(crepo, "s2-verifier", "best/s1-skills", root_ref="main", known=("s1-skills",))
    assert (crepo / "harness/run.py").read_text() == "# hotfix\n" and (crepo / "policy/p.py").read_text() == "S1\n"
    assert (crepo / "strategies/s1-skills/HANDOFF.md").is_file() and "stashed" in note
    assert "uncommitted harness edit" in git(crepo, "stash", "show", "-p")


def test_stop_eval_survives_a_run_that_ends_on_its_own_and_kills_in_container(tmp_path):
    (tmp_path / "runs").mkdir()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    (tmp_path / "runs/active_eval.json").write_text(json.dumps({"pid": proc.pid, "run_id": "R1", "strategy": "s"}))
    killed = []
    assert C.stop_eval(tmp_path, killed.append, wait_s=5, sleep=lambda _: proc.poll()) == "R1"
    proc.wait(timeout=5)
    assert killed == ["R1"] and not (tmp_path / "runs/active_eval.json").exists()
    (tmp_path / "runs/active_eval.json").write_text(json.dumps({"pid": 999999, "run_id": "R2", "strategy": "s"}))
    assert C.stop_eval(tmp_path, killed.append) == "R2" and killed[-1] == "R2"   # host pid gone: still killed inside


def test_resume_reattaches_to_a_live_session(tmp_path):
    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 0 if "has-session" in argv else 1)
    d = C.TmuxGoalDriver(tmp_path, "m", run=run, store=type("S", (), {"latest_since": lambda self, ms: None})())
    assert d.reattach("s1-skills", "goal", 123) and d.session == "dexbench-s1-skills" and d.started_ms == 123
    assert not d.reattach("s1-skills", "goal", 0)


def test_steer_best_ignores_a_later_invalid_dev():
    good = rec("s2-verifier", "dev", 5, run_id="g")
    bad = dict(rec("s2-verifier", "dev", 4, run_id="b"), status="timeout")
    values = {"B": 3, "target": 6, "baseline_ref": "x", "policy_path": "A", "astra_model": "m",
              "deadline_kst": "12:00", "freeze_at_kst": "14:00", "blocker_evidence": "x"}
    vals = C.steer_values(values, "s2-verifier", [good, bad], C.Action("STEER"), DAY, DAY, DAY, 0, (0, 0), "none")
    assert vals["best_successes"] == 5 and vals["delta"] == "-1"


# ---------- Gemini re-review fixes ----------

def _resume_state(crepo, **extra):
    (crepo / "runs").mkdir(exist_ok=True)
    (crepo / "runs/conductor_state.json").write_text(json.dumps(
        {"date": "2026-12-15", "strategy": "s1-skills", "started_at": DAY.isoformat(),
         "deadline_at": (DAY + timedelta(minutes=45)).isoformat(), "ledger_lines_before": 0,
         "sent": ["s1-skills:handoff"], **extra}))


class ReattachDriver(FakeDriver):
    def reattach(self, strategy, goal, started_ms):
        return True


def test_restart_into_a_new_session_resends_steers_and_kills_an_orphan_benchmark(crepo, monkeypatch):
    _gitenv(monkeypatch)
    _resume_state(crepo)
    (crepo / "runs/active_eval.json").write_text(json.dumps({"pid": 999999, "run_id": "R9", "strategy": "s1-skills"}))
    stopped = []
    d = FakeDriver(["active", "complete"])
    t = [DAY + timedelta(minutes=50)]   # past the box: a handoff is due
    cond = C.Conductor(crepo, C.Plan(order=["s1-skills"], model="m", sec_per_episode=60, poll_s=0, astra_ok=True),
                       lambda: d, now=lambda: t[0], sleep=lambda _: t.__setitem__(0, t[0] + timedelta(minutes=1)),
                       evaluating=lambda s: False, stop=lambda: stopped.append(1) or "R9")
    cond.run_strategy("s1-skills")
    assert stopped and d.goal                                         # the orphan was stopped before the goal
    assert any(s.startswith("[STEER: HANDOFF") for s in d.steers)    # the new session gets the handoff steer


def test_reattach_keeps_the_handoff_clock(crepo, monkeypatch):
    _gitenv(monkeypatch)
    _resume_state(crepo, handoff_at=(DAY + timedelta(minutes=46)).isoformat())
    d = ReattachDriver([])
    t = [DAY + timedelta(minutes=50)]
    cond = C.Conductor(crepo, C.Plan(order=["s1-skills"], model="m", sec_per_episode=60, poll_s=0, astra_ok=True),
                       lambda: d, now=lambda: t[0], sleep=lambda _: t.__setitem__(0, t[0] + timedelta(minutes=1)),
                       evaluating=lambda s: False, stop=lambda: None)
    assert cond.run_strategy("s1-skills") == "NEXT" and d.steers == [] and d.goal is None   # timed out, no resend


def test_halt_and_skipped_are_not_recorded_as_done(crepo, monkeypatch):
    _gitenv(monkeypatch)
    d = FakeDriver(["usage_limited"])
    cond, _ = make(crepo, d, plan=C.Plan(order=["s1-skills", "s2-verifier"], model="m", sec_per_episode=60,
                                         poll_s=0, astra_ok=True))
    assert cond.run_all() == "HALT"
    assert "s1-skills" not in json.loads((crepo / "runs/conductor_done.json").read_text())["done"]


def test_prepare_branch_drops_staged_agent_files_and_a_fresh_lock(crepo, monkeypatch):
    _gitenv(monkeypatch)
    (crepo / "tests/policy").mkdir(parents=True, exist_ok=True)
    (crepo / "tests/policy/test_new.py").write_text("x\n")          # untracked dir the agent made
    (crepo / "policy/new.py").write_text("staged\n")
    git(crepo, "add", "policy/new.py")
    (crepo / ".git/index.lock").write_text("")                        # fresh: a git killed with the session
    note = C.prepare_branch(crepo, "s1-skills", "main", root_ref="main", lock_wait_s=0)
    assert "stashed" not in note and "index.lock" in note
    assert not (crepo / "policy/new.py").exists() and not (crepo / "tests/policy/test_new.py").exists()
    assert git(crepo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "strategy/s1-skills"


def test_s5_preflight_follows_the_gate_path_and_stages_code_for_path_a(crepo, monkeypatch, cfg):
    _gitenv(monkeypatch)
    git(crepo, "checkout", "-q", "-b", "strategy/s5-h1-planb")
    (crepo / "strategies/s5-h1-planb").mkdir(parents=True)
    (crepo / "strategies/s5-h1-planb/strategy.toml").write_text('path = "server"\npolicy = "policy.h1.main:Policy"\n')
    git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", "s5"); git(crepo, "checkout", "-q", "main")
    sha = git(crepo, "rev-parse", "strategy/s5-h1-planb").strip()
    ok, why = C.h1_preflight(crepo, cfg, "A")
    assert ok, why
    assert (cfg.host_out_root / "code" / sha / "policy").is_dir()
    assert "PYTHONPATH" in (cfg.repo.parent / "docker.log").read_text()


def test_rehearsal_s1_to_s4_carries_policy_and_handoffs(crepo, monkeypatch):
    """A fake Codex per strategy: commits a policy file, records one valid dev, tags best/<s>, completes."""
    _gitenv(monkeypatch)
    scores = {"s1-skills": 4, "s2-verifier": 6, "s3-astra-recovery": 7, "s4-perception": 8}

    def dev_rows(strategy, n):  # grasp misses for S2's entry, position misses (S4's entry) in S3's run
        ft = "place_off_conveyor" if strategy == "s3-astra-recovery" else "grasp_miss"
        stage = "PLACE" if ft == "place_off_conveyor" else "GRASP"
        return [{"success": i < n, "failure_type": None if i < n else ft, "stage": "SETTLE" if i < n else stage,
                 "run": "train_0", "index": i} for i in range(10)]

    class Agent(FakeDriver):
        def start(self, strategy, goal_line):
            self.goal, self.strategy, self.polls = goal_line, strategy, 0
            assert git(crepo, "rev-parse", "--abbrev-ref", "HEAD") == f"strategy/{strategy}"
            (crepo / "policy" / f"{strategy}.py").write_text("x\n")
            (crepo / "strategies" / strategy).mkdir(parents=True, exist_ok=True)
            (crepo / "strategies" / strategy / "HANDOFF.md").write_text(
                f"```yaml\nstrategy: {strategy}\noutcome: TARGET_MET\nbest_ref: best/{strategy}\n```\n")
            from harness.guard import append_ledger
            append_ledger(crepo, crepo / "results/dev.jsonl", json.dumps(
                rec(strategy, "dev", scores[strategy], rows=dev_rows(strategy, scores[strategy]), run_id=f"{strategy}-dev")))
            git(crepo, "add", "-A"); git(crepo, "commit", "-q", "-m", f"{strategy} work")   # a careless agent: results/ too
            git(crepo, "tag", f"best/{strategy}")

        def status(self):
            return "complete"

    plan = C.Plan(order=["s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception", "s5-h1-planb"],
                  model="m", sec_per_episode=60, poll_s=0, astra_ok=True, policy_path="A")
    cond, _ = make(crepo, Agent([]), plan=plan)
    assert cond.run_all() == "DONE"
    done = json.loads((crepo / "runs/conductor_done.json").read_text())["done"]
    assert done == {s: "NEXT" for s in scores}                      # S5 skipped (no infra loss), not recorded
    for s in scores:                                                 # each branch started from the previous best
        assert git(crepo, "rev-parse", f"start/{s}") in git(crepo, "rev-list", f"strategy/{s}")
    tree = git(crepo, "ls-tree", "-r", "--name-only", "start/s4-perception")
    assert all(f"policy/{s}.py" in tree for s in ("s1-skills", "s2-verifier", "s3-astra-recovery"))
    assert all(f"strategies/{s}/HANDOFF.md" in tree for s in ("s1-skills", "s2-verifier", "s3-astra-recovery"))


def test_rehearsal_l2_env_blocker_routes_to_s5(crepo, monkeypatch):
    _gitenv(monkeypatch)

    class Agent(FakeDriver):
        def start(self, strategy, goal_line):
            self.goal, self.strategy = goal_line, strategy
            if strategy == "s1-skills":
                from harness.guard import append_ledger
                lost = [{"success": None, "run": "train_0", "index": i} for i in range(5)]
                append_ledger(crepo, crepo / "results/dev.jsonl", json.dumps(
                    dict(rec(strategy, "smoke", 0, rows=lost, status="infra_fail", run_id="lost"), completed=0)))
                (crepo / "strategies/s1-skills").mkdir(parents=True, exist_ok=True)
                (crepo / "strategies/s1-skills/HANDOFF.md").write_text(
                    "```yaml\nstrategy: s1-skills\noutcome: BLOCKED\nblocker: l2_env\n```\n")
            self.started = getattr(self, "started", []) + [strategy]

        def status(self):
            return "blocked" if self.strategy == "s1-skills" else "complete"

    d = Agent([])
    plan = C.Plan(order=list(C.ORDER) if hasattr(C, "ORDER") else
                  ["s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception", "s5-h1-planb"],
                  model="m", sec_per_episode=60, poll_s=0, astra_ok=True, policy_path="A")
    t = [DAY]
    cond = C.Conductor(crepo, plan, lambda: d, now=lambda: t[0],
                       sleep=lambda _: t.__setitem__(0, t[0] + timedelta(minutes=1)), evaluating=lambda s: False,
                       preflight=lambda s: (True, "ok"))
    cond.run_all()
    assert [s for s in d.started if s != "s6-official-astra-diag"] == ["s1-skills", "s5-h1-planb"]
    assert "l2_env" in d.goal                                         # S5's goal carries the blocker evidence


def test_rehearsal_freeze_ends_the_day(crepo, monkeypatch):
    _gitenv(monkeypatch)

    class Agent(FakeDriver):
        def status(self):
            return "complete" if any(s.startswith("[STEER: FREEZE") for s in self.steers) else "active"

    d = Agent([])
    plan = C.Plan(order=["s1-skills", "s2-verifier"], model="m", sec_per_episode=60, poll_s=0, astra_ok=False)
    t = [DAY.replace(hour=13, minute=30)]                              # S1's box runs into the 14:00 freeze
    cond = C.Conductor(crepo, plan, lambda: d, now=lambda: t[0],
                       sleep=lambda _: t.__setitem__(0, t[0] + timedelta(minutes=1)), evaluating=lambda s: True,
                       stop=lambda: None)                              # busy with a run the whole time
    assert cond.run_all() == "FREEZE"
    assert json.loads((crepo / "runs/conductor_done.json").read_text())["done"] == {"s1-skills": "FREEZE"}


def test_infra_rows_ignore_site_check_runs():
    lost = [{"success": None, "run": "train_0", "index": i} for i in range(3)]
    site = dict(rec("s0-smoke", "smoke", 0, rows=lost, status="infra_fail"))
    ours = dict(rec("s1-skills", "smoke", 0, rows=lost[:1], status="infra_fail"))
    assert C.infra_rows([site]) == 0 and C.infra_rows([site, ours]) == 1


def test_grasp_ok_seen_trusts_the_benchmark_over_the_trace():
    from harness.conductor import grasp_ok_seen
    claims = {"strategy": "s1-skills", "rows": [{"success": False, "stage": "TRANSFER", "bench_stage": "NONE"}]}
    lifted = {"strategy": "s1-skills", "rows": [{"success": False, "stage": "GRASP", "bench_stage": "LIFTED"}]}
    old = {"strategy": "s1-skills", "rows": [{"success": False, "stage": "EXTRACT"}]}
    assert not grasp_ok_seen([claims], ["s1-skills"])
    assert grasp_ok_seen([lifted], ["s1-skills"])
    assert grasp_ok_seen([old], ["s1-skills"])


def test_bench_summary_counts_benchmark_records_only():
    rec = {"rows": [{"success": False, "bench_stage": "LIFTED", "terminated_by": "object_dropped"},
                    {"success": False, "bench_stage": "LIFTED", "terminated_by": "object_dropped"},
                    {"success": False, "stage": "GRASP"}, {"success": True, "bench_stage": "PLACED"}]}
    assert C.bench_summary(rec) == "LIFTED/object_dropped 2"
    assert C.bench_summary({"rows": [{"success": False, "stage": "GRASP"}]}) == "none"


def test_l2_env_claim_needs_an_infra_fail_row_in_the_ledger():
    """An agent's ``blocker: l2_env`` alone (a rehearsal agent wrote it after one ok smoke) must not skip S2–S4."""
    freeze = DAY.replace(hour=14, minute=0)
    claim = {"s1-skills": {"blocker": "l2_env"}}
    grasped = rec("s1-skills", "smoke", 0, rows=[{"success": False, "bench_stage": "LIFTED"}] * 2)
    lost = rec("s1-skills", "smoke", 0, status="infra_fail", rows=[{"run": "train_0", "index": 10, "success": None}])
    assert C.entry_check("s3-astra-recovery", [grasped], claim, DAY, freeze, 60, True)[0]
    assert not C.entry_check("s5-h1-planb", [grasped], claim, DAY, freeze, 60, True)[0]
    ok, why = C.entry_check("s3-astra-recovery", [grasped, lost], claim, DAY, freeze, 60, True)
    assert not ok and "l2 environment" in why
    assert C.entry_check("s5-h1-planb", [grasped, lost], claim, DAY, freeze, 60, True)[0]


def test_exec_driver_reports_a_codex_usage_limit_not_blocked(tmp_path):
    """A rehearsal hit the Codex usage limit; the exec driver said 'blocked' and the conductor burned S1, S2, S5
    in three minutes. The limit must read as usage_limited (the conductor HALTs and a restart resumes)."""
    class P:
        def __init__(self, argv, **kw):
            pass

        def poll(self):
            return 1

    d = C.ExecResumeDriver(tmp_path, "m", popen=P)
    d.start("s1-skills", "goal")
    (tmp_path / "runs/codex_s1-skills_0.log").write_text(
        "session id: 0199a7a0-1111-2222-3333-444455556666\nERROR: You’ve " + C.USAGE_LIMIT + ". Upgrade to Pro "
        "... or try again at 4:17 PM.\n")
    assert d.status() == "usage_limited"
    assert C.decide(C.Ctx(now=DAY, strategy="s1-skills", goal_status="usage_limited", records=[], B=None, target=4,
                          box_end=DAY + timedelta(hours=1), freeze_at=DAY + timedelta(hours=3),
                          hard_stop=DAY + timedelta(hours=4), astra_committed_usd=0, idle_min=0,
                          evaluating=False)).kind == "HALT"


def test_tmux_driver_reads_a_usage_limit_off_the_screen(monkeypatch, tmp_path):
    """Whether the TUI marks the goal row on a usage limit is unverified, so the screen decides too."""
    monkeypatch.setenv("CONDUCTOR_TUI_WAIT_S", "0")
    screen = [""]

    class Store:
        def latest_since(self, ms):
            return ("thread-1", "active")

    def run(argv, **kw):
        out = screen[0] if "capture-pane" in argv else ""
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    d = C.TmuxGoalDriver(tmp_path, "m", store=Store(), run=run, log=lambda m: None)
    d.start("s1-skills", "goal")
    assert d.status() == "active"
    screen[0] = "■ You’ve " + C.USAGE_LIMIT + ". Upgrade to Pro ... try again at 4:17 PM."
    assert d.status() == "usage_limited"


def test_blocker_evidence_names_real_blockers_and_the_ledger():
    lost = rec("s1-skills", "smoke", 0, status="infra_fail",
               rows=[{"run": "train_0", "index": 10, "success": None}, {"run": "train_1", "index": 10, "success": None}])
    text = C.blocker_evidence({"s1-skills": {"blocker": None}, "s2-verifier": {"blocker": "l2_env"}}, [lost])
    assert "s1-skills" not in text and "s2-verifier: l2_env" in text and "infra_fail" in text and "2" in text
    assert "null" not in C.blocker_evidence({"s1-skills": {"blocker": None}}, [lost])


def test_drivers_pass_the_plans_reasoning_effort_only_when_set(monkeypatch, tmp_path):
    monkeypatch.setenv("CONDUCTOR_TUI_WAIT_S", "0")
    calls, started = [], []

    def run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    class P:
        def __init__(self, argv, **kw):
            started.append(argv)

        def poll(self):
            return None

    C.TmuxGoalDriver(tmp_path, "m", store=None, run=run, log=lambda m: None, effort="high").start("s1-skills", "g")
    new = next(c for c in calls if "new-session" in c)[-1]
    assert "-c model_reasoning_effort=high" in new
    C.ExecResumeDriver(tmp_path, "m", popen=P, effort="high").start("s1-skills", "g")
    C.ExecResumeDriver(tmp_path, "m", popen=P).start("s1-skills", "g")
    assert "model_reasoning_effort=high" in started[0] and not any("model_reasoning_effort" in a for a in started[1])
    assert C.Plan(order=[], model="m").effort is None


# ---------- unattended-readiness review (Gemini, 2026-12-14), each checked against the code ----------

def test_exec_driver_treats_freeze_now_as_urgent(tmp_path):
    class P:
        def __init__(self, argv, **kw):
            self.terminated = False

        def poll(self):
            return None if not self.terminated else 0

        def terminate(self):
            self.terminated = True

    d = C.ExecResumeDriver(tmp_path, "m", popen=P)
    d.start("s1-skills", "g")
    freeze = (Path(__file__).parents[1] / "prompts/steers/freeze.md").read_text().split()[0:2]
    d.steer(" ".join(freeze) + " now")
    assert d.proc.terminated


def test_repeated_failure_ignores_unknown_and_does_not_tell_the_agent_to_quit():
    def ctx(records):
        return C.Ctx(now=DAY, strategy="s1-skills", goal_status="active", records=records, B=None, target=4,
                     box_end=DAY + timedelta(hours=1), freeze_at=DAY + timedelta(hours=3),
                     hard_stop=DAY + timedelta(hours=4), astra_committed_usd=0, idle_min=0, evaluating=True)
    unknown = [{"success": False, "failure_type": None}] * 2
    a, b = rec("s1-skills", "smoke", 0, rows=unknown, run_id="a"), rec("s1-skills", "smoke", 0, rows=unknown, run_id="b")
    assert C.decide(ctx([a, b])).kind == "WAIT"
    slip = [{"success": False, "failure_type": "grasp_slip"}] * 2
    a, b = rec("s1-skills", "smoke", 0, rows=slip, run_id="a"), rec("s1-skills", "smoke", 0, rows=slip, run_id="b")
    assert C.decide(ctx([a, b])).steer == "repeated_failure"
    text = (Path(__file__).parents[1] / "prompts/steers/repeated_failure.md").read_text()
    assert "STALLED" not in text


def test_idle_watches_policy_tests_too(crepo):
    cond, t = make(crepo, FakeDriver([]))
    cond.activity = DAY - timedelta(hours=1)
    (crepo / "tests/policy").mkdir(parents=True, exist_ok=True)
    f = crepo / "tests/policy/test_new.py"
    f.write_text("x\n")
    os.utime(f, (DAY.timestamp(), DAY.timestamp()))
    assert cond._idle_min("s1-skills") < 1


def test_astra_and_h1_strategies_get_slower_episode_estimates():
    assert C.sec_ep_for("s4-perception", 100) == 150        # S4 inherits S3's code with the astra flag on
    assert C.sec_ep_for("s5-h1-planb", 100) == pytest.approx(220)         # h1's cap is 55 s against l2's 25 s
    assert C.sec_ep_for("s2-verifier", 100) == 100


def test_s2_entry_counts_grasp_failures_from_the_benchmark():
    """S1 has no verifier, so its trace says unknown; the benchmark shows where the box stopped."""
    freeze = DAY.replace(hour=14, minute=0)
    rows = [{"success": True, "bench_stage": "PLACED"}] * 3 + \
        [{"success": False, "bench_stage": "LIFTED", "failure_type": None}] * 4 + \
        [{"success": False, "bench_stage": "OVER_CONVEYOR", "failure_type": None}] * 3
    assert C.entry_check("s2-verifier", [rec("s1-skills", "dev", 3, rows=rows)], {}, DAY, freeze, 60, False)[0]
    placed_wrong = [{"success": True, "bench_stage": "PLACED"}] * 3 + \
        [{"success": False, "bench_stage": "OVER_CONVEYOR", "failure_type": "grasp_miss"}] * 7
    ok, why = C.entry_check("s2-verifier", [rec("s1-skills", "dev", 3, rows=placed_wrong)], {}, DAY, freeze, 60, False)
    assert not ok and "grasp" in why


def test_fallback_base_is_the_latest_ok_run_when_no_dev_was_valid():
    smoke = dict(rec("s1-skills", "smoke", 0), git_sha="aaa", run_id="s1")
    later = dict(rec("s1-skills", "smoke", 1), git_sha="bbb", run_id="s2")
    lost = dict(rec("s1-skills", "smoke", 0, status="infra_fail"), git_sha="ccc", run_id="s3")
    other = dict(rec("s3-astra-recovery", "smoke", 0), git_sha="ddd", run_id="s4")
    assert C.fallback_base([smoke, later, lost, other], ["s1-skills"]) == "bbb"
    assert C.fallback_base([lost], ["s1-skills"]) is None


def test_the_usage_limit_phrase_appears_nowhere_in_the_repo():
    """An agent that prints a file must not put the phrase in the exec log or on the TUI screen."""
    root = Path(__file__).parents[1]
    hits = subprocess.run(["git", "-C", str(root), "grep", "--untracked", "-l", "-i", C.USAGE_LIMIT],
                          capture_output=True, text=True)
    assert hits.returncode == 1 and hits.stdout == ""          # 1 = no match (128 would be a git failure)


def test_infra_rows_forget_a_crash_once_a_later_run_is_ok():
    lost = rec("s1-skills", "smoke", 0, status="infra_fail", rows=[{"run": "train_0", "index": 10, "success": None},
                                                                  {"run": "train_1", "index": 10, "success": None}])
    ok = rec("s1-skills", "smoke", 0)
    assert C.infra_rows([lost, ok]) == 0 and C.infra_rows([ok, lost]) == 2
    claim = {"s1-skills": {"blocker": "l2_env"}}
    assert not C.l2_env_broken([lost, ok], claim)


def test_blocker_evidence_skips_yaml_null_strings():
    text = C.blocker_evidence({"s1-skills": {"blocker": "null"}, "s2-verifier": {"blocker": "UNKNOWN"}}, [])
    assert "s1-skills" not in text and "s2-verifier" not in text


def test_repeated_failure_compares_only_runs_over_the_same_rows():
    dev = rec("s2-verifier", "dev", 3, run_id="d")
    smoke = rec("s2-verifier", "smoke", 0, run_id="s")
    assert C.decide(ctx(records=[dev, smoke], sent={"s2-verifier:dev:d"})).kind == "WAIT"


def test_dev_result_reports_the_dev_run_even_after_a_smoke():
    dev = rec("s2-verifier", "dev", 3, run_id="d")
    smoke = rec("s2-verifier", "smoke", 1, run_id="s")
    values = {"B": 4, "target": 5}
    vals = C.steer_values(values, "s2-verifier", [dev, smoke], C.Action("STEER", "dev result", "dev_result",
                          "s2-verifier:dev:d"), DAY, DAY, DAY, 0, (0, 0), "none")
    assert vals["run_id"] == "d" and vals["planned"] == 10 and vals["successes"] == 3
    text = (Path(__file__).parents[1] / "prompts/steers/dev_result.md").read_text()
    assert "전략 경과 {{elapsed_min}}분" in text


def test_s4_entry_reads_the_policy_it_would_inherit_not_the_latest_dev():
    freeze = DAY.replace(hour=14, minute=0)
    pos_rows = [{"success": True}] * 5 + [{"success": False, "failure_type": "approach_miss"}] * 3 + [
        {"success": False, "failure_type": "grasp_slip"}] * 2
    best = rec("s2-verifier", "dev", 5, rows=pos_rows, run_id="best")
    worse = rec("s3-astra-recovery", "dev", 2, rows=[{"success": True}] * 2 + [
        {"success": False, "failure_type": "transfer_drop"}] * 8, run_id="worse")
    assert C.entry_check("s4-perception", [best, worse], {}, DAY, freeze, 60, True)[0]
    assert not C.entry_check("s4-perception", [worse, rec("s2-verifier", "dev", 6, rows=[{"success": True}] * 6 + [
        {"success": False, "failure_type": "transfer_drop"}] * 4)], {}, DAY, freeze, 60, True)[0]
