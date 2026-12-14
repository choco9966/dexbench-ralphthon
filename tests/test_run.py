import json
import subprocess
import sys
from pathlib import Path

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


def test_registered_model_only_on_hidden_tiers(cfg):
    with pytest.raises(ValueError):
        R.load_spec(cfg.repo, "s6-official-astra-diag", "smoke")


def test_build_argv_registered_model(cfg):
    spec = R.load_spec(cfg.repo, "s6-official-astra-diag", "holdout")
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
    assert rec.status == "incomplete", rec.note  # one of two rows ran
    assert (rec.planned, rec.completed, rec.successes) == (2, 1, 1)
    first = rec.rows[0]
    assert first["run"] == "train_0" and first["success"] is True and first["stage"] == "SETTLE"
    lines = (cfg.repo / "results/dev.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["run_id"] == rec.run_id
    assert not (cfg.repo / "results/holdout.jsonl").exists()
    assert (cfg.repo / "runs" / rec.run_id / "failures.md").exists()
    run_dir = cfg.repo / "runs" / rec.run_id  # the fake writes no video: the run says why frames are missing
    assert (run_dir / "frames").is_dir() or "no frames" in (run_dir / "frames_error.txt").read_text()
    log = _log(tmp_path)
    assert log and log[0]["env_token_set"]  # token reached docker through the environment
    token_values = [a for a in log[0]["argv"] if "test" in a.lower() and "token" in a.lower()]
    assert not token_values


def test_holdout_goes_to_holdout_ledger_only(cfg):
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "holdout"), cfg)
    ids = [json.loads(x)["run_id"] for x in (cfg.repo / "results/holdout.jsonl").read_text().splitlines()]
    assert ids == [rec.run_id]
    assert not (cfg.repo / "results/dev.jsonl").exists()


def test_same_run_key_ok_is_not_rerun(cfg, tmp_path, monkeypatch):
    from tests.conftest import FIXTURES
    monkeypatch.setenv("FAKE_FIXTURE", str(FIXTURES / "arena_smoke_full"))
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

    def attempt(spec, cfg_, run_id, sha, n):
        led = Ledger(cfg_.host_out_root / "astra_ledger.jsonl")
        res = led.reserve(run_id, 0.2)
        led.settle(res, 0.05)
        led.settle(led.reserve("other-run", 0.2), 0.1)
        return real_attempt(spec, cfg_, run_id, sha, n)

    monkeypatch.setattr(RR, "_attempt", attempt)
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.astra_calls == 1 and abs(rec.astra_usd - 0.05) < 1e-9


def test_incomplete_run_is_not_cached(cfg, tmp_path):
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    R.run_cell(spec, cfg)
    n = len(_log(tmp_path))
    R.run_cell(spec, cfg)
    assert len(_log(tmp_path)) > n


def test_retry_uses_a_fresh_output_dir(cfg, tmp_path, monkeypatch):
    monkeypatch.delenv("FAKE_FIXTURE")
    monkeypatch.setenv("FAKE_EXIT", "1")
    R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    outs = [e["argv"][e["argv"].index("--output") + 1] for e in _log(tmp_path) if "--output" in e["argv"]]
    assert len(outs) == 2 and outs[0] != outs[1]


def test_bad_trace_lines_do_not_lose_the_run(cfg, tmp_path, monkeypatch):
    fx = tmp_path / "fx"
    import shutil
    from tests.conftest import FIXTURES
    shutil.copytree(FIXTURES / "arena_smoke_full", fx)
    (fx / "policy_trace.jsonl").write_text('[1, 2]\n{"episode": null}\nnot json\n'
                                           '{"episode": 1, "stage": "GRASP", "event": "fail", "failure_type": "grasp_miss"}\n')
    monkeypatch.setenv("FAKE_FIXTURE", str(fx))
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert rec.status == "ok"
    assert rec.rows[1]["failure_type"] == "grasp_miss" and rec.rows[0]["failure_type"] is None


def test_parse_rows_dedupes_and_normalizes(tmp_path):
    d = tmp_path / "arena" / "train_1"
    d.mkdir(parents=True)
    (d / "episode_results.jsonl").write_text('{"replay_source_record_index": 3, "success": 0}\n'
                                             '{"replay_source_record_index": 3, "success": 1}\n')
    (tmp_path / "arena" / "train_0").mkdir()
    (tmp_path / "arena" / "train_0" / "episode_results.jsonl").write_text('{"replay_source_record_index": 0, "success": 1}\n')
    rows = R.parse_rows(tmp_path / "arena", order=["train_1", "train_0"])
    assert rows == [{"run": "train_1", "index": 3, "success": True}, {"run": "train_0", "index": 0, "success": True}]


