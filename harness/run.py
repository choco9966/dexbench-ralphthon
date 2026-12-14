"""Run one strategy on one tier of rows through DexBench's run_benchmark_cell.py and append it to a ledger.

    uv run python -m harness.run --strategy s1-skills --tier smoke
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shlex
import shutil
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
from harness.frames import run_frames

Tier = Literal["smoke", "dev", "dev-ext", "holdout", "full"]
SLICES: dict[str, dict[str, list[int]] | None] = {
    "smoke": {"train_0": [10, 11], "train_1": [10, 11]},
    "dev": {"train_0": [10, 15], "train_1": [10, 15]},
    "dev-ext": {"train_0": [15, 20], "train_1": [15, 20]},
    "holdout": {"train_0": [0, 10], "train_1": [0, 10]},
    "full": None,
}
HIDDEN_TIERS = ("holdout", "full")
FULL_ROWS = 60
PILOT_ROWS = 20
TOKEN_ENV = "DEXBENCH_POLICY_API_TOKEN"
TOKEN_PLACEHOLDER = "${oc.env:DEXBENCH_POLICY_API_TOKEN,null}"
SERVER_CLIENT = "dexbench_arena_cosmos.policy.cosmos3_joint_policy.Cosmos3JointPolicy"
ASTRA_LEDGER = "astra_ledger.jsonl"   # under the mounted outputs root, shared by host and container
STAGES = ("APPROACH", "GRASP", "LIFT_VERIFY", "EXTRACT", "TRANSFER", "LOWER", "SETTLE")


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
    path: Literal["server", "inproc", "registered"]
    policy: str | None                 # server: kit --policy module:Class; inproc: client class path
    registered_model: str | None
    flags: Mapping[str, Any]
    timeout_s: int
    cost_budget_usd: float | None = None


@dataclass
class RunRecord:
    run_key: str
    run_id: str
    spec: dict
    git_sha: str
    started: str
    wall_s: float
    status: Literal["ok", "infra_fail", "policy_error", "timeout", "budget_exhausted"]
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


def load_spec(repo: Path, strategy: str, tier: str, task: str = "l2", cell: str = "train",
              timeout_s: int | None = None) -> RunSpec:
    conf = tomllib.loads((repo / "strategies" / strategy / "strategy.toml").read_text())
    path = conf["path"]
    rows = planned_rows(tier, path)
    default_timeout = int(conf["timeout_min"] * 60) if "timeout_min" in conf else rows * 300 + 600
    return RunSpec(strategy=strategy, task=task, cell=cell, tier=tier, path=path, policy=conf.get("policy"),
                   registered_model=conf.get("registered_model"), flags=dict(conf.get("flags", {})),
                   timeout_s=timeout_s or default_timeout, cost_budget_usd=conf.get("cost_budget_usd"))


def planned_rows(tier: str, path: str) -> int:
    if path == "registered":
        return PILOT_ROWS
    slices = SLICES[tier]
    return FULL_ROWS if slices is None else sum(b - a for a, b in slices.values())


def model_key(spec: RunSpec) -> str:
    return spec.registered_model if spec.path == "registered" else f"ours-{spec.strategy}"


def model_entry(spec: RunSpec, cfg: HarnessConfig) -> dict | None:
    if spec.path == "registered":
        return None
    if spec.path == "server":
        policy = {"type": SERVER_CLIENT, "remote_url": f"http://{cfg.server_host}:{cfg.server_port}",
                  "remote_api_token": TOKEN_PLACEHOLDER, "policy_device": "cpu"}
    else:
        policy = {"type": spec.policy, "flags": dict(spec.flags)}
    return {"key": model_key(spec), "label": model_key(spec), "note": f"strategy {spec.strategy}", "policy": policy}


def run_key(spec: RunSpec, git_sha: str) -> str:
    blob = json.dumps({**asdict(spec), "flags": dict(sorted(spec.flags.items())), "sha": git_sha}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _paths(cfg: HarnessConfig, run_id: str) -> tuple[str, Path]:
    return f"{cfg.container_out_root}/runs/{run_id}", cfg.host_out_root / "runs" / run_id


def build_argv(spec: RunSpec, cfg: HarnessConfig, run_id: str, git_sha: str) -> list[str]:
    out_c, _ = _paths(cfg, run_id)
    env = ["-e", TOKEN_ENV, "-e", f"DEXBENCH_TRACE_PATH={out_c}/policy_trace.jsonl", "-e", f"DEXBENCH_RUN_ID={run_id}",
           "-e", f"ASTRA_LEDGER_PATH={cfg.container_out_root}/{ASTRA_LEDGER}"]
    if os.environ.get("OPENAI_API_KEY"):
        env += ["-e", "OPENAI_API_KEY"]
    if spec.path == "inproc":
        env += ["-e", f"PYTHONPATH={cfg.container_out_root}/code/{git_sha}"]
    argv = [*shlex.split(cfg.docker_bin), "exec", *env, "-w", cfg.repo_in_container, cfg.container,
            "/isaac-sim/python.sh", "scripts/evaluation/run_benchmark_cell.py",
            "--task", spec.task, "--cell", spec.cell, "--model", model_key(spec), "--version", cfg.version]
    entry = model_entry(spec, cfg)
    if entry is not None:
        argv += ["--model-entry", json.dumps(entry)]
    if spec.path == "registered":
        argv += ["--set", f"cost_budget_usd={spec.cost_budget_usd}",
                 "--set", f"cost_ledger_path={out_c}/astra_cost_ledger.jsonl"]
    elif SLICES[spec.tier] is not None:
        argv += ["--slices", json.dumps(SLICES[spec.tier])]
    argv += ["--checkpoint", git_sha, "--output", out_c, "--", "--viz", "none"]
    return argv


def parse_rows(arena_dir: Path) -> list[dict]:
    """Episodes Arena appended to ``<arena>/<run>/episode_results*.jsonl`` (one line each; torn lines skipped)."""
    rows = []
    for run_dir in sorted(p for p in arena_dir.iterdir() if p.is_dir()) if arena_dir.is_dir() else []:
        for path in sorted(run_dir.glob("episode_results*.jsonl")):
            for line in path.read_text().splitlines():
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    rows.append({"run": run_dir.name, "index": record.get("replay_source_record_index"),
                                 "success": record.get("success")})
    return rows


def read_trace(path: Path) -> dict[int, dict]:
    """``{episode: {"stage": last stage reached, "failure_type": first failure}}`` from the policy's trace."""
    out: dict[int, dict] = {}
    if not path.is_file():
        return out
    for line in path.read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        ep = out.setdefault(int(e.get("episode", 0)), {"stage": None, "failure_type": None})
        ep["stage"] = e.get("stage") or ep["stage"]
        if e.get("event") == "fail" and ep["failure_type"] is None:
            ep["failure_type"] = e.get("failure_type") or "unknown"
    return out


