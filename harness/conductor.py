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
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from harness.clock import now_kst

ORDER = ["s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception", "s5-h1-planb"]
CAPS = {"s1-skills": (5, 2), "s2-verifier": (3, 2), "s3-astra-recovery": (5, 3), "s4-perception": (2, 2),
        "s5-h1-planb": (2, 1)}
BOX_MIN = {"s1-skills": 45, "s2-verifier": 35, "s3-astra-recovery": 70, "s4-perception": 30, "s5-h1-planb": 40}
INHERITS = {"s5-h1-planb": ["s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception"],  # code base only
            "s2-verifier": ["s1-skills"], "s3-astra-recovery": ["s1-skills", "s2-verifier"],
            "s4-perception": ["s1-skills", "s2-verifier", "s3-astra-recovery"]}
POSITION_FAILURES = ("approach_miss", "grasp_miss", "place_off_conveyor")
GRASP_FAILURES = ("grasp_miss", "grasp_slip", "lift_fail")
FINAL_EVAL_END = (15, 5)
HARD_STOP = (14, 30)
LATEST_FREEZE = (14, 0)
L2_STRATEGIES = ("s1-skills", "s2-verifier", "s3-astra-recovery", "s4-perception")
OUTCOMES = ("TARGET_MET", "EXHAUSTED", "STALLED", "TIME_LIMIT", "BUDGET_LIMIT", "USAGE_LIMIT", "BLOCKED", "SKIPPED")
USAGE_LIMIT = "hit your " + "usage limit"
"""What Codex prints when the account's usage limit is reached ("You've hit your ...", codex-cli 0.162.0, exec and
TUI; no apostrophe, which varies). Split so the phrase appears nowhere in the repo: an agent printing a file (seen in
the exec log and on the TUI screen) must not trip the check."""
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
    """Seconds per episode for a strategy's estimates: Astra calls slow S3 and S4 (S4 inherits S3's code with the
    astra flag), h1's time limit is 55 s against l2's 25 s."""
    return sec_ep * {"s3-astra-recovery": 1.5, "s4-perception": 1.5, "s5-h1-planb": 2.2}.get(strategy, 1.0)


def run_minutes(rows: int, sec_ep: float) -> float:
    return rows * sec_ep * 1.2 / 60 + 2


def time_box(strategy: str, sec_ep: float) -> timedelta:
    s = sec_ep_for(strategy, sec_ep)
    return timedelta(minutes=max(BOX_MIN[strategy], 15 + 2 * run_minutes(2, s) + run_minutes(10, s)))


def s3_share(sec_ep: float) -> timedelta:
    """What S3 needs before the freeze (15 min + 2 smoke + 1 dev at S3's rate), kept free while S1/S2 run."""
    s = sec_ep_for("s3-astra-recovery", sec_ep)
    return timedelta(minutes=15 + 2 * run_minutes(2, s) + run_minutes(10, s))


def last_end(strategy: str, freeze: datetime, sec_ep: float, astra_ok: bool) -> datetime:
    """The latest a strategy may run to: the freeze, minus S3's share for S1/S2 when S3 can run."""
    if strategy in ("s1-skills", "s2-verifier") and astra_ok:
        return freeze - s3_share(sec_ep)
    return freeze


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


def best_record(records: list[dict], strategies: list[str]) -> dict | None:
    """The first valid l2 dev with the most successes: the run its strategy's best tag points at."""
    best: dict | None = None
    for rec in records:
        if rec.get("strategy") in strategies and valid_dev(rec) and rec.get("task", "l2") == "l2":
            if best is None or rec["successes"] > best["successes"]:
                best = rec
    return best


def best_of(records: list[dict], strategies: list[str]) -> tuple[int | None, str | None]:
    best = best_record(records, strategies)
    return (best["successes"], best["strategy"]) if best else (None, None)