def test_inproc_argv_prepends_pythonpath_and_no_token(cfg):
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text(
        'path = "inproc"\npolicy = "policy.main.Policy"\nflags = { astra = false }\n')
    argv = R.build_argv(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg, "RID", "sha1")
    assert "DEXBENCH_POLICY_API_TOKEN" not in argv and "OPENAI_API_KEY" not in argv
    script = argv[-1]
    assert argv[-3:-1] == ["/bin/sh", "-c"] and 'PYTHONPATH=/ws/DexBench/outputs/ours/code/sha1:"$PYTHONPATH"' in script
    assert "run_benchmark_cell.py" in script and "--model-entry" in script


def test_inproc_model_entry_wraps_served_policy(cfg):
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text('path = "inproc"\npolicy = "policy.s0:HoldPose16"\n')
    entry = R.model_entry(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    assert entry["policy"] == {"type": "policy.inproc.InprocPolicy", "served": "policy.s0:HoldPose16",
                               "policy_device": "cpu"}


def test_server_env_drops_unrelated_secrets():
    spec = R.RunSpec("s", "l2", "train", "smoke", "server", "p:C", None, {"astra": False}, 10)
    base = {"PATH": "/bin", "OPENAI_API_KEY": "sk-x", "AWS_SECRET_ACCESS_KEY": "a", "ASTRA_MODEL": "m"}
    env = R.server_env(spec, base, {"DEXBENCH_TRACE_PATH": "/t"})
    assert env == {"PATH": "/bin", "ASTRA_MODEL": "m", "DEXBENCH_TRACE_PATH": "/t"}
    spec2 = R.RunSpec("s", "l2", "train", "smoke", "server", "p:C", None, {"astra": True}, 10)
    assert R.server_env(spec2, base, {})["OPENAI_API_KEY"] == "sk-x"


def test_strategy_toml_read_from_start_tag(cfg):
    git(cfg.repo, "tag", "start/s0-smoke")
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text('path = "server"\npolicy = "x:Y"\ntimeout_min = 999\n')
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    assert spec.timeout_s != 999 * 60 and spec.policy == "dexbench_policy_server.example:HoldPose"


def test_bad_strategy_id_refused(cfg):
    with pytest.raises(ValueError):
        R.load_spec(cfg.repo, "../harness", "smoke")


def test_best_tag_first_valid_dev_then_only_on_improvement(cfg, monkeypatch):
    from tests.conftest import FIXTURES
    monkeypatch.setenv("FAKE_FIXTURE", str(FIXTURES / "arena_dev10"))
    first = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "dev"), cfg)
    assert (first.planned, first.completed, first.successes) == (10, 10, 5)
    assert git(cfg.repo, "rev-parse", "best/s0-smoke") == first.git_sha
    (cfg.repo / "policy/v2.py").write_text("V = 2\n")
    second = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "dev"), cfg)  # same 5 -> no move
    assert git(cfg.repo, "rev-parse", "best/s0-smoke") == first.git_sha
    assert "tagged" not in second.note


def test_stop_signal_kills_the_run_keeps_a_record_and_clears_the_marker(cfg, monkeypatch):
    import threading
    monkeypatch.setenv("FAKE_SLEEP", "30")
    seen = {}

    def stop_soon():
        import time
        for _ in range(100):
            if (cfg.runs_dir / R.ACTIVE).is_file():
                seen["marker"] = json.loads((cfg.runs_dir / R.ACTIVE).read_text())
                break
            time.sleep(0.05)
        R.STOP.set()
    threading.Thread(target=stop_soon).start()
    try:
        rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg)
    finally:
        R.STOP.clear()
    assert rec.status == "timeout" and "stopped by the conductor" in rec.note and rec.attempts == 1
    assert seen["marker"]["strategy"] == "s0-smoke" and not (cfg.runs_dir / R.ACTIVE).exists()


