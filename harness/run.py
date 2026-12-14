"""Run one strategy on one tier of rows through DexBench's run_benchmark_cell.py and append it to a ledger.

    uv run python -m harness.run --strategy s1-skills --tier smoke
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Mapping

from harness import guard
from harness.budget import Ledger
from harness.clock import now_kst
from harness.frames import run_frames

SLICES: dict[str, dict[str, list[int]] | None] = {
    "smoke": {"train_0": [10, 11], "train_1": [10, 11]},
    "dev": {"train_0": [10, 15], "train_1": [10, 15]},
    "dev-ext": {"train_0": [15, 20], "train_1": [15, 20]},
    "holdout": {"train_0": [0, 10], "train_1": [0, 10]},
    "full": None,
}
HIDDEN_TIERS = ("holdout", "full")
FULL_ROWS = 60
PILOT_ROWS = 20   # a registered Astra model's pilot: v1 rows [0, 10) of each Run, i.e. the holdout rows
TOKEN_ENV = "DEXBENCH_POLICY_API_TOKEN"
TOKEN_PLACEHOLDER = "${oc.env:DEXBENCH_POLICY_API_TOKEN,null}"
SERVER_CLIENT = "dexbench_arena_cosmos.policy.cosmos3_joint_policy.Cosmos3JointPolicy"
BUILTIN_HOLD = "dexbench_arena.policy.hold_pose_policy.HoldPosePolicy"  # DexBench's own baseline, none of our code
INPROC_ADAPTER = "policy.inproc.InprocPolicy"  # runs spec.policy ("module:Class") in the benchmark process
ASTRA_LEDGER = "astra_ledger.jsonl"   # under the mounted outputs root, shared by host and container
STAGES = ("APPROACH", "GRASP", "LIFT_VERIFY", "EXTRACT", "TRANSFER", "LOWER", "SETTLE")
SERVER_ENV_KEEP = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "VIRTUAL_ENV", "CUDA_VISIBLE_DEVICES")
Status = Literal["ok", "incomplete", "infra_fail", "timeout", "skipped"]


@dataclass
class HarnessConfig:
    repo: Path
    container: str
    repo_in_container: str
    host_out_root: Path              # host side of the mounted outputs directory, e.g. ~/DexBench/outputs/ours
    container_out_root: str          # the same directory inside the container
    docker_bin: str = "docker"
    python_bin: str = sys.executable
    server_host: str = "127.0.0.1"
    server_port: int = 5899
    version: str = "v1"
    progress_every_s: float = 60.0
    exec_user: str | None = None      # docker exec -u; None = this host user's uid:gid, "" = as the image's default
    exec_home: str | None = None      # HOME for docker exec; None = /home/<host user> (the entrypoint's user)
    server_bind_host: str | None = None   # path B server's bind address; None = server_host

    def exec_opts(self) -> list[str]:
        """``docker exec`` options so the benchmark runs as the user the image's entrypoint created (files it writes
        on the mounts stay the host user's, Kit's caches go to that user's HOME)."""
        user = f"{os.getuid()}:{os.getgid()}" if self.exec_user is None else self.exec_user
        if not user:
            return []
        import getpass
        return ["-u", user, "-e", f"HOME={self.exec_home or '/home/' + getpass.getuser()}"]

    @property
    def results_dir(self) -> Path:
        return self.repo / "results"

    @property
    def runs_dir(self) -> Path:
        return self.repo / "runs"


@dataclass(frozen=True)
class RunSpec:
    strategy: str
    task: str
    cell: str
    tier: str
    path: Literal["server", "inproc", "registered", "builtin"]
    policy: str | None                 # module:Class of a kit ServedPolicy (both paths)
    registered_model: str | None
    flags: Mapping[str, Any]
    timeout_s: int
    cost_budget_usd: float | None = None
    slices: Mapping[str, list[int]] | None = None   # this tier's rows when strategy.toml overrides SLICES (h1)