def failure_counts(rec: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rec.get("rows", []):
        if row.get("success") is False:
            ft = row.get("failure_type") or "unknown"
            counts[ft] = counts.get(ft, 0) + 1
    return counts


def grasp_failures(rec: dict) -> int:
    """Failed rows where the grip was the problem: the benchmark saw the box never clear the cage (NONE or LIFTED
    only); rows without a benchmark stage (old runs) count the policy's grasp-family failure types."""
    n = 0
    for row in rec.get("rows", []):
        if row.get("success") is not False:
            continue
        if row.get("bench_stage") is not None:
            n += row["bench_stage"] in ("NONE", "LIFTED")
        else:
            n += (row.get("failure_type") or "unknown") in GRASP_FAILURES
    return n


def fallback_base(records: list[dict], strategies: list[str]) -> str | None:
    """No valid dev to inherit: the code of the latest ok run of ``strategies`` (its commit), not the bare root."""
    runs = [r for r in records if r.get("strategy") in strategies and r.get("status") == "ok" and r.get("git_sha")]
    return runs[-1]["git_sha"] if runs else None


def most_common_failure(rec: dict) -> str | None:
    counts = failure_counts(rec)
    return max(counts, key=counts.get) if counts else None


def grasp_ok_seen(records: list[dict], strategies: list[str]) -> bool:
    """Some run of ``strategies`` got the box moving: the benchmark saw it rise (LIFTED or later) or succeed. Rows
    without a benchmark stage (old runs) fall back to the policy's own trace."""
    later = ("LIFT_VERIFY", "EXTRACT", "TRANSFER", "LOWER", "SETTLE")
    bench_later = ("LIFTED", "CLEAR_OF_CAGE", "OVER_CONVEYOR", "PLACED")

    def moved(row: dict) -> bool:
        if row.get("success"):
            return True
        if row.get("bench_stage") is not None:
            return row["bench_stage"] in bench_later
        return row.get("stage") in later
    return any(r.get("strategy") in strategies and moved(row) for r in records for row in r.get("rows", []))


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
        same_rows = a.get("tier") == b.get("tier") and a.get("planned") == b.get("planned")  # counts compare
        if same_rows and ft and ft != "unknown" and ft == most_common_failure(a) \
                and b.get("successes", 0) <= a.get("successes", 0):
            key = f"{ctx.strategy}:repeat:{b['run_id']}"
            if key not in ctx.sent:
                return Action("STEER", f"repeated {ft}", "repeated_failure", key)
    if devs and f"{ctx.strategy}:dev:{devs[-1]['run_id']}" not in ctx.sent:
        return Action("STEER", "dev result", "dev_result", f"{ctx.strategy}:dev:{devs[-1]['run_id']}")
    if not ctx.evaluating:  # idle_min restarts at the goal, at every steer and while a run is in flight
        if ctx.idle_min >= 5 and f"{ctx.strategy}:progress:{last_run}" in ctx.sent:
            return handoff("STALLED")
        if ctx.idle_min >= 10 and f"{ctx.strategy}:progress:{last_run}" not in ctx.sent:
            return Action("STEER", "idle", "progress_check", f"{ctx.strategy}:progress:{last_run}")
    return Action("WAIT")


def infra_rows(records: list[dict], task: str = "l2") -> int:
    """Distinct (run, row) that a run lost to infra_fail (never ran), any tier, since the last ok run of the task:
    an ok run after a crash shows the environment works (a crash can be our own import or setup error)."""
    ours = [r for r in records if r.get("task", "l2") == task and r.get("strategy") in L2_STRATEGIES]
    last_ok = max((i for i, r in enumerate(ours) if r.get("status") == "ok"), default=-1)
    records = ours[last_ok + 1:]
    lost = {(r.get("tier"), row.get("run"), row.get("index")) for r in records  # S1–S4 only, not site checks
            if r.get("status") == "infra_fail" and r.get("task", "l2") == task and r.get("strategy") in L2_STRATEGIES
            for row in r.get("rows", []) if row.get("success") is None}
    return len(lost)


def l2_env_broken(records: list[dict], handoffs: dict[str, dict]) -> bool:
    """A handoff's ``blocker: l2_env`` counts only with the ledger behind it: at least one l2 row lost to
    infra_fail in S1–S4. The agent's word alone (it may just dislike what it sees) would skip S2–S4."""
    claimed = any((h or {}).get("blocker") == "l2_env" for h in handoffs.values())
    return claimed and infra_rows(records) >= 1


def blocker_evidence(handoffs: dict[str, dict], records: list[dict]) -> str:
    """S5's reason as its goal states it: the handoffs that named a blocker, and the ledger's lost l2 rows."""
    named = [f"{k}: {v['blocker']}" for k, v in handoffs.items()
             if str((v or {}).get("blocker") or "").lower() not in ("", "null", "none", "unknown")]
    return "; ".join([*named, f"l2 rows lost to infra_fail: {infra_rows(records)}"])


def entry_check(strategy: str, records: list[dict], handoffs: dict[str, dict], now: datetime,
                freeze: datetime, sec_ep: float, astra_ok: bool, policy_path: str | None = None) -> tuple[bool, str]:
    """P6 entry conditions and P5 'enough time for 10 min + one smoke' before the strategy's last end."""
    need = timedelta(minutes=10 + run_minutes(2, sec_ep_for(strategy, sec_ep)))
    if now + need > last_end(strategy, freeze, sec_ep, astra_ok):
        return False, "not enough time before freeze (or S3's share)"
    if strategy == "s1-skills" and policy_path is not None and policy_path not in ("A", "B"):
        return False, "gates G2/G3 passed for neither policy path"
    if strategy in L2_STRATEGIES[1:] and l2_env_broken(records, handoffs):
        return False, "a handoff says the l2 environment is broken and the ledger has infra_fail rows"
    if strategy == "s2-verifier":
        if not grasp_ok_seen(records, ["s1-skills"]):
            return False, "S1 never lifted the box (benchmark LIFTED; old rows: trace past GRASP)"
        s1_dev = [r for r in records if r.get("strategy") == "s1-skills" and valid_dev(r)]
        if s1_dev:
            n = grasp_failures(s1_dev[-1])
            if n < 2:
                return False, f"latest S1 dev has {n} grasp-family failures (< 2)"
    if strategy == "s3-astra-recovery":
        if not astra_ok:
            return False, "Astra gate G5 not passed"
        if not grasp_ok_seen(records, ["s1-skills", "s2-verifier"]):
            return False, "no S1/S2 run lifted the box (benchmark LIFTED; old rows: trace past GRASP)"
    if strategy in ("s2-verifier", "s3-astra-recovery", "s4-perception"):
        B, _ = best_of(records, INHERITS[strategy])
        if B == 10:
            return False, "baseline already 10/10"
    if strategy == "s4-perception":
        base = best_record(records, INHERITS[strategy])  # the policy S4 would start from, not the latest try
        if not base:
            return False, "no valid dev run"
        counts = failure_counts(base)
        pos = sum(counts.get(f, 0) for f in POSITION_FAILURES)
        other = max([v for k, v in counts.items() if k not in POSITION_FAILURES] or [0])
        if pos < 3 or pos < other:
            return False, f"position failures {pos} (other max {other})"
    if strategy == "s5-h1-planb":
        if not l2_env_broken(records, handoffs) and infra_rows(records) < 2:
            return False, "l2 environment not shown broken"
    return True, ""


# ---------- Codex ----------

def effort_flags(effort: str | None) -> list[str]:
    """Codex's reasoning effort for the agent: conductor.toml ``effort``, else the host's ~/.codex/config.toml."""
    return ["-c", f"model_reasoning_effort={effort}"] if effort else []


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
    """Codex's interactive UI in a tmux session on a private socket (``tmux -L dexbench``: a server the conductor
    starts, so Codex gets the conductor's environment, keys included, never via argv). The goal is typed as
    ``/goal <line>`` (once more if no goal row shows up within ``CONDUCTOR_GOAL_WAIT_S``); steers go through
    ``codex queue`` once the thread is known, else are typed into the session."""

    def __init__(self, repo: Path, model: str, tmux: str = "tmux -L dexbench", codex: str = "codex",
                 store: GoalStore | None = None, run: Callable = subprocess.run, log: Callable[[str], None] = print,
                 effort: str | None = None):
        self.repo, self.model, self.tmux, self.codex, self.effort = repo, model, tmux, codex, effort
        self.store, self.run, self.log = store or GoalStore(), run, log
        self.session = self.thread = None
        self.started_ms = 0
        self.goal_line = ""
        self.retyped = False

    def _tmux(self, *args: str) -> None:
        self.run([*shlex.split(self.tmux), *args], check=False, capture_output=True)

    def start(self, strategy: str, goal_line: str) -> None:
        self.session, self.goal_line, self.thread, self.retyped = f"dexbench-{strategy}", goal_line, None, False
        self.started_ms = int(time.time() * 1000)
        self._tmux("kill-session", "-t", self.session)
        cmd = shlex.join([*shlex.split(self.codex), "-m", self.model, *effort_flags(self.effort),
                          "-C", str(self.repo), "--no-alt-screen",
                          "--dangerously-bypass-approvals-and-sandbox"])
        self._tmux("new-session", "-d", "-s", self.session, "-x", "250", "-y", "50", cmd)
        time.sleep(float(os.environ.get("CONDUCTOR_TUI_WAIT_S", "8")))
        self._type(f"/goal {goal_line}")

    def reattach(self, strategy: str, goal_line: str, started_ms: int) -> bool:
        """After a conductor restart: keep the agent if its session is still alive."""
        session = f"dexbench-{strategy}"
        alive = self.run([*shlex.split(self.tmux), "has-session", "-t", session], check=False, capture_output=True)
        if getattr(alive, "returncode", 1) != 0 or not started_ms:
            return False
        self.session, self.goal_line, self.started_ms, self.retyped = session, goal_line, started_ms, True
        return True

    def _type(self, text: str) -> None:
        self._tmux("send-keys", "-t", self.session, "-l", text)
        self._tmux("send-keys", "-t", self.session, "Enter")

    def status(self) -> str | None:
        found = self.store.latest_since(self.started_ms)
        if found:
            self.thread = found[0]
            if found[1] != "complete" and USAGE_LIMIT in self._capture():
                return "usage_limited"  # unverified whether the TUI marks the goal row itself (or says blocked)
            return found[1]
        if USAGE_LIMIT in self._capture():
            return "usage_limited"
        waited = time.time() * 1000 - self.started_ms
        if not self.retyped and waited > float(os.environ.get("CONDUCTOR_GOAL_WAIT_S", "180")) * 1000:
            self.retyped = True
            self.log("no goal row yet: typing /goal again")
            self._type(f"/goal {self.goal_line}")
        return None

    def steer(self, text: str) -> None:
        if self.thread:
            try:
                done = self.run([*shlex.split(self.codex), "queue", "--thread", self.thread, "--message", text],
                                check=False, capture_output=True, timeout=30)
                if done is None or getattr(done, "returncode", 0) == 0:
                    return
                self.log(f"codex queue failed ({done.returncode}); typing the steer")
            except subprocess.TimeoutExpired:
                self.log("codex queue timed out; typing the steer")
        self._type(text)

    def stop(self) -> None:
        if self.session:
            self._tmux("kill-session", "-t", self.session)

    def _capture(self) -> str:
        done = self.run([*shlex.split(self.tmux), "capture-pane", "-p", "-t", self.session or ""],
                        check=False, capture_output=True, text=True)
        return getattr(done, "stdout", None) or ""

    def screen(self) -> str:
        """The session's visible screen, for a site check that failed."""
        return self._capture()


class ExecResumeDriver:
    """Fallback: ``codex exec`` with the goal text, then ``codex exec resume <session>`` with queued steers until
    HANDOFF.md (newer than the start) exists. A HANDOFF or FREEZE steer stops the running exec so it is delivered
    at once. Status: complete with a new HANDOFF.md, blocked after MAX_RESUMES resumes without it and with nothing queued."""

    URGENT = ("[STEER: HANDOFF_REQUIRED]", "[STEER: FREEZE_NOW]")
    MAX_RESUMES = 3  # an exec that ends its turn without a HANDOFF is resumed; blocked only after this many

    def __init__(self, repo: Path, model: str, codex: str = "codex", popen: Callable = subprocess.Popen,
                 effort: str | None = None):
        self.repo, self.model, self.codex, self.popen, self.effort = repo, model, codex, popen, effort
        self.proc = None
        self.pending: list[str] = []
        self.resumes = 0
        self.strategy = ""
        self.started = 0.0
        self.log_path: Path | None = None

    def _flags(self) -> list[str]:
        return ["-m", self.model, *effort_flags(self.effort), "--dangerously-bypass-approvals-and-sandbox"]

    def _exec(self, args: list[str]) -> None:
        self.log_path = self.repo / "runs" / f"codex_{self.strategy}_{self.resumes}.log"
        with open(self.log_path, "w") as log:  # the child keeps its own copy of the descriptor
            self.proc = self.popen([*shlex.split(self.codex), "exec", *args], cwd=self.repo, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)  # an open stdin: exec waits

    def _session_id(self) -> str | None:
        for i in range(self.resumes + 1):
            path = self.repo / "runs" / f"codex_{self.strategy}_{i}.log"
            m = re.search(r"session id:\s*([0-9a-f-]{36})", path.read_text(errors="replace")) if path.is_file() \
                else None
            if m:
                return m.group(1)
        return None

    def start(self, strategy: str, goal_line: str) -> None:
        self.strategy, self.started, self.resumes, self.pending = strategy, time.time(), 0, []
        (self.repo / "runs").mkdir(exist_ok=True)
        self._exec([*self._flags(), "-C", str(self.repo), goal_line])

    def status(self) -> str | None:
        if self.proc is not None and self.proc.poll() is None:
            return "active"
        handoff = self.repo / "strategies" / self.strategy / "HANDOFF.md"
        if handoff.is_file() and handoff.stat().st_mtime >= self.started:
            return "complete"
        if self.log_path and self.log_path.is_file() and \
                USAGE_LIMIT in self.log_path.read_text(errors="replace"):
            return "usage_limited"  # not "blocked": that would hand the next strategy to the same exhausted account
        if self.resumes >= self.MAX_RESUMES and not self.pending:
            return "blocked"
        self.resumes += 1
        message = " ".join(self.pending) or "목표를 이어서 진행하라. 끝났으면 HANDOFF.md를 써라."
        self.pending = []
        session = self._session_id()
        self._exec(["resume", *self._flags(), *([session] if session else ["--last"]), message])
        return "active"

    def steer(self, text: str) -> None:
        self.pending.append(text)
        if text.startswith(self.URGENT) and self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()


# ---------- handoff ----------

def read_handoff(repo: Path, strategy: str) -> dict | None:
    path = repo / "strategies" / strategy / "HANDOFF.md"
    return parse_handoff(path.read_text()) if path.is_file() else None


def parse_handoff(text: str) -> dict | None:
    """Keys of the first ```yaml block of a HANDOFF.md (the free text below it is not read)."""
    block = re.search(r"```ya?ml\s*\n(.*?)```", text, re.S)
    if not block:
        return None
    out = {}
    for line in block.group(1).splitlines():
        m = re.match(r"^([a-z_]+):\s*(.*?)\s*(#.*)?$", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out or None


def minimal_handoff(strategy: str, records: list[dict], outcome: str, B: int | None, target: int,
                    best_tag: bool) -> str:
    devs = [r for r in records if valid_dev(r)]
    best = max(devs, key=lambda r: r["successes"]) if devs else None
    lines = [f"strategy: {strategy}", f"outcome: {outcome}", "blocker: null",
             f"baseline_dev_successes: {B if B is not None else 'UNKNOWN'}",
             f"best_ref: {'best/' + strategy if best_tag else 'UNKNOWN'}",
             f"best_run_id: {best['run_id'] if best else 'UNKNOWN'}",
             f"best_dev_successes: {best['successes'] if best else 'UNKNOWN'}",
             f"target_successes: {target}", f"target_met: {bool(best and best['successes'] >= target)}",
             f"smoke_runs: {sum(r.get('tier') == 'smoke' for r in records)}",
             f"dev_runs: {sum(r.get('tier') == 'dev' for r in records)}"]
    return "```yaml\n" + "\n".join(lines) + "\n```\n"


# ---------- the loop ----------

def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True)


def _tag_exists(repo: Path, tag: str) -> bool:
    return _git(repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0


def _ref_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False).returncode == 0


def strategy_ref(repo: Path, strategy: str) -> str | None:
    """Where ``strategies/<id>/`` lives: the local ``strategy/<id>`` branch, else ``origin/strategy/<id>`` (fresh clone)."""
    for ref in (f"refs/heads/strategy/{strategy}", f"refs/remotes/origin/strategy/{strategy}"):
        if _ref_exists(repo, ref):
            return ref
    return None


def _show(repo: Path, ref: str, rel: str) -> str | None:
    done = _git(repo, "show", f"{ref}:{rel}", check=False)
    return done.stdout if done.returncode == 0 else None


OWN = ("policy", "tests/policy", "strategies")   # what an agent may change (AGENTS.md 4); everything else is the harness


def prepare_branch(repo: Path, strategy: str, base_ref: str, policy_path: str | None = None,
                   root_ref: str | None = None, known: tuple[str, ...] = (), lock_wait_s: float = 30) -> str:
    """``strategy/<id>`` = the harness as on ``root_ref`` (so a hotfix committed there is in), the code of
    ``base_ref`` (the baseline's best) in ``policy/`` and ``tests/policy/``, and ``strategies/<s>/`` from every
    ``strategy/<s>`` branch in ``known`` + this one (settings, earlier HANDOFFs). Uncommitted changes in the agent's
    paths are dropped; uncommitted changes elsewhere are stashed and reported. ``path`` in this strategy's toml is
    set from the gates. Committed and tagged ``start/<id>``. Returns a note."""
    notes = []
    lock = repo / ".git" / "index.lock"
    waited = 0.0
    while lock.is_file() and waited < lock_wait_s:  # the agent's session was just stopped: no git of ours runs
        time.sleep(1)
        waited += 1
    if lock.is_file():  # left by a git killed with the session
        lock.unlink()
        notes.append("removed a stale .git/index.lock")
    from harness.guard import ensure_identity, restore_ledgers
    ensure_identity(repo)  # stash and commit below need one
    own = [d for d in OWN if (repo / d).exists()]
    if own:  # unstage first, so files the agent added but never committed are cleaned too
        _git(repo, "reset", "-q", "HEAD", "--", *own, check=False)
        tracked = [d for d in own if _git(repo, "ls-tree", "-d", "HEAD", "--", d).stdout.strip()]
        if tracked:
            _git(repo, "checkout", "-q", "HEAD", "--", *tracked, check=False)
        _git(repo, "clean", "-fdq", "--", *own, check=False)
    dirty = _git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip()
    if dirty:
        _git(repo, "stash", "push", "-q", "-m", f"conductor before {strategy}")
        notes.append(f"stashed uncommitted harness changes ({dirty.splitlines()[0]} ...): commit them to the root branch")
    root_ref = root_ref or base_ref
    sources = {}  # resolved before strategy/<id> itself is reset below
    for s in dict.fromkeys([*known, strategy]):
        ref = strategy_ref(repo, s)
        if ref and _git(repo, "cat-file", "-e", f"{ref}:strategies/{s}", check=False).returncode == 0:
            sources[s] = _git(repo, "rev-parse", ref).stdout.strip()
    base_sha = _git(repo, "rev-parse", f"{base_ref}^{{commit}}").stdout.strip()
    _git(repo, "checkout", "-q", "-B", f"strategy/{strategy}", root_ref)
    for own in ("policy", "tests/policy"):
        _git(repo, "rm", "-r", "-q", "--ignore-unmatch", "--", own)
        shutil.rmtree(repo / own, ignore_errors=True)
        if _git(repo, "cat-file", "-e", f"{base_sha}:{own}", check=False).returncode == 0:
            _git(repo, "checkout", base_sha, "--", own)
    for s, sha in sources.items():
        _git(repo, "checkout", sha, "--", f"strategies/{s}")
    toml = repo / "strategies" / strategy / "strategy.toml"
    if policy_path in ("A", "B") and toml.is_file():
        text = toml.read_text()
        want = "inproc" if policy_path == "A" else "server"
        new = re.sub(r'(?m)^path\s*=\s*"(inproc|server)"', f'path = "{want}"', text)
        if new != text:
            toml.write_text(new)
            notes.append(f"strategy.toml path set to {want}")
    elif not toml.is_file():
        notes.append(f"no strategies/{strategy}/strategy.toml")
    if restore_ledgers(repo):  # an agent committed results/ on its branch: the checkout above deleted the ledger
        notes.append("restored results/ ledgers from their shadow")
    _git(repo, "add", "-A", "--", *[d for d in OWN if (repo / d).exists()], check=False)
    _git(repo, "commit", "-q", "--no-verify", "-m", f"start {strategy}: harness {root_ref}, policy {base_ref}",
         check=False)
    _git(repo, "tag", "-f", f"start/{strategy}")
    return "; ".join(notes)


def _lenient(template: str, values: dict) -> str:
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(values.get(m.group(1), "?")), template)