def test_too_late_uses_the_conductor_deadline_and_s3_rate(cfg):
    from datetime import datetime
    from harness.clock import KST
    (cfg.repo / "runs/onsite").mkdir(parents=True, exist_ok=True)
    (cfg.repo / "runs/onsite/report.json").write_text('{"sec_per_episode": 120}')
    (cfg.repo / "runs/conductor_state.json").write_text(json.dumps(
        {"strategy": "s0-smoke", "deadline_at": "2026-12-15T12:00:00+09:00", "freeze_at": "2026-12-15T14:00:00+09:00"}))
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")            # 2 rows: 2*120*1.2 s + 2 min = 6.8 min
    assert R.too_late(cfg.repo, spec, datetime(2026, 12, 15, 11, 50, tzinfo=KST)) is None
    assert "12:00" in R.too_late(cfg.repo, spec, datetime(2026, 12, 15, 11, 55, tzinfo=KST))
    other = R.RunSpec("s1-skills", "l2", "train", "smoke", "server", "p:C", None, {}, 10)
    assert R.too_late(cfg.repo, other, datetime(2026, 12, 15, 11, 59, tzinfo=KST)) is None  # not the current one


def test_a_failed_best_tag_still_writes_the_ledger_line(cfg, monkeypatch):
    from tests.conftest import FIXTURES
    monkeypatch.setenv("FAKE_FIXTURE", str(FIXTURES / "arena_dev10"))
    monkeypatch.setattr(R.guard, "tag_best", lambda *a: (_ for _ in ()).throw(RuntimeError("tag")))
    rec = R.run_cell(R.load_spec(cfg.repo, "s0-smoke", "dev"), cfg)
    assert "best tag failed" in rec.note
    assert rec.run_id in (cfg.repo / "results/dev.jsonl").read_text()


def test_strategy_toml_can_override_the_rows_of_a_tier(cfg):
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text(
        'path = "server"\npolicy = "p:C"\n[slices]\nsmoke = { plate_a = [10, 11] }\ndev = { plate_a = [10, 16], plate_b = [10, 14] }\n')
    smoke = R.load_spec(cfg.repo, "s0-smoke", "smoke", task="h1")
    argv = R.build_argv(smoke, cfg, "RID", "sha1")
    assert json.loads(argv[argv.index("--slices") + 1]) == {"plate_a": [10, 11]}
    dev = R.load_spec(cfg.repo, "s0-smoke", "dev", task="h1")
    assert R.planned_rows("dev", dev.path, dev.slices) == 10 and dev.timeout_s == 10 * 300 + 600
    hold = R.load_spec(cfg.repo, "s0-smoke", "holdout", task="h1")
    assert hold.slices is None and R.spec_slices(hold) == R.SLICES["holdout"]
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text('path = "server"\npolicy = "p:C"\n[slices]\nsmoke = { a = [3, 1] }\n')
    with pytest.raises(ValueError):
        R.load_spec(cfg.repo, "s0-smoke", "smoke")


def test_too_late_ignores_another_days_state_and_prefers_the_state_sec_ep(cfg):
    from datetime import datetime
    from harness.clock import KST
    (cfg.repo / "runs").mkdir(exist_ok=True)
    (cfg.repo / "runs/conductor_state.json").write_text(json.dumps(
        {"strategy": "s0-smoke", "deadline_at": "2026-12-14T12:00:00+09:00", "freeze_at": "2026-12-14T14:00:00+09:00"}))
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    assert R.too_late(cfg.repo, spec, datetime(2026, 12, 15, 11, 59, tzinfo=KST)) is None
    (cfg.repo / "runs/conductor_state.json").write_text(json.dumps(
        {"strategy": "s0-smoke", "sec_per_episode": 600, "deadline_at": "2026-12-15T12:00:00+09:00"}))
    assert R.too_late(cfg.repo, spec, datetime(2026, 12, 15, 11, 40, tzinfo=KST))  # 2*600*1.2 s + 2 min = 26 min


def test_exec_runs_as_the_host_user_and_fresh_skips_the_cache(cfg, monkeypatch):
    import getpass, os
    from tests.conftest import FIXTURES
    monkeypatch.setenv("FAKE_FIXTURE", str(FIXTURES / "arena_smoke_full"))
    spec = R.load_spec(cfg.repo, "s0-smoke", "smoke")
    argv = R.build_argv(spec, cfg, "rid", "sha")
    i = argv.index("exec")
    assert argv[i + 1:i + 5] == ["-u", f"{os.getuid()}:{os.getgid()}", "-e", f"HOME=/home/{getpass.getuser()}"]
    cfg.exec_user = ""
    assert "-u" not in R.build_argv(spec, cfg, "rid", "sha")
    first = R.run_cell(spec, cfg)
    assert R.run_cell(spec, cfg).note.startswith("cached")
    again = R.run_cell(spec, cfg, fresh=True)
    assert again.run_id != first.run_id and not again.note.startswith("cached")