@dataclass
class RunRecord:
    run_key: str
    run_id: str
    spec: dict
    git_sha: str
    started: str
    wall_s: float
    status: Status
    attempts: int
    planned: int
    completed: int
    successes: int
    rows: list[dict] = field(default_factory=list)
    astra_calls: int = 0
    astra_usd: float = 0.0
    out_dir: str = ""
    note: str = ""
    task: str = "l2"
    tier: str = ""
    strategy: str = ""


def _strategy_toml(repo: Path, strategy: str) -> dict:
    """The strategy's settings as the conductor started it (tag ``start/<id>``), so the agent cannot raise its own
    time-out or switch its path; the working copy when there is no start tag (before the conductor, in tests)."""
    rel = f"strategies/{strategy}/strategy.toml"
    shown = subprocess.run(["git", "-C", str(repo), "show", f"start/{strategy}:{rel}"], capture_output=True, text=True)
    return tomllib.loads(shown.stdout if shown.returncode == 0 else (repo / rel).read_text())


def load_spec(repo: Path, strategy: str, tier: str, task: str = "l2", cell: str = "train",
              timeout_s: int | None = None, conf: dict | None = None) -> RunSpec:
    guard.check_strategy(strategy)
    if tier not in SLICES:
        raise ValueError(f"no tier {tier!r}")
    conf = conf if conf is not None else _strategy_toml(repo, strategy)
    path = conf["path"]
    if path not in ("server", "inproc", "registered", "builtin"):
        raise ValueError(f"path {path!r} in strategy.toml: server, inproc, registered or builtin")
    if path == "registered":
        if tier not in HIDDEN_TIERS:
            raise ValueError("a registered pilot model replays the holdout rows: run it only as holdout/full")
        if conf.get("cost_budget_usd") is None:
            raise ValueError("a registered Astra model needs cost_budget_usd in its strategy.toml")
    override = conf.get("slices", {}).get(tier)
    if override is not None and (not isinstance(override, dict) or not all(
            isinstance(v, list) and len(v) == 2 and 0 <= v[0] < v[1] for v in override.values())):
        raise ValueError(f"slices.{tier} in strategy.toml must map Run names to [start, stop)")
    rows = planned_rows(tier, path, override)
    default_timeout = int(conf["timeout_min"] * 60) if "timeout_min" in conf else rows * 300 + 600
    return RunSpec(strategy=strategy, task=task, cell=cell, tier=tier, path=path, policy=conf.get("policy"),
                   registered_model=conf.get("registered_model"), flags=dict(conf.get("flags", {})),
                   timeout_s=timeout_s or default_timeout, cost_budget_usd=conf.get("cost_budget_usd"),
                   slices=override)


def planned_rows(tier: str, path: str, override: Mapping[str, list[int]] | None = None) -> int:
    if path == "registered":
        return PILOT_ROWS
    slices = override if override is not None else SLICES[tier]
    return FULL_ROWS if slices is None else sum(b - a for a, b in slices.values())


def spec_slices(spec: RunSpec) -> Mapping[str, list[int]] | None:
    """The rows a run asks for: None for a registered model or the full tier."""
    if spec.path == "registered":
        return None
    return dict(spec.slices) if spec.slices is not None else SLICES[spec.tier]


def model_key(spec: RunSpec) -> str:
    return spec.registered_model if spec.path == "registered" else f"ours-{spec.strategy}"


def model_entry(spec: RunSpec, cfg: HarnessConfig) -> dict | None:
    if spec.path == "registered":
        return None
    if spec.path == "server":
        policy = {"type": SERVER_CLIENT, "remote_url": f"http://{cfg.server_host}:{cfg.server_port}",
                  "remote_api_token": TOKEN_PLACEHOLDER, "policy_device": "cpu"}
    elif spec.path == "builtin":
        policy = {"type": BUILTIN_HOLD}
    else:
        policy = {"type": INPROC_ADAPTER, "served": spec.policy, "policy_device": "cpu"}
    return {"key": model_key(spec), "label": model_key(spec), "note": f"strategy {spec.strategy}", "policy": policy}


