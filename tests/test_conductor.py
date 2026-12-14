import json
import shutil
import sqlite3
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
    assert C.decide(ctx(idle_min=16, sent={a.key})).reason == "IDLE"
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
    assert C.entry_check("s5-h1-planb", [], {"s1-skills": {"blocker": "l2_env"}}, DAY, freeze, 60, True)[0]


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

    class Store:
        def latest_since(self, ms):
            return ("thread-1", "active")

    d = C.TmuxGoalDriver(tmp_path, "gpt-6-astra", store=Store(), run=lambda argv, **kw: calls.append(argv))
    d.start("s1-skills", "목표 한 줄")
    assert any("new-session" in c and any("gpt-6-astra" in x for x in c) for c in calls)
    assert ["tmux", "send-keys", "-t", "dexbench-s1-skills", "-l", "/goal 목표 한 줄"] in calls
    d.steer("before thread")  # thread unknown yet -> typed
    assert ["tmux", "send-keys", "-t", "dexbench-s1-skills", "-l", "before thread"] in calls
    assert d.status() == "active"
    d.steer("[STEER: X] hi")
    assert ["codex", "queue", "--thread", "thread-1", "--message", "[STEER: X] hi"] in calls


def test_exec_driver_status_and_resume(tmp_path):
    started = []

    class P:
        def __init__(self, argv, **kw):
            started.append(argv)

        def poll(self):
            return 0

    d = C.ExecResumeDriver(tmp_path, "m", popen=P)
    d.start("s1-skills", "goal text")
    assert started[0][:2] == ["codex", "exec"] and started[0][-1] == "goal text"
    d.steer("[STEER: A]")
    assert d.status() == "active" and started[1][2:4] == ["resume", "--last"] and "[STEER: A]" in started[1][-1]
    assert d.status() == "blocked"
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