def test_kill_in_container_stays_root(cfg, monkeypatch):
    from harness import run as R
    calls = []
    monkeypatch.setattr(R.subprocess, "run", lambda argv, **kw: calls.append(argv))
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    R._kill_in_container(cfg, "rid")
    assert calls and all("-u" not in argv for argv in calls)


def test_builtin_path_runs_dexbench_hold_pose_on_one_row(cfg):
    import shutil
    from harness import run as R
    shutil.copytree(Path(__file__).resolve().parents[1] / "strategies/s0-builtin", cfg.repo / "strategies/s0-builtin")
    spec = R.load_spec(cfg.repo, "s0-builtin", "smoke")
    argv = R.build_argv(spec, cfg, "rid", "sha")
    entry = json.loads(argv[argv.index("--model-entry") + 1])
    assert entry["policy"] == {"type": R.BUILTIN_HOLD}
    assert json.loads(argv[argv.index("--slices") + 1]) == {"train_0": [10, 11]}
    assert R.planned_rows("smoke", spec.path, spec.slices) == 1
    assert R.TOKEN_ENV not in argv and not any("PYTHONPATH" in a for a in argv)
    with pytest.raises(ValueError):
        R.load_spec(cfg.repo, "s0-builtin", "smoke", conf={"path": "sim"})


def test_inproc_argv_passes_astra_settings_by_name(cfg, monkeypatch):
    (cfg.repo / "strategies/s0-smoke/strategy.toml").write_text('path = "inproc"\npolicy = "policy.main.Policy"\n')
    monkeypatch.setenv("ASTRA_USD_PER_MTOK_IN", "12")
    monkeypatch.setenv("ASTRA_MODEL", "m")
    argv = R.build_argv(R.load_spec(cfg.repo, "s0-smoke", "smoke"), cfg, "RID", "sha1")
    pairs = {argv[i + 1] for i, a in enumerate(argv) if a == "-e"}
    assert {"ASTRA_USD_PER_MTOK_IN", "ASTRA_MODEL"} <= pairs and "12" not in argv
    assert sum(p.startswith("ASTRA_LEDGER_PATH") for p in pairs) == 1


def _bench_row(index, success, terminated_by, events):
    return {"replay_source_record_index": index, "success": success, "terminated_by": terminated_by,
            "progress": {"overall_score": 0.0, "all_complete": success, "events": events}}


def _ev(step, name, seq="handling", criteria="lift_to_conveyor", idx=0):
    return {"step": step, "criteria_name": criteria, "sequence_name": seq, "predicate_index": idx,
            "predicate_name": name, "score_delta": 0.25}


def test_parse_rows_reads_benchmark_stages_and_termination(tmp_path):
    d = tmp_path / "arena" / "train_0"
    d.mkdir(parents=True)
    rows = [_bench_row(10, 0, ["object_dropped"], [_ev(130, "object_lifted(min_height_gain_m=0.02)")]),
            _bench_row(11, 1, ["success"], [_ev(140, "object_lifted(min_height_gain_m=0.02)"),
                                            _ev(220, "package_clear_of_cage", idx=1),
                                            _ev(390, "object_settled_on_conveyor(hold_time_s=0.5)", seq="placement"),
                                            _ev(390, "object_settled_on_conveyor(hold_time_s=0.5)", seq="x",
                                                criteria="success")]),
            _bench_row(12, 0, ["time_out"], []),
            {"replay_source_record_index": 13, "success": 0}]
    (d / "episode_results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = R.parse_rows(tmp_path / "arena")
    assert [r.get("bench_stage") for r in out] == ["LIFTED", "PLACED", "NONE", None]
    assert [r.get("terminated_by") for r in out] == ["object_dropped", "success", "time_out", None]
    assert out[1]["bench_steps"] == {"LIFTED": 140, "CLEAR_OF_CAGE": 220, "PLACED": 390}
    assert "bench_stage" not in out[3]
    md = R.failures_markdown(out)
    assert "| LIFTED | object_dropped | 1 |" in md and "| NONE | time_out | 1 |" in md
    assert "| ? | ? | 1 |" not in md  # the old-style row is not in the benchmark table
