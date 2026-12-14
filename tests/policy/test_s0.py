import time

import numpy as np

from harness.contract import HORIZON, N_JOINTS, validate_chunk
from policy.s0 import HoldPose16, SlowFirst
from policy.served import InprocTransport, load_served


def _ask(policy, state):
    return policy.predict({}, state, "move the box")


def test_holdpose16_answers_the_state_16_times():
    p = HoldPose16()
    p.load(None, {})
    state = np.linspace(-1, 1, N_JOINTS)
    chunk = _ask(p, state)
    assert chunk.shape == (HORIZON, N_JOINTS) and np.allclose(chunk, state)
    validate_chunk(chunk)
    assert p.info()["action_horizon"] == 16 and len(p.info()["joint_names"]) == N_JOINTS


def test_slowfirst_waits_only_before_the_first_answer(monkeypatch):
    monkeypatch.setenv("DEXBENCH_STRATEGY_FLAGS", '{"first_delay_s": 1.0}')
    p = SlowFirst()
    p.load(None, {})
    state = np.zeros(N_JOINTS)
    t0 = time.time(); _ask(p, state); first = time.time() - t0
    t0 = time.time(); _ask(p, state); second = time.time() - t0
    assert first >= 1.0 and second < 0.2


def test_inproc_transport_calls_the_served_policy():
    class Counting(HoldPose16):
        resets = 0

        def reset(self):
            Counting.resets += 1

    t = InprocTransport(Counting())
    t.served.load(None, {})
    assert t.info()["action_horizon"] == 16
    out = t.infer({"images": {"left": np.zeros((4, 4, 3), np.uint8)}, "state": [0.5] * N_JOINTS, "prompt": "p"}, [0])
    assert out["action"].shape == (16, N_JOINTS) and np.allclose(out["action"], 0.5)
    t.reset([0])
    assert Counting.resets == 1
    InprocTransport(HoldPose16()).reset()  # a policy without reset() is fine


def test_load_served_parses_module_and_class():
    assert isinstance(load_served("policy.s0:HoldPose16"), HoldPose16)
    import pytest
    with pytest.raises(ValueError):
        load_served("policy.s0.HoldPose16")
