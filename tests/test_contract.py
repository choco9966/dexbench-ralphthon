import base64
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import numpy as np
import pytest
from PIL import Image

from harness import contract as c


def test_joint_names_and_indices():
    assert len(c.JOINT_NAMES) == 62
    assert c.idx("left_arm_0") == 0
    assert c.idx("right_arm_0") == 7
    assert c.idx("head_0") == 14
    assert c.idx("torso_0") == 56
    assert c.group("left_arm_") == list(range(7))
    assert c.group("torso_") == list(range(56, 62))


def test_hands_interleave_and_partition_16_55():
    left, right = set(c.LEFT_HAND), set(c.RIGHT_HAND)
    assert len(left) == 20 and len(right) == 20
    assert not left & right
    assert left | right == set(range(16, 56))
    assert all(c.JOINT_NAMES[i].startswith("left_") for i in left)
    assert all(c.JOINT_NAMES[i].startswith("right_") for i in right)
    # blocks of five alternate left/right: 16-20 left flex, 21-25 right flex
    assert c.LEFT_HAND[:5] == [16, 17, 18, 19, 20]
    assert c.RIGHT_HAND[:5] == [21, 22, 23, 24, 25]


def test_idx_unknown_name_raises():
    with pytest.raises(KeyError):
        c.idx("left_arm_7")


@pytest.mark.parametrize("shape", [(17, 62), (15, 62), (16, 61), (62,)])
def test_validate_chunk_rejects_wrong_shape(shape):
    with pytest.raises(ValueError):
        c.validate_chunk(np.zeros(shape))


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_validate_chunk_rejects_nonfinite(bad):
    chunk = np.zeros((16, 62))
    chunk[3, 40] = bad
    with pytest.raises(ValueError):
        c.validate_chunk(chunk)


def test_hold_repeats_state():
    state = np.arange(62, dtype=float)
    chunk = c.hold(state)
    c.validate_chunk(chunk)
    assert np.array_equal(chunk[0], state) and np.array_equal(chunk[15], state)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _png_b64(h=360, w=640) -> str:
    buf = io.BytesIO()
    Image.fromarray(np.zeros((h, w, 3), np.uint8)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _get(url, token=None):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, json.loads(r.read())


def test_kit_server_roundtrip(tmp_path):
    token = "test-token-not-secret"
    token_file = tmp_path / "token"
    token_file.write_text(token)
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "dexbench_policy_server", "--policy", "dexbench_policy_server.example:HoldPose",
         "--port", str(port), "--token-file", str(token_file),
         "--option", "cameras=camera_ego_left,camera_ego_right,camera_palm_left,camera_palm_right"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=tmp_path, env={**os.environ},
    )
    try:
        deadline = time.time() + 30
        line = ""
        while time.time() < deadline:
            line = proc.stdout.readline()
            if line.startswith("Server ready"):
                break
        assert line.startswith("Server ready"), line
        base = f"http://127.0.0.1:{port}"
        assert _get(f"{base}/health")[0] == 200
        with pytest.raises(urllib.error.HTTPError) as e:
            _get(f"{base}/info")
        assert e.value.code == 401
        status, info = _get(f"{base}/info", token)
        assert status == 200 and info["action_horizon"] == c.HORIZON
        assert info["joint_names"] == c.JOINT_NAMES
        body = json.dumps({"images": {k: _png_b64() for k in info["camera_set"]},
                           "state": list(np.linspace(-1, 1, 62)), "prompt": "test"}).encode()
        req = urllib.request.Request(f"{base}/predict", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as r:
            answer = json.loads(r.read())
        c.validate_chunk(np.asarray(answer["action"]))
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_rehearsal_clock_shift(monkeypatch):
    from datetime import timedelta
    from harness.clock import now_kst
    monkeypatch.delenv("DEXBENCH_REHEARSAL_SHIFT_MIN", raising=False)
    real = now_kst()
    monkeypatch.setenv("DEXBENCH_REHEARSAL_SHIFT_MIN", "180")
    assert abs((real - now_kst()) - timedelta(minutes=180)) < timedelta(seconds=5)


def test_rehearsal_clock_shift_ignores_bad_values(monkeypatch):
    from harness.clock import rehearsal_shift_min
    for bad in ("30m", "nan", "inf", "1e9"):
        monkeypatch.setenv("DEXBENCH_REHEARSAL_SHIFT_MIN", bad)
        assert rehearsal_shift_min() == 0.0


def test_clock_status_reads_the_conductor_deadlines():
    from datetime import datetime
    from harness.clock import KST, status_lines
    now = datetime(2026, 12, 14, 10, 47, tzinfo=KST)
    state = {"strategy": "s1-skills", "deadline_at": "2026-12-14T11:30:20+09:00", "freeze_at": "2026-12-14T14:00:00+09:00"}
    lines = status_lines(state, now)
    assert lines[0] == "now 2026-12-14 10:47 KST"
    assert "s1-skills deadline 11:30 (43 min left)" in lines[1]
    assert "freeze 14:00 (193 min left)" in lines[1]
    assert status_lines(None, now) == ["now 2026-12-14 10:47 KST", "no runs/conductor_state.json (no conductor deadline)"]


def test_clock_status_says_when_a_deadline_has_passed():
    from datetime import datetime
    from harness.clock import KST, status_lines
    now = datetime(2026, 12, 14, 14, 5, tzinfo=KST)
    state = {"strategy": "s2-verifier", "deadline_at": "2026-12-14T12:00:00+09:00", "freeze_at": "2026-12-14T14:00:00+09:00"}
    assert "deadline 12:00 (passed)" in status_lines(state, now)[1]
    assert "freeze 14:00 (passed)" in status_lines(state, now)[1]


def test_clock_cli_prints_status(tmp_path):
    env = {**os.environ, "DEXBENCH_REHEARSAL_SHIFT_MIN": "0"}
    out = subprocess.run([sys.executable, "-m", "harness.clock"], cwd=tmp_path, env={**env, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))},
                         capture_output=True, text=True, check=True).stdout
    assert out.startswith("now ") and "no runs/conductor_state.json" in out


def test_clock_status_ignores_another_days_or_broken_state():
    from datetime import datetime
    from harness.clock import KST, status_lines
    now = datetime(2026, 12, 15, 10, 0, tzinfo=KST)
    old = {"strategy": "s1-skills", "deadline_at": "2026-12-14T11:30:00+09:00", "freeze_at": "2026-12-14T14:00:00+09:00"}
    assert "another day" in status_lines(old, now)[1]
    assert "unreadable" in status_lines({"unreadable": True}, now)[1]


def test_clock_status_compares_days_in_kst_and_flags_zoneless_times():
    from datetime import datetime
    from harness.clock import KST, status_lines
    now = datetime(2026, 12, 14, 9, 0, tzinfo=KST)
    utc = {"strategy": "s1-skills", "deadline_at": "2026-12-13T23:30:00+00:00", "freeze_at": "2026-12-14T05:00:00+00:00"}
    assert "deadline 08:30 (passed)" in status_lines(utc, now)[1]
    naive = {"strategy": "s1-skills", "deadline_at": "2026-12-14T11:30:00", "freeze_at": "2026-12-14T14:00:00"}
    assert "without a zone" in status_lines(naive, now)[1]