def failure_summary(rec: dict) -> str:
    counts = failure_counts(rec)
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])) or "none"


def bench_summary(rec: dict) -> str:
    """The benchmark's own record of the failed rows: furthest stage / why it ended, by count."""
    counts: dict[str, int] = {}
    for row in rec.get("rows", []):
        if row.get("success") is False and ("bench_stage" in row or "terminated_by" in row):
            key = f"{row.get('bench_stage') or '?'}/{row.get('terminated_by') or '?'}"
            counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])) or "none"


def first_failed_stage(rec: dict) -> str:
    stages = [row.get("stage") or "UNKNOWN" for row in rec.get("rows", []) if row.get("success") is False]
    return max(set(stages), key=stages.count) if stages else "none"


def steer_values(values: dict, strategy: str, mine: list[dict], action: "Action", now: datetime, start: datetime,
                 box_end: datetime, idle_min: float, astra: tuple[float, float], next_strategy: str,
                 max_usd: float = 50.0) -> dict:
    """Every ``{{name}}`` the steer templates use, from the ledger and the clock."""
    named = action.key.rsplit(":", 1)[-1] if action.steer == "dev_result" else None  # the dev it reports
    at = next((i for i in range(len(mine) - 1, -1, -1) if named is not None and mine[i].get("run_id") == named),
              len(mine) - 1)
    last = mine[at] if mine else {}
    prev = mine[at - 1] if at >= 1 else {}
    earlier = [r["successes"] for r in mine if valid_dev(r) and r.get("run_id") != last.get("run_id")]
    best = max(earlier or [values["B"] if isinstance(values["B"], int) else 0])
    spent, reserved = astra
    available = max(0.0, max_usd - spent - reserved)
    return {**values, "strategy": strategy, "run_id": last.get("run_id", "none"),
            "planned": last.get("planned", 0), "completed": last.get("completed", 0),
            "successes": last.get("successes", 0), "best_successes": best,
            "delta": f"{last.get('successes', 0) - best:+d}", "reason": action.reason,
            "failure_type": most_common_failure(last) or "none", "stage": first_failed_stage(last),
            "first_failed_stage": first_failed_stage(last), "failure_summary": failure_summary(last),
            "bench_summary": bench_summary(last),
            "evidence": "; ".join(f"{r.get('run_id')}: {failure_summary(r)}" for r in (prev, last) if r) or "none",
            "attempted": "EXPERIMENTS.md 참고", "elapsed_min": int((now - start).total_seconds() // 60),
            "remaining_min": max(0, int((box_end - now).total_seconds() // 60)),
            "remaining_usd": f"{available:.2f}", "spent": f"{spent:.2f}", "reserved": f"{reserved:.2f}",
            "available": f"{available:.2f}", "pct": int(round(100 * (spent + reserved) / max_usd)),
            "idle_min": int(idle_min), "now_kst": now.strftime("%H:%M"), "next_strategy": next_strategy}


@dataclass
class Plan:
    order: list[str]
    model: str
    driver: str = "tmux"
    sec_per_episode: float | None = None   # None: runs/onsite/report.json, else 120
    poll_s: float = 30.0
    astra_ok: bool | None = None           # None: report.json
    policy_path: str | None = None         # None: report.json
    astra_model: str = "gpt-6-astra"
    final_rows: int = 20
    effort: str | None = None              # Codex reasoning effort for the agent; None: the host's Codex config


def load_plan(path: Path, report: Path | None = None) -> Plan:
    """The plan file; what it leaves out comes from the site gates' report."""
    conf = tomllib.loads(path.read_text())
    plan = Plan(**{k: v for k, v in conf.items() if k in Plan.__dataclass_fields__})
    rep = json.loads(report.read_text()) if report and report.is_file() else {}
    if plan.sec_per_episode is None:
        plan.sec_per_episode = float(rep.get("sec_per_episode", 120.0))
    if plan.astra_ok is None:
        plan.astra_ok = bool(rep.get("astra_ok", False))
    if plan.policy_path is None:
        plan.policy_path = rep.get("policy_path", "UNKNOWN")
    return plan


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def active_eval(repo: Path) -> dict | None:
    """The run ``harness.run`` says is in flight (``runs/active_eval.json``) if its process is alive."""
    path = repo / "runs" / "active_eval.json"
    try:
        active = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return active if isinstance(active.get("pid"), int) and _pid_alive(active["pid"]) else None


def stop_eval(repo: Path, kill_in_container: Callable[[str], None] = lambda run_id: None, wait_s: float = 90,
              sleep: Callable[[float], None] = time.sleep) -> str | None:
    """SIGTERM the in-flight run (it kills the benchmark and still writes its ledger line), SIGKILL it after
    ``wait_s``, and kill its processes in the container by run id. Returns the run id it stopped."""
    path = repo / "runs" / "active_eval.json"
    try:
        active = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    pid = active.get("pid")

    def kill(sig) -> None:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, TypeError):  # it ended on its own meanwhile
            pass
    if isinstance(pid, int) and _pid_alive(pid):
        kill(signal.SIGTERM)
        for _ in range(int(wait_s)):
            if not _pid_alive(pid):
                break
            sleep(1)
        else:
            kill(signal.SIGKILL)
    if active.get("run_id"):  # even when the host process is gone, its benchmark may still run in the container
        kill_in_container(active["run_id"])
    path.unlink(missing_ok=True)
    return active.get("run_id")


class Conductor:
    def __init__(self, repo: Path, plan: Plan, driver_factory: Callable[[], object], *,
                 now: Callable[[], datetime] = now_kst, sleep: Callable[[float], None] = time.sleep,
                 astra_usage: Callable[[], tuple[float, float]] = lambda: (0.0, 0.0),
                 evaluating: Callable[[str], bool] | None = None, stop: Callable[[], object] | None = None,
                 preflight: Callable[[str], tuple[bool, str]] = lambda strategy: (True, "")):
        self.repo, self.plan, self.driver_factory = repo, plan, driver_factory
        self.now, self.sleep, self.astra_usage, self.preflight = now, sleep, astra_usage, preflight
        self.evaluating = evaluating or (lambda s: (active_eval(repo) or {}).get("strategy") == s)
        self.stop = stop or (lambda: stop_eval(repo))
        self.sent: set[str] = set()
        self.handoffs: dict[str, dict] = {}
        self.day = now()
        self.base_freeze = freeze_at(self.day, plan.sec_per_episode, plan.final_rows)
        self.freeze = self.base_freeze
        self.hard_stop = at(self.day, HARD_STOP)
        self.log_path = repo / "runs" / "conductor.log"
        self.done_path = repo / "runs" / "conductor_done.json"
        self.today = self.day.strftime("%Y-%m-%d")
        done = self._done_file()
        if done.get("root"):
            self.root = done["root"]
        else:  # the branch checked out when the conductor first starts today (harness hotfixes go there)
            head = _git(repo, "symbolic-ref", "-q", "--short", "HEAD", check=False).stdout.strip()
            self.root = head if head and not head.startswith("strategy/") else \
                _git(repo, "rev-parse", "HEAD").stdout.strip()
            self._write_done({"date": self.today, "root": self.root, "done": {}})
        self.activity = self.day
        for strategy in self._done():  # handoffs of strategies finished before a restart (l2_env routing)
            ref = strategy_ref(repo, strategy)
            text = _show(repo, ref, f"strategies/{strategy}/HANDOFF.md") if ref else None
            if text:
                self.handoffs[strategy] = parse_handoff(text) or {}

    def _alert(self, text: str) -> None:
        """Append to runs/ALERT (the agent writes there too; never overwrite its lines)."""
        (self.repo / "runs").mkdir(exist_ok=True)
        with open(self.repo / "runs" / "ALERT", "a") as f:
            f.write(text)

    def log(self, text: str) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as f:
            f.write(f"{self.now().isoformat(timespec='seconds')} {text}\n")

    def _state_path(self) -> Path:
        return self.repo / "runs" / "conductor_state.json"

    def _state(self, **values) -> None:
        (self.repo / "runs").mkdir(exist_ok=True)
        self._state_path().write_text(json.dumps(values, ensure_ascii=False, indent=1))

    def _done_file(self) -> dict:
        """``{"date", "root", "done": {strategy: outcome}}``; a file from another day (a rehearsal) is ignored."""
        try:
            data = json.loads(self.done_path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) and data.get("date") == self.today else {}

    def _write_done(self, data: dict) -> None:
        self.done_path.parent.mkdir(parents=True, exist_ok=True)
        self.done_path.write_text(json.dumps(data))

    def _done(self) -> dict:
        return self._done_file().get("done", {})

    def _mark_done(self, strategy: str, outcome: str) -> None:
        data = self._done_file() or {"date": self.today, "root": self.root, "done": {}}
        data["done"][strategy] = outcome
        self._write_done(data)

    def _freeze_now(self, records: list[dict]) -> datetime:
        """The freeze, earlier when S3 or S4 holds the l2 best (Astra: episodes take x1.5 in the final evaluation)."""
        _, src = best_of(records, list(L2_STRATEGIES))
        if src in ("s3-astra-recovery", "s4-perception"):
            return min(self.base_freeze, freeze_at(self.day, sec_ep_for(src, self.plan.sec_per_episode),
                                                   self.plan.final_rows))
        return self.base_freeze

    def _idle_min(self, strategy: str) -> float:
        paths = [self.repo / "policy", self.repo / "tests" / "policy", self.repo / "strategies" / strategy,
                 self.repo / "results" / "dev.jsonl"]
        latest = self.activity.timestamp()
        for p in paths:
            for f in ([p] if p.is_file() else p.rglob("*") if p.is_dir() else []):
                try:
                    latest = max(latest, f.stat().st_mtime)
                except OSError:
                    pass
        return max(0.0, (self.now().timestamp() - latest) / 60)

    def run_all(self) -> str:
        done = self._done()
        for strategy in self.plan.order:
            if strategy in done:
                self.log(f"{strategy}: already {done[strategy]} (restart)")
                continue
            outcome = self.run_strategy(strategy)
            self.log(f"{strategy}: {outcome}")
            if outcome not in ("HALT", "SKIPPED"):  # a restart resumes a HALT and re-checks a SKIPPED
                self._mark_done(strategy, outcome)
            if outcome in ("STOP_ALL", "FREEZE", "HALT"):
                return outcome
        return "DONE"

    def run_strategy(self, strategy: str) -> str:
        records = read_records(self.repo)
        self.freeze = self._freeze_now(records)
        try:
            state = json.loads(self._state_path().read_text())
        except (OSError, ValueError):
            state = {}
        resume = state.get("strategy") == strategy and "started_at" in state and state.get("date") == self.today
        if not resume:
            ok, why = entry_check(strategy, records, self.handoffs, self.now(), self.freeze,
                                  self.plan.sec_per_episode, self.plan.astra_ok, self.plan.policy_path)
            if ok and strategy == "s5-h1-planb":
                ok, why = self.preflight(strategy)
                if not ok:
                    self._alert(f"{self.now()} S5 h1 preflight failed: {why}\n")
            if not ok:
                self.log(f"{strategy}: SKIPPED ({why})")
                return "SKIPPED"
        B, src = best_of(records, INHERITS.get(strategy, []))
        baseline_ref = f"best/{src}" if src and _tag_exists(self.repo, f"best/{src}") else None
        if baseline_ref is None and not resume:
            sha = fallback_base(records, INHERITS.get(strategy, []))
            if sha and _ref_exists(self.repo, sha):
                baseline_ref = sha[:12]
                self.log(f"{strategy}: no valid dev to inherit; starting from the latest ok run's code {baseline_ref}")
        if resume:
            start, box_end = datetime.fromisoformat(state["started_at"]), datetime.fromisoformat(state["deadline_at"])
            before_n = int(state.get("ledger_lines_before", 0))
            self.log(f"{strategy}: resumed after a conductor restart")
        else:
            try:
                note = prepare_branch(self.repo, strategy, baseline_ref or self.root, self.plan.policy_path,
                                      root_ref=self.root, known=tuple(self._done()))
            except subprocess.CalledProcessError as error:
                self._alert(f"{self.now()} {strategy}: branch setup failed: "
                                                          f"{error.stderr or error}\n")
                self.log(f"{strategy}: SKIPPED (branch setup failed)")
                return "SKIPPED"
            if note:
                self.log(f"{strategy}: {note}")
                if "stashed" in note:
                    self._alert(f"{self.now()} {strategy}: {note}\n")
            start = self.now()
            box_end = min(start + time_box(strategy, self.plan.sec_per_episode),
                          last_end(strategy, self.freeze, self.plan.sec_per_episode, self.plan.astra_ok))
            before_n = len(records)
        if strategy == "s5-h1-planb":  # l2's best is S5's code base only; its score says nothing about h1
            B = None
        target = target_for(strategy, B)
        values = {"B": B if B is not None else "UNKNOWN", "target": target,
                  "baseline_ref": baseline_ref or f"start/{strategy}", "policy_path": self.plan.policy_path,
                  "astra_model": self.plan.astra_model, "deadline_kst": box_end.strftime("%H:%M"),
                  "freeze_at_kst": self.freeze.strftime("%H:%M"),
                  "blocker_evidence": blocker_evidence(self.handoffs, records)}
        goal = one_line(render((self.repo / "prompts" / "goals" / f"{strategy}.md").read_text(), values))

        driver = self.driver_factory()

        def save_state() -> None:
            self._state(date=self.today, strategy=strategy, deadline_kst=box_end.strftime("%H:%M"),
                        freeze_at_kst=self.freeze.strftime("%H:%M"), deadline_at=box_end.isoformat(),
                        freeze_at=self.freeze.isoformat(), sec_per_episode=self.plan.sec_per_episode,
                        B=values["B"], target=target, started_at=start.isoformat(timespec="seconds"),
                        ledger_lines_before=before_n, sent=sorted(k for k in self.sent if k.startswith(strategy)),
                        goal_started_ms=getattr(driver, "started_ms", 0),
                        handoff_at=handoff_at.isoformat() if handoff_at else None)
        handoff_at, outcome, paused = None, None, 0
        reattached = resume and getattr(driver, "reattach", None) and \
            driver.reattach(strategy, goal, int(state.get("goal_started_ms") or 0))
        if reattached:  # the live session already got these steers; their handoff clock keeps running
            self.sent |= set(state.get("sent", []))
            handoff_at = datetime.fromisoformat(state["handoff_at"]) if state.get("handoff_at") else None
            self.log(f"{strategy}: reattached to the running Codex session")
        else:  # a new session: every steer goes again, and no benchmark of the old one may keep running
            if (self.repo / "runs" / "active_eval.json").is_file():
                self.log(f"{strategy}: stopped run {self.stop()} before starting the goal")
            driver.start(strategy, goal)
            self.log(f"{strategy}: goal sent (B={values['B']}, target={target}, box until {values['deadline_kst']})")
        save_state()
        self.activity = self.now()
        while True:
            self.sleep(self.plan.poll_s)
            now = self.now()
            all_records = read_records(self.repo)
            mine = [r for r in all_records[before_n:] if r.get("strategy") == strategy]
            freeze = self._freeze_now(all_records)
            if freeze < self.freeze:
                self.freeze, box_end = freeze, min(box_end, freeze)
                save_state()
                self.log(f"{strategy}: freeze moved to {freeze:%H:%M} (an Astra strategy, S3 or S4, holds the best)")
            evaluating = self.evaluating(strategy)
            if evaluating:
                self.activity = now
            status = driver.status()
            paused = paused + 1 if status == "paused" else 0
            spent, reserved = self.astra_usage()
            idle = self._idle_min(strategy)
            ctx = Ctx(now=now, strategy=strategy, goal_status=status, records=mine, B=B, target=target,
                      box_end=box_end, freeze_at=self.freeze, hard_stop=self.hard_stop,
                      astra_committed_usd=spent + reserved, idle_min=idle, evaluating=evaluating, sent=self.sent,
                      sec_ep=self.plan.sec_per_episode)
            action = decide(ctx)
            if paused >= 2 and action.kind == "WAIT" and f"{strategy}:resume" not in self.sent:
                action = Action("STEER", "goal paused", "resume", f"{strategy}:resume")
            if action.kind == "HANDOFF" and outcome is None:
                outcome = action.reason
            if action.kind == "FREEZE" and action.key in self.sent and status == "complete":
                action = Action("FREEZE_DONE", "freeze: goal complete")
            if action.kind == "WAIT" and handoff_at and now - handoff_at > timedelta(minutes=3):
                action = Action("NEXT", "handoff timeout")
            if action.kind == "STEER" or (action.kind in ("HANDOFF", "FREEZE") and action.key not in self.sent):
                vals = steer_values(values, strategy, mine, action, now, start, box_end, idle, (spent, reserved),
                                    self._next(strategy))
                path = self.repo / "prompts" / "steers" / f"{action.steer}.md"
                text = one_line(_lenient(path.read_text(), vals)) if path.is_file() else \
                    "[STEER: RESUME] 목표가 멈춰 있다. 목표를 이어서 진행하고, 할 일이 없으면 HANDOFF.md를 쓰고 끝내라."
                driver.steer(text)
                self.sent.add(action.key)
                save_state()
                self.activity = now
                self.log(f"{strategy}: steer {action.steer} ({action.reason})")
                if action.kind in ("HANDOFF", "FREEZE"):
                    handoff_at = handoff_at or now
                    save_state()
                continue
            if action.kind in ("HANDOFF", "FREEZE") and handoff_at and \
                    now - handoff_at > timedelta(minutes=5 if action.kind == "FREEZE" else 3):
                action = Action("FREEZE_DONE" if action.kind == "FREEZE" else "NEXT", action.reason)
            if action.kind in ("NEXT", "ROUTE_BLOCKED", "STOP_ALL", "HALT", "FREEZE_DONE"):
                stopped = self.stop()  # before the session: its death could orphan the benchmark
                if stopped:
                    self.log(f"{strategy}: stopped run {stopped} ({action.kind})")
                driver.stop()
                if action.kind == "HALT":
                    self._alert(f"{now} Codex usage limit during {strategy}\n")
                fallback = {"ROUTE_BLOCKED": "BLOCKED", "HALT": "USAGE_LIMIT", "STOP_ALL": "TIME_LIMIT",
                            "FREEZE_DONE": "TIME_LIMIT"}.get(action.kind)
                if status == "budget_limited":
                    fallback = "BUDGET_LIMIT"
                self._finish(strategy, mine, B, target, outcome or fallback or "STALLED")
                return {"FREEZE_DONE": "FREEZE"}.get(action.kind, action.kind)

    def _next(self, strategy: str) -> str:
        i = self.plan.order.index(strategy)
        return self.plan.order[i + 1] if i + 1 < len(self.plan.order) else "none"

    def _finish(self, strategy: str, records: list[dict], B: int | None, target: int, outcome: str) -> None:
        """P7: the agent's HANDOFF.md if its YAML block has strategy and outcome; otherwise a minimal block from the
        ledger is put on top (the agent's text, if any, is kept below it)."""
        path = self.repo / "strategies" / strategy / "HANDOFF.md"
        handoff = read_handoff(self.repo, strategy)
        best_tag = _tag_exists(self.repo, f"best/{strategy}")
        if not handoff or "outcome" not in handoff or "strategy" not in handoff:
            old = path.read_text() if path.is_file() else ""
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(minimal_handoff(strategy, records, outcome, B, target, best_tag)
                            + "\n## 세부\nconductor가 장부로 만든 인계 블록.\n" + (f"\n{old}" if old else ""))
            handoff = read_handoff(self.repo, strategy)
        elif handoff.get("best_ref", "").startswith("best/") and not _tag_exists(self.repo, handoff["best_ref"]):
            self.log(f"{strategy}: HANDOFF best_ref {handoff['best_ref']} has no tag")
            handoff["best_ref"] = "UNKNOWN"
        self.handoffs[strategy] = handoff or {}
        _git(self.repo, "add", "--", f"strategies/{strategy}/", check=False)
        _git(self.repo, "commit", "-q", "--no-verify", "-m", f"handoff {strategy}", check=False)


def h1_preflight(repo: Path, cfg, policy_path: str | None = None) -> tuple[bool, str]:
    """S5's P6 check: the benchmark accepts an h1 cell with S5's policy (``--prepare_only``: no episodes run).
    ``path`` follows the gates (A = inproc, B = server) as ``prepare_branch`` will set it."""
    from harness.run import _prepare_code, build_argv, load_spec
    try:
        ref = strategy_ref(repo, "s5-h1-planb")
        text = _show(repo, ref, "strategies/s5-h1-planb/strategy.toml") if ref else None
        if text is None:
            return False, "no strategies/s5-h1-planb/strategy.toml on strategy/s5-h1-planb"
        conf = tomllib.loads(text)
        if policy_path in ("A", "B"):
            conf["path"] = "inproc" if policy_path == "A" else "server"
        spec = load_spec(repo, "s5-h1-planb", "smoke", task="h1", conf=conf)
        sha = _git(repo, "rev-parse", ref).stdout.strip()
        if spec.path == "inproc":  # the container imports our adapter from this copy
            _prepare_code(cfg, sha)
        argv = build_argv(spec, cfg, f"preflight-{int(time.time())}", sha)
        if spec.path == "inproc":  # the shell form keeps the benchmark command in its last argument
            argv[-1] = argv[-1].replace(" -- --viz", " --prepare_only -- --viz", 1)
        else:
            argv.insert(len(argv) - 1 - argv[::-1].index("--"), "--prepare_only")
        done = subprocess.run(argv, capture_output=True, text=True, timeout=600)
    except Exception as error:  # a missing toml, docker or a time-out: no S5
        return False, repr(error)
    return done.returncode == 0, (done.stdout + done.stderr)[-300:]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--plan", type=Path, required=True)
    p.add_argument("--repo", type=Path, default=Path.cwd())
    args = p.parse_args(argv)
    plan = load_plan(args.plan, args.repo / "runs" / "onsite" / "report.json")
    from harness.budget import Ledger
    from harness.run import ASTRA_LEDGER, _kill_in_container, config_from_env
    cfg = config_from_env(args.repo)
    ledger = Ledger(cfg.host_out_root / ASTRA_LEDGER)
    factory = (lambda: TmuxGoalDriver(args.repo, plan.model, effort=plan.effort)) if plan.driver == "tmux" else \
        (lambda: ExecResumeDriver(args.repo, plan.model, effort=plan.effort))
    conductor = Conductor(args.repo, plan, factory, astra_usage=lambda: (ledger.spent(), ledger.reserved()),
                          stop=lambda: stop_eval(args.repo, lambda run_id: _kill_in_container(cfg, run_id)),
                          preflight=lambda strategy: h1_preflight(args.repo, cfg, plan.policy_path))
    from harness.clock import rehearsal_shift_min
    shift = rehearsal_shift_min()
    conductor.log(f"plan: sec_per_episode={plan.sec_per_episode} policy_path={plan.policy_path} "
                  f"astra_ok={plan.astra_ok} freeze={conductor.freeze:%H:%M}"
                  + (f" REHEARSAL clock shift={shift:g} min" if shift else ""))
    if shift:
        conductor._alert(f"{conductor.now()} the clock is shifted back {shift:g} min "
                         f"(DEXBENCH_REHEARSAL_SHIFT_MIN; unset it on site)\n")
    print(conductor.run_all())
    return 0


if __name__ == "__main__":
    sys.exit(main())