def run_key(spec: RunSpec, git_sha: str) -> str:
    blob = json.dumps({**asdict(spec), "flags": dict(sorted(spec.flags.items())), "sha": git_sha}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _out(cfg: HarnessConfig, run_id: str, attempt: int) -> tuple[str, Path]:
    """Each attempt gets its own output directory: DexBench refuses one that already holds a run."""
    rel = f"runs/{run_id}/a{attempt}"
    return f"{cfg.container_out_root}/{rel}", cfg.host_out_root / rel


def _wants_astra(spec: RunSpec) -> bool:
    return spec.path == "registered" or bool(spec.flags.get("astra"))


def build_argv(spec: RunSpec, cfg: HarnessConfig, run_id: str, git_sha: str, attempt: int = 1) -> list[str]:
    out_c, _ = _out(cfg, run_id, attempt)
    env = ["-e", f"DEXBENCH_TRACE_PATH={out_c}/policy_trace.jsonl", "-e", f"DEXBENCH_RUN_ID={run_id}",
           "-e", f"ASTRA_LEDGER_PATH={cfg.container_out_root}/{ASTRA_LEDGER}",
           "-e", f"DEXBENCH_STRATEGY_FLAGS={json.dumps(dict(spec.flags), sort_keys=True)}"]
    if spec.path == "server":
        env += ["-e", TOKEN_ENV]
    if _wants_astra(spec) and spec.path != "server" and os.environ.get("OPENAI_API_KEY"):
        env += ["-e", "OPENAI_API_KEY"]
    if spec.path != "server":  # path B's server gets these through server_env; names only, values from the env
        env += [a for k in sorted(os.environ) if k.startswith("ASTRA_") and k != "ASTRA_LEDGER_PATH" for a in ("-e", k)]
    bench = ["scripts/evaluation/run_benchmark_cell.py", "--task", spec.task, "--cell", spec.cell,
             "--model", model_key(spec), "--version", cfg.version]
    entry = model_entry(spec, cfg)
    if entry is not None:
        bench += ["--model-entry", json.dumps(entry)]
    if spec.path == "registered":
        bench += ["--set", f"cost_budget_usd={spec.cost_budget_usd}",
                  "--set", f"cost_ledger_path={out_c}/astra_cost_ledger.jsonl"]
    elif spec_slices(spec) is not None:
        bench += ["--slices", json.dumps(spec_slices(spec))]
    bench += ["--checkpoint", git_sha, "--output", out_c, "--", "--viz", "none"]
    if spec.path == "inproc":  # prepend our code to the container's own PYTHONPATH
        code = f"{cfg.container_out_root}/code/{git_sha}"
        command = ["/bin/sh", "-c", f'PYTHONPATH={shlex.quote(code)}:"$PYTHONPATH" exec /isaac-sim/python.sh '
                   + shlex.join(bench)]
    else:
        command = ["/isaac-sim/python.sh", *bench]
    return [*shlex.split(cfg.docker_bin), "exec", *cfg.exec_opts(), *env, "-w", cfg.repo_in_container, cfg.container,
            *command]


def parse_rows(arena_dir: Path, order: list[str] | None = None) -> list[dict]:
    """Episodes Arena appended to ``<arena>/<run>/episode_results*.jsonl``: torn lines skipped, one row per
    (run, index) (the last one), Runs in ``order`` first (the order they ran), then the rest by name."""
    if not arena_dir.is_dir():
        return []
    runs = sorted(p.name for p in arena_dir.iterdir() if p.is_dir())
    runs.sort(key=lambda r: (order.index(r) if order and r in order else len(order or []), r))
    rows: list[dict] = []
    for run in runs:
        seen: dict[Any, dict] = {}
        for path in sorted((arena_dir / run).glob("episode_results*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    success = record.get("success")
                    seen[record.get("replay_source_record_index")] = {
                        "run": run, "index": record.get("replay_source_record_index"),
                        "success": None if success is None else bool(success), **bench_outcome(record)}
        rows += list(seen.values())
    return rows


L2_STAGES = {"object_lifted": "LIFTED", "package_clear_of_cage": "CLEAR_OF_CAGE",
             "box_over_conveyor": "OVER_CONVEYOR", "object_settled_on_conveyor": "PLACED"}
"""l2's progress predicates (``tasks/lift_to_conveyor.py``) in order. LIFTED is a 2 cm rise, not proof of a grasp."""


def bench_outcome(record: dict) -> dict:
    """What the benchmark itself recorded, not what the policy said: ``terminated_by`` ("success", "time_out",
    "object_dropped", ... joined by "+"), ``bench_stage`` (the furthest l2 stage, or the last predicate name of another
    task; "NONE" when progress was recorded and nothing was reached) and ``bench_steps`` (first step of each stage).
    Keys only for what the row has, so rows without these fields (old runs, fixtures) stay as they were."""
    out: dict[str, Any] = {}
    term = record.get("terminated_by")
    if isinstance(term, list):
        out["terminated_by"] = "+".join(str(t) for t in term) or "none"
    progress = record.get("progress")
    if isinstance(progress, dict):
        steps: dict[str, int] = {}
        for e in progress.get("events") or []:
            if not isinstance(e, dict) or e.get("criteria_name") == "success":
                continue
            raw = e.get("predicate_name")
            if not isinstance(raw, str):
                continue
            # Arena writes a repr, e.g. "object_lifted(min_height_gain_m=0.02)" or a wrapper around it
            name = next((stage for fn, stage in L2_STAGES.items() if fn in raw), raw.split("(")[0])
            if name not in steps:
                steps[name] = e.get("step")
        order = list(L2_STAGES.values())
        known = [n for n in steps if n in order]
        out["bench_stage"] = (max(known, key=order.index) if known else
                              (list(steps)[-1] if steps else "NONE"))
        out["bench_steps"] = steps
    return out


def read_trace(path: Path) -> dict[int, dict]:
    """``{episode: {"stage": last stage reached, "failure_type": first failure}}``; malformed lines are skipped."""
    out: dict[int, dict] = {}
    if not path.is_file():
        return out
    for line in path.read_text(errors="replace").splitlines():
        try:
            e = json.loads(line)
            episode = int(e["episode"])
            stage, event, ftype = e.get("stage"), e.get("event"), e.get("failure_type")
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        ep = out.setdefault(episode, {"stage": None, "failure_type": None})
        if isinstance(stage, str):
            ep["stage"] = stage
        if event == "fail" and ep["failure_type"] is None:
            ep["failure_type"] = ftype if isinstance(ftype, str) else "unknown"
    return out


def _with_unrun(rows: list[dict], spec: RunSpec) -> list[dict]:
    slices = spec_slices(spec)
    if slices is None:
        missing = planned_rows(spec.tier, spec.path, spec.slices) - len(rows)
        return rows + [{"run": None, "index": None, "success": None}] * max(0, missing)
    out = []
    for run, (a, b) in slices.items():
        mine = [r for r in rows if r["run"] == run][: b - a]
        out += mine + [{"run": run, "index": None, "success": None}] * max(0, (b - a) - len(mine))
    return out


def failures_markdown(rows: list[dict]) -> str:
    done = [r for r in rows if r.get("success") is not None]
    bench = Counter((r.get("bench_stage") or "?", r.get("terminated_by") or "?")
                    for r in done if r["success"] is False and ("bench_stage" in r or "terminated_by" in r))
    fails = Counter((r.get("failure_type") or "unknown", r.get("stage") or "UNKNOWN")
                    for r in done if r["success"] is False)
    lines = [f"successes {sum(1 for r in done if r['success'] is True)} / completed {len(done)} / planned {len(rows)}; "
             f"not run: {len(rows) - len(done)}", ""]
    if bench:
        lines += ["Benchmark record (ground truth): furthest stage the box reached and why the episode ended",
                  "", "| bench_stage | terminated_by | count |", "|---|---|---|"]
        lines += [f"| {st} | {t} | {n} |" for (st, t), n in bench.most_common()]
        lines += ["", "Policy self-report (trace; reference only)", ""]
    lines += ["| failure_type | last stage | count |", "|---|---|---|"]
    lines += [f"| {ft} | {st} | {n} |" for (ft, st), n in fails.most_common()]
    lines += ["", "| run | index | success | bench_stage | terminated_by | bench_steps | stage | failure_type |",
              "|---|---|---|---|---|---|---|---|"]
    lines += [f"| {r.get('run')} | {r.get('index')} | {r.get('success')} | {r.get('bench_stage')} | "
              f"{r.get('terminated_by')} | {json.dumps(r.get('bench_steps')) if r.get('bench_steps') else ''} | "
              f"{r.get('stage')} | {r.get('failure_type')} |" for r in rows]
    return "\n".join(lines) + "\n"


def _ledger(cfg: HarnessConfig, tier: str) -> Path:
    return cfg.results_dir / ("holdout.jsonl" if tier in HIDDEN_TIERS else "dev.jsonl")


def _cached(cfg: HarnessConfig, tier: str, key: str) -> dict | None:
    path = _ledger(cfg, tier)
    if not path.is_file():
        return None
    for line in reversed(path.read_text().splitlines()):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("run_key") == key and rec.get("status") == "ok":
            return rec
    return None


def server_env(spec: RunSpec, base: Mapping[str, str], extra: Mapping[str, str]) -> dict[str, str]:
    """The host policy server runs the agent's code: give it only what it needs (no unrelated secrets)."""
    env = {k: base[k] for k in SERVER_ENV_KEEP if k in base}
    env.update({k: v for k, v in base.items() if k.startswith("ASTRA_")})
    if spec.flags.get("astra") and base.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = base["OPENAI_API_KEY"]
    env.update(extra)
    return env


class _Server:
    """The kit's policy server on the host (path B), a throwaway token in a private temp file, output to a log file."""

    def __init__(self, spec: RunSpec, cfg: HarnessConfig, token: str, env: dict, log: Path):
        self.dir = tempfile.mkdtemp(prefix="dexbench-token-")
        self.proc = None
        try:
            token_file = Path(self.dir) / "token"
            token_file.touch(mode=0o600)
            token_file.write_text(token)
            argv = [cfg.python_bin, "-m", "dexbench_policy_server", "--policy", spec.policy,
                    "--port", str(cfg.server_port), "--host", cfg.server_bind_host or cfg.server_host, "--token-file", str(token_file)]
            log.parent.mkdir(parents=True, exist_ok=True)
            self.log = open(log, "w")
            self.proc = subprocess.Popen(argv, cwd=cfg.repo, stdout=self.log, stderr=subprocess.STDOUT, env=env)
            deadline = time.time() + 120
            while time.time() < deadline and self.proc.poll() is None:
                if "Server ready" in log.read_text(errors="replace"):
                    return
                time.sleep(0.2)
            raise RuntimeError(f"policy server did not print its ready line (see {log})")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if getattr(self, "log", None):
            self.log.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def _kill_in_container(cfg: HarnessConfig, run_id: str) -> None:
    for signal in ("-TERM", "-KILL"):
        try:
            subprocess.run([*shlex.split(cfg.docker_bin), "exec", cfg.container, "pkill", signal, "-f", run_id],
                           check=False, capture_output=True, timeout=15)
        except subprocess.TimeoutExpired:
            pass
        time.sleep(2 if signal == "-TERM" else 0)


STOP = threading.Event()  # set on SIGTERM (the conductor stopping this run): kill the benchmark, keep the record
ACTIVE = "active_eval.json"  # runs/ marker the conductor reads: which run is in flight, and its pid


def _attempt(spec: RunSpec, cfg: HarnessConfig, run_id: str, sha: str, attempt: int) -> tuple[str, str]:
    token = secrets.token_hex(16)
    _, out_h = _out(cfg, run_id, attempt)
    out_h.mkdir(parents=True, exist_ok=True)
    extra = {"DEXBENCH_RUN_ID": run_id, "DEXBENCH_TRACE_PATH": str(out_h / "policy_trace.jsonl"),
             "ASTRA_LEDGER_PATH": str(cfg.host_out_root / ASTRA_LEDGER),
             "DEXBENCH_STRATEGY_FLAGS": json.dumps(dict(spec.flags), sort_keys=True)}
    run_dir = cfg.runs_dir / run_id
    server = None
    if spec.path == "server":
        env = server_env(spec, os.environ, {**extra, "PYTHONPATH": str(cfg.repo)})
        server = _Server(spec, cfg, token, env, run_dir / f"server_a{attempt}.log")
    try:
        docker_env = {**os.environ, TOKEN_ENV: token} if spec.path == "server" else dict(os.environ)
        with open(run_dir / f"container_a{attempt}.log", "w") as log:
            proc = subprocess.Popen(build_argv(spec, cfg, run_id, sha, attempt), env=docker_env,
                                    stdout=log, stderr=subprocess.STDOUT)
            start = time.time()
            while proc.poll() is None:
                if STOP.is_set():
                    proc.kill()
                    proc.wait(timeout=10)
                    _kill_in_container(cfg, run_id)
                    return "timeout", "stopped by the conductor"
                if time.time() - start > spec.timeout_s:
                    proc.kill()
                    proc.wait(timeout=10)
                    _kill_in_container(cfg, run_id)
                    return "timeout", f"killed after {spec.timeout_s}s"
                time.sleep(0.2)
        return ("ok", "") if proc.returncode == 0 else ("infra_fail", f"exit {proc.returncode}")
    finally:
        if server:
            server.close()


def _progress(stop: threading.Event, run_id: str, every: float, start: float) -> None:
    while not stop.wait(every):
        print(f"[harness.run] {run_id} still running, {int(time.time() - start)}s", flush=True)


def _prepare_code(cfg: HarnessConfig, sha: str) -> None:
    """A clean copy of ``policy/`` and ``harness/`` at ``sha`` for the container (rebuilt every run)."""
    code = cfg.host_out_root / "code" / sha
    shutil.rmtree(code, ignore_errors=True)
    code.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(cfg.repo), "archive", "--format=tar", sha, "policy", "harness"],
                             check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(code)], input=archive, check=True)


