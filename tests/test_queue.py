import json
from datetime import datetime, timedelta

import pytest

from harness import queue as Q
from harness.run import RunRecord


def _rec(strategy, tier, planned, completed, successes, status="ok"):
    return RunRecord(run_key="k", run_id=f"{strategy}-{tier}", spec={}, git_sha="s", started="", wall_s=1.0,
                     status=status, attempts=1, planned=planned, completed=completed, successes=successes,
                     strategy=strategy, tier=tier)


def test_beta_interval_matches_scorer_convention():
    lo, hi = Q.beta_interval(0, 20)
    assert lo == 0.0 and abs(hi - 0.1611) < 1e-3
    lo, hi = Q.beta_interval(20, 20)
    assert abs(lo - 0.8389) < 1e-3 and hi == 1.0
    lo, hi = Q.beta_interval(5, 10)
    assert abs((lo + hi) / 2 - 0.5) < 1e-6


def test_load_queue(tmp_path):
    p = tmp_path / "q.toml"
    p.write_text('deadline = "14:00"\nsec_per_episode = 90\n[[run]]\nstrategy = "a"\ntier = "smoke"\n'
                 '[[run]]\nstrategy = "b"\ntier = "dev"\n')
    q = Q.load_queue(p)
    assert [(i.strategy, i.tier) for i in q.items] == [("a", "smoke"), ("b", "dev")]
    assert q.sec_per_episode == 90 and q.deadline == "14:00"


def test_runs_in_order_skips_past_deadline_and_continues_after_failure():
    t = [datetime(2026, 12, 15, 13, 0)]
    calls = []

    def runner(item):
        calls.append((item.strategy, item.tier))
        t[0] += timedelta(minutes=5)
        return _rec(item.strategy, item.tier, 2, 0, 0, status="infra_fail" if item.strategy == "a" else "ok")

    items = [Q.Item("a", "smoke"), Q.Item("b", "smoke"), Q.Item("c", "dev"), Q.Item("d", "smoke")]
    # smoke = 2 rows * 60 s * 1.2 + 120 s = 4.4 min; dev = 10 rows -> 14 min
    out = Q.run_queue(items, deadline=datetime(2026, 12, 15, 13, 20), sec_per_episode=60, runner=runner,
                      now=lambda: t[0], planned=lambda item: 2 if item.tier == "smoke" else 10)
    assert calls == [("a", "smoke"), ("b", "smoke"), ("d", "smoke")]
    assert [o.note for o in out if o.status == "skipped"] == ["skipped: deadline (needs 14.0 min)"]
    assert [o.strategy for o in out] == ["a", "b", "c", "d"]


def test_summary_table(tmp_path):
    recs = [_rec("s1", "dev", 10, 10, 6), _rec("s1", "dev", 10, 9, 5), _rec("s0", "smoke", 2, 2, 0)]
    md = Q.summary_markdown(recs)
    assert "| s1 | dev | 6/10 (10) |" in md
    assert "| s1 | dev | 5/9 (10) |" in md
    assert "| s0 | smoke | 0/2 (2) |" in md


def test_write_summary_from_ledger(tmp_path):
    (tmp_path / "results").mkdir()
    (tmp_path / "results/dev.jsonl").write_text(json.dumps(_rec("s1", "dev", 10, 10, 6).__dict__) + "\n")
    Q.write_summary(tmp_path)
    assert "6/10" in (tmp_path / "results/SUMMARY.md").read_text()


def test_s3_takes_longer_a_bad_item_does_not_stop_the_queue_and_torn_lines_are_skipped(tmp_path):
    t = datetime(2026, 12, 15, 14, 15)
    ran = []

    def planned(item):
        if item.strategy == "gone":
            raise FileNotFoundError("strategies/gone/strategy.toml")
        return 20

    items = [Q.Item("gone", "holdout"), Q.Item("s3-astra-recovery", "holdout"), Q.Item("s1-skills", "holdout")]
    # 20 rows * 120 s * 1.2 + 2 min = 50 min (S1) but 74 min with S3's x1.5
    out = Q.run_queue(items, deadline=datetime(2026, 12, 15, 15, 5), sec_per_episode=120,
                      runner=lambda i: ran.append(i.strategy) or _rec(i.strategy, i.tier, 20, 20, 1),
                      now=lambda: t, planned=planned)
    assert ran == ["s1-skills"] and "error" in out[0].note and "deadline" in out[1].note
    (tmp_path / "results").mkdir()
    good = json.dumps(_rec("s1-skills", "dev", 10, 10, 3).__dict__)
    (tmp_path / "results/dev.jsonl").write_text(good + "\n" + good[:40] + "\n")
    Q.write_summary(tmp_path)
    assert "s1-skills" in (tmp_path / "results/SUMMARY.md").read_text()