def _with_unrun(rows: list[dict], spec: RunSpec) -> list[dict]:
    slices = None if spec.path == "registered" else SLICES[spec.tier]
    if slices is None:
        missing = planned_rows(spec.tier, spec.path) - len(rows)
        return rows + [{"run": None, "index": None, "success": None}] * max(0, missing)
    out = []
    for run, (a, b) in slices.items():
        mine = [r for r in rows if r["run"] == run]
        out += mine + [{"run": run, "index": None, "success": None}] * max(0, (b - a) - len(mine))
    return out


def failures_markdown(rows: list[dict]) -> str:
    done = [r for r in rows if r.get("success") is not None]
    fails = Counter((r.get("failure_type") or "unknown", r.get("stage") or "UNKNOWN")
                    for r in done if not r["success"])
    lines = [f"successes {sum(1 for r in done if r['success'])} / completed {len(done)} / planned {len(rows)}; "
             f"not run: {len(rows) - len(done)}", "", "| failure_type | last stage | count |", "|---|---|---|"]
    lines += [f"| {ft} | {st} | {n} |" for (ft, st), n in fails.most_common()]
    lines += ["", "| run | index | success | stage | failure_type |", "|---|---|---|---|---|"]
    lines += [f"| {r.get('run')} | {r.get('index')} | {r.get('success')} | {r.get('stage')} | {r.get('failure_type')} |"
              for r in rows]
    return "\n".join(lines) + "\n"


