import json

import numpy as np
import pytest

from harness.astra import AstraResult, call_astra
from harness.budget import Ledger

TOOLS = [{"type": "function", "name": "regrasp", "description": "retry the grasp",
          "parameters": {"type": "object", "required": ["lateral_m"],
                         "properties": {"lateral_m": {"type": "number", "minimum": -0.05, "maximum": 0.05}}}}]
IMG = {"camera_palm_left": np.zeros((360, 640, 3), np.uint8)}


def ok_response(name="regrasp", args=None, tin=1000, tout=50):
    return {"output": [{"type": "function_call", "name": name, "arguments": json.dumps(args if args is not None else {"lateral_m": 0.01})}],
            "usage": {"input_tokens": tin, "output_tokens": tout}}


def test_reserve_settle_and_persistence(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=1.0, max_calls_per_run=10)
    r = led.reserve("run1", 0.4)
    assert r and abs(led.reserved() - 0.4) < 1e-9
    led.settle(r, 0.1)
    assert abs(led.spent() - 0.1) < 1e-9 and led.reserved() == 0
    again = Ledger(tmp_path / "l.jsonl", max_usd=1.0, max_calls_per_run=10)
    assert abs(again.spent() - 0.1) < 1e-9


def test_reserve_refuses_over_budget_counting_open_reservations(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=1.0, max_calls_per_run=10)
    assert led.reserve("a", 0.6)
    assert led.reserve("a", 0.5) is None  # 0.6 open + 0.5 > 1.0
    assert led.reserve("a", 0.4)


def test_reserve_refuses_past_calls_per_run(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=100, max_calls_per_run=2)
    assert led.reserve("a", 0.01) and led.reserve("a", 0.01)
    assert led.reserve("a", 0.01) is None
    assert led.reserve("b", 0.01)
    assert led.calls("a") == 2


def test_call_ok_and_settles_actual_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-SECRETVALUE")
    seen = {}

    def transport(payload, timeout):
        seen["payload"] = payload
        return ok_response()

    led = Ledger(tmp_path / "l.jsonl", max_usd=5, max_calls_per_run=10)
    res = call_astra("sys", "user", IMG, TOOLS, run_id="r", ledger=led, model="m", transport=transport)
    assert res.ok and res.reason == "ok" and res.tool == "regrasp" and res.args == {"lateral_m": 0.01}
    assert res.usage["input_tokens"] == 1000
    assert led.reserved() == 0 and led.spent() > 0
    assert "SECRETVALUE" not in json.dumps(seen["payload"])
    assert "SECRETVALUE" not in (tmp_path / "l.jsonl").read_text()
    assert seen["payload"]["model"] == "m" and seen["payload"]["tool_choice"] == "required"
    content = seen["payload"]["input"][1]["content"]
    assert any(c["type"] == "input_image" and c["image_url"].startswith("data:image/png;base64,") for c in content)


@pytest.mark.parametrize("response,reason", [
    (ok_response(name="explode"), "schema"),
    (ok_response(args={"lateral_m": 0.5}), "schema"),          # out of range
    (ok_response(args={}), "schema"),                          # missing required
    ({"output": [{"type": "message", "content": [{"type": "output_text", "text": "no"}]}],
      "usage": {"input_tokens": 10, "output_tokens": 5}}, "refused"),
])
def test_bad_answers(tmp_path, response, reason):
    led = Ledger(tmp_path / "l.jsonl", max_usd=5, max_calls_per_run=10)
    res = call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, model="m", transport=lambda p, t: response)
    assert not res.ok and res.reason == reason and res.tool is None


def test_budget_refusal_never_calls_transport(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=0.001, max_calls_per_run=10)
    called = []
    res = call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, model="m",
                     transport=lambda p, t: called.append(1) or ok_response())
    assert res.reason == "budget" and not called


def test_timeout_and_http_errors(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=5, max_calls_per_run=10)

    def slow(p, t):
        raise TimeoutError("slow")

    def broken(p, t):
        raise OSError("HTTP Error 500")

    assert call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, model="m", transport=slow).reason == "timeout"
    assert call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, model="m", transport=broken).reason == "http"
    assert led.reserved() == 0  # every reservation settled, conservatively at the estimate


def test_ledger_refuses_nan_and_negative_and_settles_bad_cost_at_reservation(tmp_path):
    led = Ledger(tmp_path / "l.jsonl", max_usd=1.0)
    assert led.reserve("a", float("nan")) is None and led.reserve("a", -1.0) is None
    r = led.reserve("a", 0.3)
    led.settle(r, float("nan"))
    assert abs(led.spent() - 0.3) < 1e-9


def test_ledger_lines_are_on_disk_when_the_lock_is_released(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    r = led.reserve("a", 0.1)
    assert r in (tmp_path / "l.jsonl").read_text()


@pytest.mark.parametrize("error", [ValueError("not json"), TypeError("x")])
def test_unexpected_transport_errors_are_settled_not_raised(tmp_path, error):
    led = Ledger(tmp_path / "l.jsonl")

    def bad(payload, timeout):
        raise error
    res = call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, transport=bad)
    assert res.reason == "http" and led.reserved() == 0 and led.spent() > 0


def test_garbage_response_is_schema_and_estimate_has_a_floor(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    res = call_astra("s", "u", IMG, TOOLS, run_id="r", ledger=led, est_usd=0.0,
                     transport=lambda p, t: {"output": None})
    assert res.reason == "refused" and led.reserved() == 0
    first = json.loads((tmp_path / "l.jsonl").read_text().splitlines()[0])
    assert first["usd"] > 0.01  # an agent cannot reserve 0


def test_array_and_non_finite_arguments_are_checked(tmp_path):
    from harness.astra import _valid
    schema = {"type": "array", "items": {"type": "number"}, "maxItems": 2}
    assert _valid([0.1, 0.2], schema) and not _valid("0.1", schema) and not _valid([1, 2, 3], schema)
    assert not _valid(float("nan"), {"type": "number"}) and not _valid(float("inf"), {"type": "number", "maximum": 1})


def test_call_sends_reasoning_effort_and_room_for_it(tmp_path, monkeypatch):
    from harness.astra import call_astra
    from harness.budget import Ledger
    monkeypatch.delenv("ASTRA_REASONING_EFFORT", raising=False)
    sent = {}

    def transport(payload, timeout_s):
        sent.update(payload)
        return {"usage": {"input_tokens": 1, "output_tokens": 1}, "output": []}
    call_astra("s", "u", {}, [{"type": "function", "name": "f", "parameters": {}}], run_id="r",
               ledger=Ledger(tmp_path / "l.jsonl"), transport=transport)
    assert sent["reasoning"] == {"effort": "low"} and sent["max_output_tokens"] >= 4000


def test_reasoning_can_be_turned_off(tmp_path, monkeypatch):
    from harness.astra import call_astra
    from harness.budget import Ledger
    monkeypatch.setenv("ASTRA_REASONING_EFFORT", "none")
    sent = {}
    call_astra("s", "u", {}, [{"type": "function", "name": "f", "parameters": {}}], run_id="r",
               ledger=Ledger(tmp_path / "l.jsonl"),
               transport=lambda p, t: sent.update(p) or {"usage": {}, "output": []})
    assert "reasoning" not in sent
