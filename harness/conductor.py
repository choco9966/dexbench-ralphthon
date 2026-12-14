"""Run the strategies one after another, each as a Codex ``/goal``, and move on by the rules in
``prompts/STRATEGY_TRANSITION.md``.

    uv run python -m harness.conductor --plan conductor.toml

The conductor never edits policy code. Per strategy it checks out ``strategy/<id>``, merges in the baseline's
code, tags ``start/<id>``, renders ``prompts/goals/<id>.md`` and sends it as one ``/goal`` line; then it polls the
goal status, the ledger and the clock, sends steers once each, and hands off.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

ORDER = ["s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception", "s5-h1-planb"]
CAPS = {"s1-skills": (5, 2), "s2-verifier": (3, 2), "s3-astra-recovery": (5, 3), "s4-perception": (2, 2),
        "s5-h1-planb": (2, 1)}
BOX_MIN = {"s1-skills": 45, "s2-verifier": 35, "s3-astra-recovery": 70, "s4-perception": 30, "s5-h1-planb": 40}
INHERITS = {"s2-verifier": ["s1-skills"], "s3-astra-recovery": ["s1-skills", "s2-verifier"],
            "s4-perception": ["s1-skills", "s2-verifier", "s3-astra-recovery"]}
POSITION_FAILURES = ("approach_miss", "grasp_miss", "place_off_conveyor")
GRASP_FAILURES = ("grasp_miss", "grasp_slip", "lift_fail")
FINAL_EVAL_END = (15, 5)
HARD_STOP = (14, 30)
LATEST_FREEZE = (14, 0)
FORBIDDEN = ("완벽하게 해결할 때까지", "모든 가능성", "될 때까지 계속", "가능한 모든 방법", "충분히 개선되면", "적절한 수준")


# ---------- text ----------

def render(template: str, values: dict) -> str:
    def sub(m: re.Match) -> str:
        return str(values[m.group(1)])
    return re.sub(r"\{\{(\w+)\}\}", sub, template)


def one_line(text: str) -> str:
    return " ".join(text.split())


# ---------- numbers ----------

def target_for(strategy: str, B: int | None) -> int:
    b = B or 0
    return {"s1-skills": 4,
            "s2-verifier": min(10, max(3, b + 1, min(8, b + 2))),
            "s3-astra-recovery": min(10, max(4, b + 1, min(9, b + 2))),
            "s4-perception": min(10, b + 2),
            "s5-h1-planb": 3}[strategy]


def sec_ep_for(strategy: str, sec_ep: float) -> float:
    return sec_ep * 1.5 if strategy == "s3-astra-recovery" else sec_ep


def run_minutes(rows: int, sec_ep: float) -> float:
    return rows * sec_ep * 1.2 / 60 + 2


def time_box(strategy: str, sec_ep: float) -> timedelta:
    s = sec_ep_for(strategy, sec_ep)
    return timedelta(minutes=max(BOX_MIN[strategy], 15 + 2 * run_minutes(2, s) + run_minutes(10, s)))


def at(day: datetime, hm: tuple[int, int]) -> datetime:
    return day.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)


def freeze_at(day: datetime, sec_ep: float, final_rows: int = 20) -> datetime:
    latest = at(day, LATEST_FREEZE)
    by_eval = at(day, FINAL_EVAL_END) - timedelta(seconds=final_rows * sec_ep * 1.2) - timedelta(minutes=10)
    return min(latest, by_eval)


# ---------- ledger ----------

def read_records(repo: Path) -> list[dict]:
    path = repo / "results" / "dev.jsonl"
    out = []
    for line in path.read_text().splitlines() if path.is_file() else []:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def valid_dev(rec: dict) -> bool:
    return rec.get("tier") == "dev" and rec.get("planned") == 10 and rec.get("completed") == 10 \
        and rec.get("status") == "ok"


def best_of(records: list[dict], strategies: list[str]) -> tuple[int | None, str | None]:
    best: tuple[int | None, str | None] = (None, None)
    for rec in records:
        if rec.get("strategy") in strategies and valid_dev(rec) and rec.get("task", "l2") == "l2":
            if best[0] is None or rec["successes"] > best[0]:
                best = (rec["successes"], rec["strategy"])
    return best


def failure_counts(rec: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rec.get("rows", []):
        if row.get("success") is False:
            ft = row.get("failure_type") or "unknown"
            counts[ft] = counts.get(ft, 0) + 1
    return counts


def most_common_failure(rec: dict) -> str | None:
    counts = failure_counts(rec)
    return max(counts, key=counts.get) if counts else None


def grasp_ok_seen(records: list[dict], strategies: list[str]) -> bool:
    later = ("LIFT_VERIFY", "EXTRACT", "TRANSFER", "LOWER", "SETTLE")
    return any(r.get("strategy") in strategies and (row.get("stage") in later or row.get("success"))
               for r in records for row in r.get("rows", []))


# ---------- decisions ----------

@dataclass
class Ctx:
    now: datetime
    strategy: str
    goal_status: str | None
    records: list[dict]            # this strategy's ledger records since its start
    B: int | None
    target: int
    box_end: datetime
    freeze_at: datetime
    hard_stop: datetime
    astra_committed_usd: float     # settled + reserved
    idle_min: float                # minutes since the last file change or ledger line (while not evaluating)
    evaluating: bool
    sent: set = field(default_factory=set)
    sec_ep: float = 120.0


@dataclass
class Action:
    kind: str          # WAIT, STEER, HANDOFF, NEXT, FREEZE, STOP_ALL, HALT, ROUTE_BLOCKED
    reason: str = ""
    steer: str | None = None   # steer template name
    key: str | None = None     # dedup key


def decide(ctx: Ctx) -> Action:
    if ctx.now >= ctx.hard_stop:
        return Action("STOP_ALL", "hard stop")
    if ctx.now >= ctx.freeze_at:
        return Action("FREEZE", "freeze time", "freeze", f"{ctx.strategy}:freeze")
    if ctx.astra_committed_usd >= 40 and "budget" not in ctx.sent:
        return Action("STEER", "Astra budget at 80%", "budget_warning", "budget")
    status = ctx.goal_status
    if status in ("complete", "blocked"):
        return Action("NEXT" if status == "complete" else "ROUTE_BLOCKED", f"goal {status}")
    if status == "usage_limited":
        return Action("HALT", "Codex usage limit")
    if status == "budget_limited":
        return Action("NEXT", "goal token budget used up")
    devs = [r for r in ctx.records if r.get("tier") == "dev"]
    smokes = [r for r in ctx.records if r.get("tier") == "smoke"]
    last_run = ctx.records[-1]["run_id"] if ctx.records else "none"
    handoff = lambda why: Action("HANDOFF", why, "handoff", f"{ctx.strategy}:handoff")  # noqa: E731
    if any(valid_dev(r) and r["successes"] >= ctx.target for r in devs):
        return handoff("TARGET_MET")
    max_smoke, max_dev = CAPS[ctx.strategy]
    if len(devs) >= max_dev:
        return handoff("EXHAUSTED")
    dev_left = timedelta(minutes=run_minutes(10, sec_ep_for(ctx.strategy, ctx.sec_ep)))
    if len(smokes) >= max_smoke and ctx.now + dev_left > min(ctx.box_end, ctx.freeze_at):
        return handoff("EXHAUSTED")
    if ctx.now >= ctx.box_end:
        return handoff("TIME_LIMIT")
    if len(ctx.records) >= 2:
        a, b = ctx.records[-2], ctx.records[-1]
        ft = most_common_failure(b)
        if ft and ft == most_common_failure(a) and b.get("successes", 0) <= a.get("successes", 0):
            key = f"{ctx.strategy}:repeat:{b['run_id']}"
            if key not in ctx.sent:
                return Action("STEER", f"repeated {ft}", "repeated_failure", key)
    if devs and f"{ctx.strategy}:dev:{devs[-1]['run_id']}" not in ctx.sent:
        return Action("STEER", "dev result", "dev_result", f"{ctx.strategy}:dev:{devs[-1]['run_id']}")
    if not ctx.evaluating:
        if ctx.idle_min >= 15 and f"{ctx.strategy}:progress:{last_run}" in ctx.sent:
            return handoff("IDLE")
        if ctx.idle_min >= 10 and f"{ctx.strategy}:progress:{last_run}" not in ctx.sent:
            return Action("STEER", "idle", "progress_check", f"{ctx.strategy}:progress:{last_run}")
    return Action("WAIT")


def entry_check(strategy: str, records: list[dict], handoffs: dict[str, dict], now: datetime,
                freeze: datetime, sec_ep: float, astra_ok: bool) -> tuple[bool, str]:
    """P6 entry conditions and P5 'enough time for 15 min + one smoke'."""
    need = timedelta(minutes=15 + run_minutes(2, sec_ep_for(strategy, sec_ep)))
    if now + need > freeze:
        return False, "not enough time before freeze"
    if strategy == "s2-verifier":
        if not grasp_ok_seen(records, ["s1-skills"]):
            return False, "S1 never got past GRASP"
        s1_dev = [r for r in records if r.get("strategy") == "s1-skills" and valid_dev(r)]
        if s1_dev:
            counts = failure_counts(s1_dev[-1])
            n = sum(counts.get(f, 0) for f in GRASP_FAILURES)
            if n < 2:
                return False, f"latest S1 dev has {n} grasp-family failures (< 2)"
    if strategy == "s3-astra-recovery":
        if not astra_ok:
            return False, "Astra gate G5 not passed"
        if not grasp_ok_seen(records, ["s1-skills", "s2-verifier"]):
            return False, "no S1/S2 run got past GRASP"
    if strategy in ("s2-verifier", "s3-astra-recovery", "s4-perception"):
        B, _ = best_of(records, INHERITS[strategy])
        if B == 10:
            return False, "baseline already 10/10"
    if strategy == "s4-perception":
        latest = [r for r in records if valid_dev(r)]
        if not latest:
            return False, "no valid dev run"
        counts = failure_counts(latest[-1])
        pos = sum(counts.get(f, 0) for f in POSITION_FAILURES)
        other = max([v for k, v in counts.items() if k not in POSITION_FAILURES] or [0])
        if pos < 3 or pos < other:
            return False, f"position failures {pos} (other max {other})"
    if strategy == "s5-h1-planb":
        blocked = any((h or {}).get("blocker") == "l2_env" for h in handoffs.values())
        infra_runs = sum(1 for r in records if r.get("status") == "infra_fail" and r.get("task", "l2") == "l2")
        if not blocked and infra_runs < 2:
            return False, "l2 environment not shown broken"
    return True, ""


# ---------- Codex ----------

class GoalStore:
    def __init__(self, db: Path = Path.home() / ".codex" / "goals_1.sqlite"):
        self.db = db

    def latest_since(self, since_ms: int) -> tuple[str, str] | None:
        if not self.db.is_file():
            return None
        try:
            with sqlite3.connect(f"file:{self.db}?mode=ro", uri=True) as c:
                row = c.execute("SELECT thread_id, status FROM thread_goals WHERE created_at_ms >= ? "
                                "ORDER BY created_at_ms DESC LIMIT 1", (since_ms,)).fetchone()
        except sqlite3.Error:
            return None
        return (row[0], row[1]) if row else None


class TmuxGoalDriver:
    """Codex's interactive UI in a tmux session; the goal is typed as ``/goal <line>``; steers go through
    ``codex queue`` once the thread is known, else are typed into the session."""

    def __init__(self, repo: Path, model: str, tmux: str = "tmux", codex: str = "codex",
                 store: GoalStore | None = None, run: Callable = subprocess.run):
        self.repo, self.model, self.tmux, self.codex = repo, model, tmux, codex
        self.store, self.run = store or GoalStore(), run
        self.session = self.thread = None
        self.started_ms = 0

    def _tmux(self, *args: str) -> None:
        self.run([*shlex.split(self.tmux), *args], check=False, capture_output=True)

    def start(self, strategy: str, goal_line: str) -> None:
        self.session = f"dexbench-{strategy}"
        self.started_ms = int(time.time() * 1000)
        self._tmux("kill-session", "-t", self.session)
        cmd = shlex.join([*shlex.split(self.codex), "-m", self.model, "-C", str(self.repo), "--no-alt-screen",
                          "--dangerously-bypass-approvals-and-sandbox"])
        self._tmux("new-session", "-d", "-s", self.session, "-x", "250", "-y", "50", cmd)
        time.sleep(float(os.environ.get("CONDUCTOR_TUI_WAIT_S", "8")))
        self._type(f"/goal {goal_line}")

    def _type(self, text: str) -> None:
        self._tmux("send-keys", "-t", self.session, "-l", text)
        self._tmux("send-keys", "-t", self.session, "Enter")

    def status(self) -> str | None:
        found = self.store.latest_since(self.started_ms)
        if found:
            self.thread = found[0]
            return found[1]
        return None

    def steer(self, text: str) -> None:
        if self.thread:
            self.run([*shlex.split(self.codex), "queue", "--thread", self.thread, "--message", text],
                     check=False, capture_output=True)
        else:
            self._type(text)

    def stop(self) -> None:
        if self.session:
            self._tmux("kill-session", "-t", self.session)


class ExecResumeDriver:
    """Fallback: ``codex exec`` with the goal text, then ``codex exec resume --last`` with queued steers until
    HANDOFF.md exists. Status: complete when HANDOFF.md exists, blocked after one resume without it."""

    def __init__(self, repo: Path, model: str, codex: str = "codex", popen: Callable = subprocess.Popen):
        self.repo, self.model, self.codex, self.popen = repo, model, codex, popen
        self.proc = None
        self.pending: list[str] = []
        self.resumes = 0
        self.strategy = ""

    def _exec(self, args: list[str]) -> None:
        log = open(self.repo / "runs" / f"codex_{self.strategy}_{self.resumes}.log", "w")
        self.proc = self.popen([*shlex.split(self.codex), "exec", *args], cwd=self.repo, stdout=log,
                               stderr=subprocess.STDOUT)

    def start(self, strategy: str, goal_line: str) -> None:
        self.strategy = strategy
        (self.repo / "runs").mkdir(exist_ok=True)
        self._exec(["-m", self.model, "-C", str(self.repo), "--dangerously-bypass-approvals-and-sandbox", goal_line])

    def status(self) -> str | None:
        if self.proc is not None and self.proc.poll() is None:
            return "active"
        if (self.repo / "strategies" / self.strategy / "HANDOFF.md").is_file():
            return "complete"
        if self.resumes >= 1 and not self.pending:
            return "blocked"
        self.resumes += 1
        message = " ".join(self.pending) or "목표를 이어서 진행하라. 끝났으면 HANDOFF.md를 써라."
        self.pending = []
        self._exec(["resume", "--last", message])
        return "active"

    def steer(self, text: str) -> None:
        self.pending.append(text)

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()


# ---------- handoff ----------

def read_handoff(repo: Path, strategy: str) -> dict | None:
    path = repo / "strategies" / strategy / "HANDOFF.md"
    if not path.is_file():
        return None
    out = {}
    for line in path.read_text().splitlines():
        m = re.match(r"^([a-z_]+):\s*(.*?)\s*(#.*)?$", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out or None


def minimal_handoff(strategy: str, records: list[dict], reason: str, B: int | None, target: int) -> str:
    devs = [r for r in records if valid_dev(r)]
    best = max(devs, key=lambda r: r["successes"]) if devs else None
    lines = [f"strategy: {strategy}", f"outcome: {reason}", "blocker: null",
             f"baseline_dev_successes: {B if B is not None else 'UNKNOWN'}",
             f"best_ref: {'best/' + strategy if best else 'UNKNOWN'}",
             f"best_run_id: {best['run_id'] if best else 'UNKNOWN'}",
             f"best_dev_successes: {best['successes'] if best else 'UNKNOWN'}",
             f"target_successes: {target}", f"target_met: {bool(best and best['successes'] >= target)}",
             f"smoke_runs: {sum(r.get('tier') == 'smoke' for r in records)}",
             f"dev_runs: {sum(r.get('tier') == 'dev' for r in records)}"]
    return "```yaml\n" + "\n".join(lines) + "\n```\n\n## 세부\nconductor가 장부로 만든 최소 인계(에이전트가 쓰지 않음).\n"


# ---------- the loop ----------

def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True)


def _tag_exists(repo: Path, tag: str) -> bool:
    return _git(repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0


def prepare_branch(repo: Path, strategy: str, baseline_ref: str | None) -> str:
    """Check out ``strategy/<id>`` (created from HEAD if missing), merge the baseline's code, tag ``start/<id>``."""
    branch = f"strategy/{strategy}"
    if _git(repo, "rev-parse", "-q", "--verify", f"refs/heads/{branch}", check=False).returncode == 0:
        _git(repo, "checkout", "-q", branch)
    else:
        _git(repo, "checkout", "-q", "-b", branch)
    note = ""
    if baseline_ref:
        merged = _git(repo, "merge", "-q", "--no-edit", baseline_ref, check=False)
        if merged.returncode != 0:
            _git(repo, "merge", "--abort", check=False)
            note = f"merge of {baseline_ref} failed; started without it"
    _git(repo, "tag", "-f", f"start/{strategy}")
    return note