def _ledger(cfg: HarnessConfig, tier: str) -> Path:
    return cfg.results_dir / ("holdout.jsonl" if tier in HIDDEN_TIERS else "dev.jsonl")


def _cached(cfg: HarnessConfig, tier: str, key: str) -> dict | None:
    path = _ledger(cfg, tier)
    if not path.is_file():
        return None
    for line in reversed(path.read_text().splitlines()):
        rec = json.loads(line)
        if rec["run_key"] == key and rec["status"] == "ok":
            return rec
    return None


class _Server:
    """The kit's policy server on the host (path B), with a throwaway token in a private temp file."""

    def __init__(self, spec: RunSpec, cfg: HarnessConfig, token: str, env: dict):
        self.dir = tempfile.mkdtemp(prefix="dexbench-token-")
        token_file = Path(self.dir) / "token"
        token_file.touch(mode=0o600)
        token_file.write_text(token)
        argv = [cfg.python_bin, "-m", "dexbench_policy_server", "--policy", spec.policy, "--port", str(cfg.server_port),
                "--host", cfg.server_host, "--token-file", str(token_file),
                "--option", f"flags={json.dumps(dict(spec.flags))}"]
        self.proc = subprocess.Popen(argv, cwd=cfg.repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     env=env)
        deadline = time.time() + 120
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if line.startswith("Server ready"):
                return
            if not line and self.proc.poll() is not None:
                break
        self.close()
        raise RuntimeError("policy server did not print its ready line")

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        shutil.rmtree(self.dir, ignore_errors=True)


