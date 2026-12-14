"""Site gates G1–G5 (``scripts/onsite_check.sh``): each prints PASS/FAIL, and ``runs/onsite/report.json`` keeps
them with what the conductor needs (``sec_per_episode``, ``policy_path``, ``astra_ok``)."""
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import time
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from harness.astra import call_astra
from harness.budget import Ledger
from harness.clock import now_kst
from harness.run import ASTRA_LEDGER, HarnessConfig, RunRecord, config_from_env, load_spec, run_cell

STARTUP_S = 120  # what harness.queue.estimate_s adds per run; taken off the smoke's wall time
GPU_NAMES = ("RTX", "L40")
G5_TOOL = {"type": "function", "name": "ready", "description": "Say you are ready.",
           "parameters": {"type": "object", "properties": {"ready": {"type": "boolean"}}, "required": ["ready"],
                          "additionalProperties": False}}

Runner = Callable[[str], RunRecord]


def _sh(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=120)


def g1(cfg: HarnessConfig, sh=_sh) -> dict:
    docker = shlex.split(cfg.docker_bin)
    gpu = sh(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    running = sh([*docker, "inspect", "-f", "{{.State.Running}}", cfg.container])
    rows = sh([*docker, "exec", *cfg.exec_opts(), cfg.container, "test", "-d",
               f"{cfg.repo_in_container}/outputs/db_conditions"])
    checks = {"gpu": gpu.returncode == 0 and any(n in gpu.stdout for n in GPU_NAMES),
              "container_running": running.stdout.strip() == "true",
              "db_conditions": rows.returncode == 0}
    return {"pass": all(checks.values()), **checks, "gpu_name": gpu.stdout.strip()}


def brightness(frames_dir: Path) -> float | None:
    values = [float(np.asarray(Image.open(p).convert("L")).mean()) for p in sorted(frames_dir.glob("*.png"))]
    return max(values) if values else None


def contrast(frames_dir: Path) -> float | None:
    """The largest pixel standard deviation over the key frames: ~0 for a blank (uniform) render."""
    values = [float(np.asarray(Image.open(p).convert("L")).std()) for p in sorted(frames_dir.glob("*.png"))]
    return max(values) if values else None


def _sec_per_episode(rec: RunRecord) -> float | None:
    return round(max(10.0, (rec.wall_s - STARTUP_S) / rec.completed), 1) if rec.completed else None


def _run_gate(rec: RunRecord) -> dict:
    return {"pass": rec.status == "ok" and rec.completed == rec.planned, "run_id": rec.run_id,
            "status": rec.status, "completed": rec.completed, "planned": rec.planned, "wall_s": rec.wall_s,
            "note": rec.note}


def g2(cfg: HarnessConfig, run: Runner) -> dict:
    rec = run("s0-smoke")
    out = _run_gate(rec)
    frames = cfg.runs_dir / rec.run_id / "frames"
    lit, spread = brightness(frames), contrast(frames)
    out["brightness"], out["contrast"] = lit, spread
    out["pass"] = out["pass"] and lit is not None and lit >= 2 and spread is not None and spread >= 2
    if rec.completed:
        out["sec_per_episode"] = _sec_per_episode(rec)
    return out


def g3(cfg: HarnessConfig, run: Runner) -> dict:
    rec = run("s0-inproc")
    out = _run_gate(rec)
    if rec.completed:
        out["sec_per_episode"] = _sec_per_episode(rec)  # used when G2 (path B) did not pass
    return out


def g5(cfg: HarnessConfig, transport=None) -> dict:
    result = call_astra("Answer by calling the tool.", "Are you ready?", {}, [G5_TOOL], run_id="onsite-g5",
                        ledger=Ledger(cfg.host_out_root / ASTRA_LEDGER), max_output_tokens=1000, transport=transport)
    return {"pass": result.ok, "reason": result.reason, "latency_s": round(result.latency_s, 2)}


def _lines(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.is_file() else 0


def g6(cfg: HarnessConfig, driver, timeout_s: float = 900, poll_s: float = 10, clock=time.time,
       sleep=time.sleep) -> dict:
    """The agent loop as the conductor runs it: Codex gets a goal to run one fresh S0 smoke and write a HANDOFF.
    Pass = a new ledger line and the goal complete (the exec driver: a new HANDOFF) within ``timeout_s``."""
    from harness.conductor import one_line
    ledger = cfg.results_dir / "dev.jsonl"
    handoff = cfg.repo / "strategies" / "s0-smoke" / "HANDOFF.md"
    before, start = _lines(ledger), clock()
    driver.start("s0-smoke", one_line((cfg.repo / "prompts" / "goals" / "g6-smoke.md").read_text()))
    status = None
    try:
        while clock() - start < timeout_s:
            sleep(poll_s)
            status = driver.status()
            if status in ("blocked", "usage_limited", "budget_limited"):
                break
            if status == "complete":
                break
        new = []
        for line in (ledger.read_text().splitlines()[before:] if ledger.is_file() else []):
            try:
                new.append(json.loads(line))
            except ValueError:
                pass
        smoke_ok = any(r.get("strategy") == "s0-smoke" and r.get("status") == "ok" and r.get("planned")
                       and r.get("completed") == r.get("planned") for r in new)
        out = {"pass": status == "complete" and smoke_ok, "status": status, "new_lines": len(new),
               "smoke_ok": smoke_ok, "wall_s": round(clock() - start, 1)}
        screen = getattr(driver, "screen", None)
        if not out["pass"] and screen:
            out["screen_tail"] = screen()[-1500:]
        return out
    finally:
        driver.stop()
        if handoff.is_file() and subprocess.run(["git", "-C", str(cfg.repo), "ls-files", "--error-unmatch",
                                                 str(handoff)], capture_output=True).returncode != 0:
            handoff.unlink()  # the smoke's note, not a strategy's handoff


def check(cfg: HarnessConfig, gates: list[str], run: Runner | None = None, sh=_sh, transport=None,
          driver_factory=None) -> dict:
    run = run or (lambda strategy: run_cell(load_spec(cfg.repo, strategy, "smoke"), cfg, fresh=True))
    path = cfg.runs_dir / "onsite" / "report.json"
    report = json.loads(path.read_text()) if path.is_file() else {"gates": {}}
    steps = {"G1": lambda: g1(cfg, sh), "G2": lambda: g2(cfg, run), "G3": lambda: g3(cfg, run),
             "G4": lambda: _run_gate(run("s0-slow")), "G5": lambda: g5(cfg, transport),
             "G6": lambda: g6(cfg, (driver_factory or _driver_from_plan(cfg))())}
    for gate in gates:
        astra_gate = report["gates"].get("G5")
        if gate == "G4" and astra_gate is not None and not astra_gate.get("pass"):  # no Astra, no S3: its slow-first check is moot
            result = {"pass": False, "skipped": "G5 failed: S3 is off"}
            report["gates"][gate] = result
            print(f"G4 SKIP {json.dumps(result, ensure_ascii=False)}", flush=True)
            continue
        try:
            result = steps[gate]()
        except Exception as error:  # a gate that crashes is a failed gate, the others still run
            result = {"pass": False, "error": repr(error)}
        report["gates"][gate] = result
        print(f"{gate} {'PASS' if result['pass'] else 'FAIL'} {json.dumps(result, ensure_ascii=False)}", flush=True)
    g = report["gates"]
    for gate in ("G3", "G2"):  # G2 (path B) wins; G3's measure when G2 did not pass
        if g.get(gate, {}).get("pass") and "sec_per_episode" in g[gate]:
            report["sec_per_episode"] = g[gate]["sec_per_episode"]
    report["policy_path"] = ("A" if g.get("G3", {}).get("pass") else "B" if g.get("G2", {}).get("pass")
                             else "UNKNOWN")
    report["astra_ok"] = bool(g.get("G5", {}).get("pass"))
    report["written"] = now_kst().isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    return report


def _driver_from_plan(cfg: HarnessConfig):
    """The driver conductor.toml names (model, tmux or exec), so G6 checks what the conductor will run."""
    from harness.conductor import ExecResumeDriver, TmuxGoalDriver, load_plan
    plan = load_plan(cfg.repo / "conductor.toml")
    return (lambda: TmuxGoalDriver(cfg.repo, plan.model, effort=plan.effort)) if plan.driver == "tmux" else \
        (lambda: ExecResumeDriver(cfg.repo, plan.model, effort=plan.effort))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("gates", nargs="*", default=["G1", "G2", "G3", "G5", "G4"], help="G6 only when named")
    p.add_argument("--repo", type=Path, default=Path.cwd())
    args = p.parse_args(argv)
    report = check(config_from_env(args.repo), [g.upper() for g in args.gates])
    return 0 if all(report["gates"][g.upper()]["pass"] or report["gates"][g.upper()].get("skipped")
                    for g in args.gates) else 1


if __name__ == "__main__":
    raise SystemExit(main())
