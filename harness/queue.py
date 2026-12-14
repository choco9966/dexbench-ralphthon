"""Run several (strategy, tier) items one after another, never starting one that cannot end before the deadline.

    uv run python -m harness.queue queue.toml [--deadline 14:00] [--i-am-human]
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import comb
from pathlib import Path
from typing import Callable

from harness.clock import now_kst
from harness.conductor import sec_ep_for
from harness.run import HIDDEN_TIERS, RunRecord, config_from_env, load_spec, planned_rows, run_cell

MARGIN = 1.2
OVERHEAD_S = 120


@dataclass(frozen=True)
class Item:
    strategy: str
    tier: str
    task: str = "l2"


@dataclass
class Queue:
    items: list[Item]
    deadline: str | None
    sec_per_episode: float


def load_queue(path: Path) -> Queue:
    conf = tomllib.loads(path.read_text())
    items = [Item(r["strategy"], r["tier"], r.get("task", "l2")) for r in conf.get("run", [])]
    return Queue(items, conf.get("deadline"), float(conf.get("sec_per_episode", 120)))


def beta_interval(k: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Equal-tailed interval of Beta(k+1, n-k+1), the scorer's convention (uniform prior)."""
    def cdf(x: float) -> float:  # I_x(k+1, n-k+1) = P(Binomial(n+1, x) >= k+1)
        return sum(comb(n + 1, j) * x**j * (1 - x) ** (n + 1 - j) for j in range(k + 1, n + 2))

    def quantile(q: float) -> float:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if cdf(mid) < q else (lo, mid)
        return (lo + hi) / 2

    tail = (1 - confidence) / 2
    lower = 0.0 if k == 0 else quantile(tail)
    upper = 1.0 if k == n else quantile(1 - tail)
    return lower, upper


def estimate_s(rows: int, sec_per_episode: float) -> float:
    return rows * sec_per_episode * MARGIN + OVERHEAD_S


def _skipped(item: Item, note: str) -> RunRecord:
    return RunRecord(run_key="", run_id="", spec={}, git_sha="", started="", wall_s=0.0, status="skipped",
                     attempts=0, planned=0, completed=0, successes=0, note=note, task=item.task, tier=item.tier,
                     strategy=item.strategy)


def run_queue(items: list[Item], deadline: datetime, sec_per_episode: float,
              runner: Callable[[Item], RunRecord], now: Callable[[], datetime] = now_kst,
              planned: Callable[[Item], int] | None = None) -> list[RunRecord]:
    out = []
    for item in items:
        try:
            rows = planned(item) if planned else 10
            need = estimate_s(rows, sec_ep_for(item.strategy, sec_per_episode))
            if now() + timedelta(seconds=need) > deadline:
                out.append(_skipped(item, f"skipped: deadline (needs {need / 60:.1f} min)"))
                continue
            out.append(runner(item))
        except Exception as error:  # one broken item must not stop the queue
            out.append(_skipped(item, f"error: {error!r}"))
    return out


def summary_markdown(records: list[RunRecord]) -> str:
    lines = ["| strategy | tier | successes/completed (planned) | 95% interval | status | run_id |",
             "|---|---|---|---|---|---|"]
    for r in records:
        lo, hi = beta_interval(r.successes, r.completed) if r.completed else (0.0, 1.0)
        lines.append(f"| {r.strategy} | {r.tier} | {r.successes}/{r.completed} ({r.planned}) | "
                     f"{lo:.2f}–{hi:.2f} | {r.status} | {r.run_id} |")
    return "\n".join(lines) + "\n"


def _read(path: Path) -> list[RunRecord]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(RunRecord(**json.loads(line)))
        except (ValueError, TypeError):  # a torn last line after a kill
            continue
    return out


def write_summary(repo: Path) -> None:
    """``results/SUMMARY.md`` from the dev ledger, ``results/holdout_SUMMARY.md`` from the hidden one."""
    for ledger, name in (("dev.jsonl", "SUMMARY.md"), ("holdout.jsonl", "holdout_SUMMARY.md")):
        records = _read(repo / "results" / ledger)
        if records:
            (repo / "results" / name).write_text(summary_markdown(records))


def _deadline(text: str, today: datetime) -> datetime:
    hour, minute = (int(x) for x in text.split(":"))
    return today.replace(hour=hour, minute=minute, second=0, microsecond=0)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("queue", type=Path)
    p.add_argument("--deadline")
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--i-am-human", action="store_true")
    args = p.parse_args(argv)
    q = load_queue(args.queue)
    if any(i.tier in HIDDEN_TIERS for i in q.items) and not args.i_am_human:
        p.error("the queue has holdout/full items: for the final evaluation by a person (--i-am-human)")
    deadline = _deadline(args.deadline or q.deadline or "23:59", now_kst())
    cfg = config_from_env(args.repo)

    def runner(item: Item) -> RunRecord:
        rec = run_cell(load_spec(args.repo, item.strategy, item.tier, task=item.task), cfg)
        print(f"{item.strategy} {item.tier}: {rec.status} {rec.successes}/{rec.completed} ({rec.planned})", flush=True)
        return rec

    def rows(item: Item) -> int:
        spec = load_spec(args.repo, item.strategy, item.tier, task=item.task)
        return planned_rows(item.tier, spec.path, spec.slices)

    records = run_queue(q.items, deadline, q.sec_per_episode, runner, planned=rows)
    write_summary(args.repo)
    print(summary_markdown(records))
    return 0


if __name__ == "__main__":
    sys.exit(main())