def _attempt(spec: RunSpec, cfg: HarnessConfig, run_id: str, sha: str) -> tuple[str, str]:
    token = secrets.token_hex(16)
    _, out_h = _paths(cfg, run_id)
    env = {**os.environ, TOKEN_ENV: token, "DEXBENCH_RUN_ID": run_id,
           "DEXBENCH_TRACE_PATH": str(out_h / "policy_trace.jsonl"),
           "ASTRA_LEDGER_PATH": str(cfg.host_out_root / ASTRA_LEDGER)}
    server = _Server(spec, cfg, token, env) if spec.path == "server" else None
    try:
        proc = subprocess.Popen(build_argv(spec, cfg, run_id, sha), env=env,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        start = time.time()
        while proc.poll() is None:
            if time.time() - start > spec.timeout_s:
                proc.kill()
                subprocess.run([*shlex.split(cfg.docker_bin), "exec", cfg.container, "pkill", "-f", run_id],
                               env=env, check=False, capture_output=True)
                return "timeout", f"killed after {spec.timeout_s}s"
            time.sleep(0.2)
        return ("ok", "") if proc.returncode == 0 else ("infra_fail", f"exit {proc.returncode}")
    finally:
        if server:
            server.close()


def _progress(stop: threading.Event, run_id: str, every: float, start: float) -> None:
    while not stop.wait(every):
        print(f"[harness.run] {run_id} still running, {int(time.time() - start)}s", flush=True)


def run_cell(spec: RunSpec, cfg: HarnessConfig) -> RunRecord:
    allowed = guard.allowed_paths(spec.strategy)
    undone = guard.revert_outside(cfg.repo, allowed)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + f"-{spec.strategy}-{spec.tier}"
    sha = guard.snapshot(cfg.repo, allowed, f"run {run_id}")
    key = run_key(spec, sha)
    cached = _cached(cfg, spec.tier, key)
    if cached:
        return RunRecord(**{**cached, "note": f"cached: {cached['run_id']} already ran this key"})
    if spec.path == "inproc":
        code = cfg.host_out_root / "code" / sha
        if not code.exists():
            shutil.copytree(cfg.repo / "policy", code / "policy")
    started, t0 = datetime.now().isoformat(timespec="seconds"), time.time()
    stop = threading.Event()
    threading.Thread(target=_progress, args=(stop, run_id, cfg.progress_every_s, t0), daemon=True).start()
    attempts, status, note = 0, "infra_fail", ""
    out_c, out_h = _paths(cfg, run_id)
    try:
        while attempts < 2:
            attempts += 1
            try:
                status, note = _attempt(spec, cfg, run_id, sha)
            except RuntimeError as error:
                status, note = "infra_fail", str(error)
            done = parse_rows(out_h / "arena")
            if status == "infra_fail" and not done and attempts < 2:
                continue
            break
    finally:
        stop.set()
    if status == "ok" and not done:
        status, note = "infra_fail", "no episode results"
    trace = read_trace(out_h / "policy_trace.jsonl")
    for i, row in enumerate(done):
        row.update(trace.get(i, {"stage": None, "failure_type": None}))
    rows = _with_unrun(done, spec)
    for row in rows:
        row.setdefault("stage", None)
        row.setdefault("failure_type", None)
    if undone:
        note = (note + "; " if note else "") + "guard reverted: " + " ".join(undone)
    astra_calls, astra_usd = Ledger(cfg.host_out_root / ASTRA_LEDGER).run_totals(run_id)
    rec = RunRecord(run_key=key, run_id=run_id, spec={**asdict(spec), "flags": dict(spec.flags)}, git_sha=sha,
                    started=started, wall_s=round(time.time() - t0, 1), status=status, attempts=attempts,
                    planned=len(rows), completed=sum(r["success"] is not None for r in rows),
                    successes=sum(r["success"] is True for r in rows), rows=rows, out_dir=str(out_h), note=note,
                    astra_calls=astra_calls, astra_usd=round(astra_usd, 4),
                    task=spec.task, tier=spec.tier, strategy=spec.strategy)
    run_dir = cfg.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "failures.md").write_text(failures_markdown(rows))
    if spec.tier not in HIDDEN_TIERS:
        try:
            run_frames(out_h / "arena", run_dir / "frames")
        except Exception as error:  # frames are a convenience; never fail a run over them
            (run_dir / "frames_error.txt").write_text(repr(error))
    guard.append_ledger(cfg.repo, _ledger(cfg, spec.tier), json.dumps(asdict(rec), ensure_ascii=False))
    return rec


def config_from_env(repo: Path) -> HarnessConfig:
    """Site settings from ``harness.toml`` at the repo root (written on site), else environment variables."""
    conf = tomllib.loads((repo / "harness.toml").read_text()) if (repo / "harness.toml").is_file() else {}
    get = lambda k, d=None: conf.get(k, os.environ.get(f"HARNESS_{k.upper()}", d))  # noqa: E731
    return HarnessConfig(repo=repo, container=get("container", "dexbench"),
                         repo_in_container=get("repo_in_container", "/workspace/DexBench"),
                         host_out_root=Path(get("host_out_root", str(repo / "outputs"))),
                         container_out_root=get("container_out_root", "/workspace/DexBench/outputs/ours"),
                         docker_bin=get("docker_bin", "docker"), server_port=int(get("server_port", 5899)))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--strategy", required=True)
    p.add_argument("--tier", required=True, choices=list(SLICES))
    p.add_argument("--task", default="l2")
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--i-am-human", action="store_true", help="required for holdout and full")
    args = p.parse_args(argv)
    if args.tier in HIDDEN_TIERS and not args.i_am_human:
        p.error(f"--tier {args.tier} is for the final evaluation by a person (--i-am-human)")
    rec = run_cell(load_spec(args.repo, args.strategy, args.tier, task=args.task), config_from_env(args.repo))
    hidden = rec.tier in HIDDEN_TIERS
    print(json.dumps({k: getattr(rec, k) for k in ("run_id", "status", "planned", "completed", "successes", "note")}
                     if not hidden else {"run_id": rec.run_id, "status": rec.status}, ensure_ascii=False))
    if not hidden:
        print(f"failures: runs/{rec.run_id}/failures.md")
    return 0 if rec.status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