def run_cell(spec: RunSpec, cfg: HarnessConfig, fresh: bool = False) -> RunRecord:
    """One evaluation. ``fresh`` runs it even when the same strategy, tier and commit already have an ok record."""
    allowed = guard.allowed_paths(spec.strategy)
    run_id = now_kst().strftime("%Y%m%d-%H%M%S") + f"-{secrets.token_hex(2)}-{spec.strategy}-{spec.tier}"
    run_dir = cfg.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    started, t0 = now_kst().isoformat(timespec="seconds"), time.time()
    attempts, status, note, sha, key, undone = 0, "infra_fail", "", "unknown", "", []
    rows: list[dict] = []
    active = cfg.runs_dir / ACTIVE
    active.write_text(json.dumps({"pid": os.getpid(), "run_id": run_id, "strategy": spec.strategy}))
    try:
        undone = guard.revert_outside(cfg.repo, allowed)
        sha = guard.snapshot(cfg.repo, allowed, f"run {run_id}")
        key = run_key(spec, sha)
        cached = None if fresh else _cached(cfg, spec.tier, key)
        if cached:
            shutil.rmtree(run_dir, ignore_errors=True)
            active.unlink(missing_ok=True)
            return RunRecord(**{**cached, "note": f"cached: {cached['run_id']} already ran this key"})
        if spec.path == "inproc":
            _prepare_code(cfg, sha)
        stop = threading.Event()
        threading.Thread(target=_progress, args=(stop, run_id, cfg.progress_every_s, t0), daemon=True).start()
        order = list(spec_slices(spec) or {}) if spec.path != "registered" else None
        done: list[dict] = []
        try:
            while attempts < 2:
                attempts += 1
                try:
                    status, note = _attempt(spec, cfg, run_id, sha, attempts)
                except Exception as error:  # the server, docker or the filesystem failed
                    status, note = "infra_fail", repr(error)
                out_h = _out(cfg, run_id, attempts)[1]
                done = parse_rows(out_h / "arena", order)
                if status == "infra_fail" and not done and attempts < 2 and not STOP.is_set():
                    continue
                break
        finally:
            stop.set()
        trace = read_trace(out_h / "policy_trace.jsonl")
        for i, row in enumerate(done):
            row.update(trace.get(i, {"stage": None, "failure_type": None}))
        rows = _with_unrun(done, spec)
        completed = sum(r["success"] is not None for r in rows)
        if status == "ok" and completed < len(rows):
            status = "incomplete" if completed else "infra_fail"
            note = note or f"{completed} of {len(rows)} rows ran"
        if spec.tier not in HIDDEN_TIERS:
            try:
                if not run_frames(out_h / "arena", run_dir / "frames"):  # say why runs/<id>/frames is missing
                    with contextlib.suppress(OSError):
                        (run_dir / "frames_error.txt").write_text("no frames: no readable *.mp4 under the arena output")
            except Exception as error:  # frames are a convenience; never fail a run over them
                (run_dir / "frames_error.txt").write_text(repr(error))
    except Exception as error:  # anything unexpected still leaves a ledger line
        status, note = "infra_fail", f"harness error: {error!r}"
        rows = rows or _with_unrun([], spec)
    for row in rows:
        row.setdefault("stage", None)
        row.setdefault("failure_type", None)
    if undone:
        note = (note + "; " if note else "") + "guard reverted: " + " ".join(undone)
    astra_calls, astra_usd = Ledger(cfg.host_out_root / ASTRA_LEDGER).run_totals(run_id)
    rec = RunRecord(run_key=key, run_id=run_id, spec={**asdict(spec), "flags": dict(spec.flags)}, git_sha=sha,
                    started=started, wall_s=round(time.time() - t0, 1), status=status, attempts=attempts,
                    planned=len(rows), completed=sum(r["success"] is not None for r in rows),
                    successes=sum(r["success"] is True for r in rows), rows=rows,
                    out_dir=str(cfg.host_out_root / "runs" / run_id), note=note,
                    astra_calls=astra_calls, astra_usd=round(astra_usd, 4),
                    task=spec.task, tier=spec.tier, strategy=spec.strategy)
    (run_dir / "failures.md").write_text(failures_markdown(rows))
    if is_valid_dev(rec):
        previous = [r["successes"] for r in _records(_ledger(cfg, spec.tier))
                    if r.get("strategy") == spec.strategy and is_valid_dev(r) and r.get("task") == spec.task]
        if not previous or rec.successes > max(previous):
            try:
                tagged = "tagged " + guard.tag_best(cfg.repo, spec.strategy, sha)
            except Exception as error:  # the ledger line matters more than the tag
                tagged = f"best tag failed: {error!r}"
            rec.note = (rec.note + "; " if rec.note else "") + tagged
    guard.append_ledger(cfg.repo, _ledger(cfg, spec.tier), json.dumps(asdict(rec), ensure_ascii=False))
    active.unlink(missing_ok=True)
    return rec


