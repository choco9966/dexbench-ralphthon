import json
import subprocess
import sys

import pytest

from harness import run as R
from tests.conftest import git


def _log(tmp_path):
    p = tmp_path / "docker.log"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


def test_slices_disjoint_and_sizes():
    rows = {}
    for tier in ("smoke", "dev", "dev-ext", "holdout"):
        rows[tier] = {(run, i) for run, (a, b) in R.SLICES[tier].items() for i in range(a, b)}
    assert [len(rows[t]) for t in ("smoke", "dev", "dev-ext", "holdout")] == [2, 10, 10, 20]
    tiers = list(rows)
    for i, a in enumerate(tiers):
        for b in tiers[i + 1:]:
            if {a, b} != {"smoke", "dev"}:  # smoke rows are the first dev rows by design
                assert not rows[a] & rows[b], (a, b)
    assert rows["smoke"] <= rows["dev"]
    assert R.SLICES["full"] is None


def test_build_argv_server_model(cfg):
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    argv = R.build_argv(spec, cfg, "RID123", "abc123sha")
    s = " ".join(argv)
    assert argv[:2] == ["exec", "-e"] or "exec" in argv
    assert "DEXBENCH_POLICY_API_TOKEN" in argv  # name only, value comes from the environment
    assert not any(a.startswith("DEXBENCH_POLICY_API_TOKEN=") for a in argv)
    assert any(a.startswith("DEXBENCH_TRACE_PATH=") and "RID123" in a for a in argv)
    assert "DEXBENCH_RUN_ID=RID123" in argv
    assert "ASTRA_LEDGER_PATH=/ws/DexBench/outputs/ours/astra_ledger.jsonl" in argv
    assert argv[argv.index("-w") + 1] == "/ws/DexBench"
    i = argv.index("--model-entry")
    entry = json.loads(argv[i + 1])
    assert entry["key"] == argv[argv.index("--model") + 1] == "ours-s0-smoke"
    assert entry["policy"]["remote_api_token"] == "${oc.env:DEXBENCH_POLICY_API_TOKEN,null}"
    assert entry["policy"]["type"].endswith("Cosmos3JointPolicy")
    assert json.loads(argv[argv.index("--slices") + 1]) == R.SLICES["smoke"]
    assert argv[argv.index("--checkpoint") + 1] == "abc123sha"
    assert "RID123" in argv[argv.index("--output") + 1]
    assert argv[-3:] == ["--", "--viz", "none"]
    assert "scripts/evaluation/run_benchmark_cell.py" in s


def test_build_argv_registered_model(cfg):
    spec = R.load_spec(cfg.repo, "s6-official-astra-diag", "smoke")
    argv = R.build_argv(spec, cfg, "RID", "sha")
    assert "--slices" not in argv and "--model-entry" not in argv
    assert argv[argv.index("--model") + 1] == "astra_l1_shapes"
    sets = [argv[i + 1] for i, a in enumerate(argv) if a == "--set"]
    assert "cost_budget_usd=2.0" in sets
    assert any(x.startswith("cost_ledger_path=") for x in sets)


def test_build_argv_full_tier_has_no_slices(cfg):
    argv = R.build_argv(R.load_spec(cfg.repo, "s0-smoke", "full"), cfg, "RID", "sha")
    assert "--slices" not in argv


def test_run_key_depends_on_sha_flags_model(cfg):
    a = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    b = R.load_spec(cfg.repo, "s0-smoke", "dev")
    assert R.run_key(a, "sha1") == R.run_key(a, "sha1")
    assert R.run_key(a, "sha1") != R.run_key(a, "sha2")
    assert R.run_key(a, "sha1") != R.run_key(b, "sha1")
    c = R.RunSpec(**{**a.__dict__, "flags": {"skills": True}})
    assert R.run_key(a, "sha1") != R.run_key(c, "sha1")


def test_run_cell_counts_rows_and_writes_dev_ledger(cfg, tmp_path):
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.status == "ok", rec.note
    assert (rec.planned, rec.completed, rec.successes) == (2, 1, 1)
    first = rec.rows[0]
    assert first["run"] == "train_0" and first["success"] is True and first["stage"] == "SETTLE"
    lines = (cfg.repo / "results/dev.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["run_id"] == rec.run_id
    assert not (cfg.repo / "results/holdout.jsonl").exists()
    assert (cfg.repo / "runs" / rec.run_id / "failures.md").exists()
    log = _log(tmp_path)
    assert log and log[0]["env_token_set"]  # token reached docker through the environment
    token_values = [a for a in log[0]["argv"] if "test" in a.lower() and "token" in a.lower()]
    assert not token_values


def test_holdout_goes_to_holdout_ledger_only(cfg):
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "holdout"), cfg)
    ids = [json.loads(x)["run_id"] for x in (cfg.repo / "results/holdout.jsonl").read_text().splitlines()]
    assert ids == [rec.run_id]
    assert not (cfg.repo / "results/dev.jsonl").exists()