def _lenient(template: str, values: dict) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values.get(m.group(1), "?")), template)


@dataclass
class Plan:
    order: list[str]
    model: str
    driver: str = "tmux"
    sec_per_episode: float = 120.0
    poll_s: float = 30.0
    astra_ok: bool = False
    policy_path: str = "UNKNOWN"
    astra_model: str = "gpt-6-astra"
    final_rows: int = 20


def load_plan(path: Path) -> Plan:
    conf = tomllib.loads(path.read_text())
    return Plan(**{k: v for k, v in conf.items() if k in Plan.__dataclass_fields__})


class Conductor:
    def __init__(self, repo: Path, plan: Plan, driver_factory: Callable[[], object], *,
                 now: Callable[[], datetime] = datetime.now, sleep: Callable[[float], None] = time.sleep,
                 astra_committed: Callable[[], float] = lambda: 0.0,
                 evaluating: Callable[[str], bool] | None = None):
        self.repo, self.plan, self.driver_factory = repo, plan, driver_factory
        self.now, self.sleep, self.astra_committed = now, sleep, astra_committed
        self.evaluating = evaluating or (lambda s: subprocess.run(
            ["pgrep", "-f", f"harness.run --strategy {s}"], capture_output=True).returncode == 0)
        self.sent: set[str] = set()
        self.handoffs: dict[str, dict] = {}
        day = now()
        self.freeze = freeze_at(day, plan.sec_per_episode, plan.final_rows)
        self.hard_stop = at(day, HARD_STOP)
        self.log_path = repo / "runs" / "conductor.log"

    def log(self, text: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as f:
            f.write(f"{self.now().isoformat(timespec='seconds')} {text}\n")

    def _state(self, **values) -> None:
        (self.repo / "runs").mkdir(exist_ok=True)
        (self.repo / "runs" / "conductor_state.json").write_text(json.dumps(values, ensure_ascii=False, indent=1))

    def _idle_min(self, strategy: str) -> float:
        paths = [self.repo / "policy", self.repo / "strategies" / strategy, self.repo / "results" / "dev.jsonl"]
        latest = 0.0
        for p in paths:
            for f in ([p] if p.is_file() else p.rglob("*") if p.is_dir() else []):
                try:
                    latest = max(latest, f.stat().st_mtime)
                except OSError:
                    pass
        return (self.now().timestamp() - latest) / 60 if latest else 0.0

    def run_all(self) -> str:
        for strategy in self.plan.order:
            outcome = self.run_strategy(strategy)
            self.log(f"{strategy}: {outcome}")
            if outcome in ("STOP_ALL", "FREEZE", "HALT"):
                return outcome
        return "DONE"

    def run_strategy(self, strategy: str) -> str:
        records = read_records(self.repo)
        ok, why = entry_check(strategy, records, self.handoffs, self.now(), self.freeze, self.plan.sec_per_episode,
                              self.plan.astra_ok)
        if not ok:
            self.log(f"{strategy}: SKIPPED ({why})")
            return "SKIPPED"
        B, src = best_of(records, INHERITS.get(strategy, []))
        baseline_ref = f"best/{src}" if src and _tag_exists(self.repo, f"best/{src}") else None
        note = prepare_branch(self.repo, strategy, baseline_ref)
        if note:
            self.log(f"{strategy}: {note}")
        start = self.now()
        box_end = min(start + time_box(strategy, self.plan.sec_per_episode), self.freeze)
        if strategy in ("s1-skills", "s2-verifier"):  # keep S3's share before the freeze
            s3 = time_box("s3-astra-recovery", self.plan.sec_per_episode)
            box_end = min(box_end, self.freeze - s3)
            if box_end <= start:
                box_end = start + timedelta(minutes=15 + run_minutes(2, self.plan.sec_per_episode))
        target = target_for(strategy, B)
        values = {"B": B if B is not None else "UNKNOWN", "target": target,
                  "baseline_ref": baseline_ref or f"start/{strategy}", "policy_path": self.plan.policy_path,
                  "astra_model": self.plan.astra_model, "deadline_kst": box_end.strftime("%H:%M"),
                  "freeze_at_kst": self.freeze.strftime("%H:%M"),
                  "blocker_evidence": "; ".join(f"{k}: {v.get('blocker')}" for k, v in self.handoffs.items()) or "l2 infra_fail"}
        goal = one_line(render((self.repo / "prompts" / "goals" / f"{strategy}.md").read_text(), values))
        self._state(strategy=strategy, deadline_kst=values["deadline_kst"], freeze_at_kst=values["freeze_at_kst"],
                    B=values["B"], target=target, started=start.isoformat(timespec="seconds"))
        before = {r["run_id"] for r in records}
        driver = self.driver_factory()
        driver.start(strategy, goal)
        self.log(f"{strategy}: goal sent (B={values['B']}, target={target}, box until {values['deadline_kst']})")
        handoff_at = None
        while True:
            self.sleep(self.plan.poll_s)
            mine = [r for r in read_records(self.repo) if r["run_id"] not in before and r.get("strategy") == strategy]
            ctx = Ctx(now=self.now(), strategy=strategy, goal_status=driver.status(), records=mine, B=B,
                      target=target, box_end=box_end, freeze_at=self.freeze, hard_stop=self.hard_stop,
                      astra_committed_usd=self.astra_committed(), idle_min=self._idle_min(strategy),
                      evaluating=self.evaluating(strategy), sent=self.sent, sec_ep=self.plan.sec_per_episode)
            action = decide(ctx)
            if action.kind == "WAIT" and handoff_at and self.now() - handoff_at > timedelta(minutes=3):
                action = Action("NEXT", "handoff timeout")
            if action.kind == "STEER" or (action.kind in ("HANDOFF", "FREEZE") and action.key not in self.sent):
                last = mine[-1] if mine else {}
                steer_values = {**values, "strategy": strategy, "run_id": last.get("run_id", "?"),
                                "planned": last.get("planned", "?"), "completed": last.get("completed", "?"),
                                "successes": last.get("successes", "?"), "reason": action.reason,
                                "failure_type": most_common_failure(last) if last else "?",
                                "now_kst": self.now().strftime("%H:%M"),
                                "next_strategy": self._next(strategy)}
                template = (self.repo / "prompts" / "steers" / f"{action.steer}.md").read_text()
                driver.steer(one_line(_lenient(template, steer_values)))
                self.sent.add(action.key)
                self.log(f"{strategy}: steer {action.steer} ({action.reason})")
                if action.kind == "HANDOFF":
                    handoff_at = self.now()
                if action.kind == "FREEZE":
                    handoff_at = handoff_at or self.now()
                continue
            if action.kind in ("HANDOFF", "FREEZE") and handoff_at and \
                    self.now() - handoff_at > timedelta(minutes=5 if action.kind == "FREEZE" else 3):
                action = Action("FREEZE_DONE" if action.kind == "FREEZE" else "NEXT", action.reason)
            if action.kind in ("NEXT", "ROUTE_BLOCKED", "STOP_ALL", "HALT", "FREEZE_DONE"):
                driver.stop()
                if action.kind == "STOP_ALL":
                    subprocess.run(["pkill", "-f", "harness.run --strategy"], capture_output=True)
                if action.kind == "HALT":
                    (self.repo / "runs" / "ALERT").write_text(f"{self.now()} Codex usage limit during {strategy}\n")
                self._finish(strategy, mine, B, target, action.reason)
                return {"FREEZE_DONE": "FREEZE"}.get(action.kind, action.kind)

    def _next(self, strategy: str) -> str:
        i = self.plan.order.index(strategy)
        return self.plan.order[i + 1] if i + 1 < len(self.plan.order) else "none"

    def _finish(self, strategy: str, records: list[dict], B: int | None, target: int, reason: str) -> None:
        handoff = read_handoff(self.repo, strategy)
        if handoff is None:
            path = self.repo / "strategies" / strategy / "HANDOFF.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(minimal_handoff(strategy, records, reason.split()[0].upper(), B, target))
            handoff = read_handoff(self.repo, strategy)
        self.handoffs[strategy] = handoff or {}
        _git(self.repo, "add", "--", f"strategies/{strategy}/", check=False)
        _git(self.repo, "commit", "-q", "--no-verify", "-m", f"handoff {strategy}", check=False)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--repo", type=Path, default=Path.cwd())
    args = p.parse_args(argv)
    plan = load_plan(args.plan)
    from harness.budget import Ledger
    from harness.run import ASTRA_LEDGER, config_from_env
    cfg = config_from_env(args.repo)
    ledger = Ledger(cfg.host_out_root / ASTRA_LEDGER)
    factory = (lambda: TmuxGoalDriver(args.repo, plan.model)) if plan.driver == "tmux" else \
        (lambda: ExecResumeDriver(args.repo, plan.model))
    outcome = Conductor(args.repo, plan, factory, astra_committed=lambda: ledger.spent() + ledger.reserved()).run_all()
    print(outcome)
    return 0


if __name__ == "__main__":
    sys.exit(main())