def is_valid_dev(rec) -> bool:
    get = rec.get if isinstance(rec, dict) else lambda k, d=None: getattr(rec, k, d)
    return get("tier") == "dev" and get("planned") == 10 and get("completed") == 10 and get("status") == "ok"


def _records(path: Path) -> list[dict]:
    out = []
    for line in path.read_text().splitlines() if path.is_file() else []:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def config_from_env(repo: Path) -> HarnessConfig:
    """Site settings from ``harness.toml`` at the repo root (written on site), else environment variables."""
    conf = tomllib.loads((repo / "harness.toml").read_text()) if (repo / "harness.toml").is_file() else {}
    get = lambda k, d=None: conf.get(k, os.environ.get(f"HARNESS_{k.upper()}", d))  # noqa: E731
    return HarnessConfig(repo=repo, container=get("container", "dexbench"),
                         repo_in_container=get("repo_in_container", "/workspaces/dexbench_arena"),
                         host_out_root=Path(get("host_out_root", str(repo / "outputs"))),
                         container_out_root=get("container_out_root", "/workspaces/dexbench_arena/outputs/ours"),
                         docker_bin=get("docker_bin", "docker"), server_host=get("server_host", "127.0.0.1"),
                         server_port=int(get("server_port", 5899)), exec_user=get("exec_user"),
                         exec_home=get("exec_home"), server_bind_host=get("server_bind_host"))