def test_same_run_key_ok_is_not_rerun(cfg, tmp_path):
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    first = R.run_cell(spec, cfg)
    n = len(_log(tmp_path))
    second = R.run_cell(spec, cfg)
    assert len(_log(tmp_path)) == n
    assert second.run_id == first.run_id and "cached" in second.note


def test_timeout_kills_by_run_id(cfg, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "5")
    spec = R.RunSpec(**{**R.load_spec(cfg.repo, "s0-smoke", "smoke").__dict__, "timeout_s": 1})
    rec = R.run_cell(spec, cfg)
    assert rec.status == "timeout"
    kills = [e["argv"] for e in _log(tmp_path) if "pkill" in e["argv"]]
    assert kills and rec.run_id in kills[0][-1]
    assert json.loads((cfg.repo / "results/dev.jsonl").read_text().splitlines()[-1])["status"] == "timeout"


def test_no_results_is_infra_fail_and_still_logged(cfg, monkeypatch):
    monkeypatch.delenv("FAKE_FIXTURE")
    monkeypatch.setenv("FAKE_EXIT", "1")
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.status == "infra_fail"
    assert rec.attempts == 2  # one retry for infra failures
    assert (rec.planned, rec.completed) == (2, 0)
    assert all(r["success"] is None for r in rec.rows)
    ids = [json.loads(x)["run_id"] for x in (cfg.repo / "results/dev.jsonl").read_text().splitlines()]
    assert ids == [rec.run_id]


def test_ledger_tampering_is_restored(cfg):
    R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    ledger = cfg.repo / "results/dev.jsonl"
    original = ledger.read_text()
    ledger.write_text(original.replace('"successes": 1', '"successes": 2'))
    (cfg.repo / "policy/change.py").write_text("Y = 2\n")  # new code, so the next run is not cached
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert ledger.read_text().startswith(original)
    assert "results/dev.jsonl" in rec.note


def test_parse_rows_skips_torn_lines(tmp_path):
    from tests.conftest import FIXTURES
    rows = R.parse_rows(FIXTURES / "arena_smoke" / "arena")
    assert rows == [{"run": "train_0", "index": 0, "success": True}]


def test_failures_table_counts_first_failure():
    rows = [{"run": "a", "index": 0, "success": False, "stage": "GRASP", "failure_type": "grasp_miss"},
            {"run": "a", "index": 1, "success": False, "stage": "GRASP", "failure_type": "grasp_miss"},
            {"run": "a", "index": 2, "success": True, "stage": "SETTLE", "failure_type": None},
            {"run": "a", "index": 3, "success": None, "stage": None, "failure_type": None}]
    md = R.failures_markdown(rows)
    assert "| grasp_miss | GRASP | 2 |" in md
    assert "not run: 1" in md


def test_snapshot_commit_and_guard(cfg):
    (cfg.repo / "policy/skill.py").write_text("X = 1\n")
    (cfg.repo / "harness/run.py").write_text("# tampered\n")
    (cfg.repo / "prompts/new.md").write_text("new\n")
    head_before = git(cfg.repo, "rev-parse", "HEAD")
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.git_sha != head_before
    assert git(cfg.repo, "rev-parse", "HEAD") == rec.git_sha
    assert "skill.py" in git(cfg.repo, "show", "--name-only", "--format=", "HEAD")
    assert (cfg.repo / "harness/run.py").read_text() == "# stand-in\n"
    assert not (cfg.repo / "prompts/new.md").exists()
    assert "harness/run.py" in rec.note


def test_cli_refuses_holdout_without_human_flag(cfg, monkeypatch, capsys):
    with pytest.raises(SystemExit) as e:
        R.main(["--strategy", "s0-smoke", "--tier", "holdout", "--repo", str(cfg.repo)])
    assert e.value.code != 0


def test_run_record_sums_astra_ledger_for_its_run(cfg, monkeypatch):
    from harness.budget import Ledger
    import harness.run as RR
    real_attempt = RR._attempt

    def attempt(spec, cfg_, run_id, sha):
        led = Ledger(cfg_.host_out_root / "astra_ledger.jsonl")
        res = led.reserve(run_id, 0.2)
        led.settle(res, 0.05)
        led.settle(led.reserve("other-run", 0.2), 0.1)
        return real_attempt(spec, cfg_, run_id, sha)

    monkeypatch.setattr(RR, "_attempt", attempt)
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.astra_calls == 1 and abs(rec.astra_usd - 0.05) < 1e-9