def too_late(repo: Path, spec: RunSpec, now: datetime | None = None) -> str | None:
    """Why a run must not start: its estimated end (rows x sec_per_episode x 1.2 + 2 min, x1.5 for S3) is past the
    strategy deadline or the freeze in ``runs/conductor_state.json``. None when it fits or no conductor runs."""
    from harness.conductor import run_minutes, sec_ep_for
    state_path, report_path = repo / "runs" / "conductor_state.json", repo / "runs" / "onsite" / "report.json"
    if not state_path.is_file():
        return None
    try:
        state = json.loads(state_path.read_text())
        sec_ep = float(state.get("sec_per_episode") or (json.loads(report_path.read_text()).get(
            "sec_per_episode", 120) if report_path.is_file() else 120.0))
        limits = [datetime.fromisoformat(state[k]) for k in ("deadline_at", "freeze_at") if state.get(k)]
    except (ValueError, TypeError, OSError):
        return None
    now = now or now_kst()
    if state.get("strategy") not in (None, spec.strategy) or not limits or \
            any(limit.date() != now.date() for limit in limits):  # another day's (rehearsal) state
        return None
    from datetime import timedelta
    end = now + timedelta(minutes=run_minutes(planned_rows(spec.tier, spec.path, spec.slices),
                                                             sec_ep_for(spec.strategy, sec_ep)))
    limit = min(limits)
    return f"estimated end {end:%H:%M} is after {limit:%H:%M}" if end > limit else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--strategy", required=True)
    p.add_argument("--tier", required=True, choices=list(SLICES))
    p.add_argument("--task", default="l2")
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--i-am-human", action="store_true", help="required for holdout and full")
    p.add_argument("--fresh", action="store_true", help="run even if this commit already has an ok record (site checks)")
    args = p.parse_args(argv)
    if args.tier in HIDDEN_TIERS and not args.i_am_human:
        p.error(f"--tier {args.tier} is for the final evaluation by a person (--i-am-human)")
    try:
        spec = load_spec(args.repo, args.strategy, args.tier, task=args.task)
    except (ValueError, OSError, KeyError) as error:
        p.error(str(error))
    if args.tier not in HIDDEN_TIERS:
        late = too_late(args.repo, spec)
        if late:
            print(f"[harness.run] not started: {late}. Write HANDOFF.md instead (AGENTS.md 8).", flush=True)
            return 3
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    signal.signal(signal.SIGHUP, lambda *_: STOP.set())  # its terminal (the agent's session) went away
    rec = run_cell(spec, config_from_env(args.repo), fresh=args.fresh)
    hidden = rec.tier in HIDDEN_TIERS
    print(json.dumps({k: getattr(rec, k) for k in ("run_id", "status", "planned", "completed", "successes", "note")}
                     if not hidden else {"run_id": rec.run_id, "status": rec.status}, ensure_ascii=False))
    if not hidden:
        print(f"failures: runs/{rec.run_id}/failures.md")
    return 0 if rec.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
