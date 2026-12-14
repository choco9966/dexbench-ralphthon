"""One synchronous Astra call through the Responses API that must answer with one allowed tool call.

The policy (S3) calls :func:`call_astra`; every call is reserved in the cost ledger first and settled after.
The API key is read from ``OPENAI_API_KEY`` by the transport and never written anywhere.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import math
import os
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import numpy as np
from PIL import Image

from harness.budget import Ledger

API_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6-astra"
Reason = Literal["ok", "schema", "timeout", "budget", "refused", "http"]


@dataclass
class AstraResult:
    ok: bool
    tool: str | None
    args: dict | None
    reason: Reason
    usage: dict = field(default_factory=dict)
    latency_s: float = 0.0


def _png_data_url(image: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(np.asarray(image, dtype=np.uint8)).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def http_transport(payload: dict, timeout: float) -> dict:
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise OSError("OPENAI_API_KEY is not set")
    req = urllib.request.Request(API_URL, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _valid(value: Any, schema: dict) -> bool:
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return False
        props = schema.get("properties", {})
        if any(k not in value for k in schema.get("required", [])):
            return False
        if schema.get("additionalProperties") is False and set(value) - set(props):
            return False
        return all(_valid(value[k], props[k]) for k in value if k in props)
    if kind == "array":
        if not isinstance(value, list):
            return False
        if "minItems" in schema and len(value) < schema["minItems"]:
            return False
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            return False
        return all(_valid(v, schema.get("items", {})) for v in value)
    if kind in ("number", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return False
        if kind == "integer" and not float(value).is_integer():
            return False
        if "minimum" in schema and value < schema["minimum"]:
            return False
        if "maximum" in schema and value > schema["maximum"]:
            return False
    elif kind == "string" and not isinstance(value, str):
        return False
    elif kind == "boolean" and not isinstance(value, bool):
        return False
    if "enum" in schema and value not in schema["enum"]:
        return False
    return True


def _price() -> tuple[float, float]:
    """USD per input and output token: DexBench's own price for gpt-6-astra (``vlm_agent/backend.py``
    ``PRICE_PER_MTOK``, 10 and 50) unless set on site."""
    return (float(os.environ.get("ASTRA_USD_PER_MTOK_IN", 10)) / 1e6,
            float(os.environ.get("ASTRA_USD_PER_MTOK_OUT", 50)) / 1e6)


def call_astra(system: str, user: str, images: dict[str, np.ndarray], tools: list[dict], *, run_id: str,
               ledger: Ledger, model: str | None = None, timeout_s: float = 120, max_output_tokens: int = 4000,
               est_usd: float | None = None,
               transport: Callable[[dict, float], dict] | None = None) -> AstraResult:
    model = model or os.environ.get("ASTRA_MODEL", DEFAULT_MODEL)
    p_in, p_out = _price()
    floor = 4000 * p_in + max_output_tokens * p_out + 0.005 * len(images)
    estimate = max(est_usd, floor) if est_usd is not None and math.isfinite(est_usd) else floor
    res_id = ledger.reserve(run_id, estimate)
    if res_id is None:
        return AstraResult(False, None, None, "budget")
    effort = os.environ.get("ASTRA_REASONING_EFFORT", "low")  # "" or "none": a model without reasoning
    content = [{"type": "input_text", "text": user}]
    content += [{"type": "input_image", "image_url": _png_data_url(img)} for img in images.values()]
    payload = {"model": model, "input": [{"role": "system", "content": system}, {"role": "user", "content": content}],
               "tools": tools, "tool_choice": "required", "max_output_tokens": max_output_tokens,
               # reasoning tokens count against max_output_tokens: too small a cap ends the answer before the call
               **({"reasoning": {"effort": effort}} if effort not in ("", "none") else {})}
    t0 = time.time()
    try:
        response = (transport or http_transport)(payload, timeout_s)
    except TimeoutError:
        ledger.settle(res_id, estimate, reason="timeout", model=model)
        return AstraResult(False, None, None, "timeout", latency_s=time.time() - t0)
    except OSError as error:
        reason: Reason = "timeout" if "timed out" in str(error) else "http"
        ledger.settle(res_id, estimate, reason=reason, model=model)
        return AstraResult(False, None, None, reason, latency_s=time.time() - t0)
    except (http.client.HTTPException, ValueError, TypeError):  # a broken connection or a body that is not JSON
        ledger.settle(res_id, estimate, reason="http", model=model)
        return AstraResult(False, None, None, "http", latency_s=time.time() - t0)
    latency = time.time() - t0
    try:
        usage = response.get("usage") or {}
        cost = usage.get("input_tokens", 0) * p_in + usage.get("output_tokens", 0) * p_out if usage else estimate
        calls = [o for o in response.get("output") or [] if isinstance(o, dict) and o.get("type") == "function_call"]
    except (AttributeError, TypeError):
        ledger.settle(res_id, estimate, reason="schema", model=model)
        return AstraResult(False, None, None, "schema", latency_s=latency)
    by_name = {t["name"]: t for t in tools}
    reason: Reason = "ok"
    tool = args = None
    if not calls:
        reason = "refused"
    else:
        tool = calls[0].get("name")
        try:
            args = json.loads(calls[0].get("arguments") or "{}")
        except ValueError:
            args = None
        if tool not in by_name or args is None or not _valid(args, by_name[tool].get("parameters", {})):
            reason, tool, args = "schema", None, None
    ledger.settle(res_id, cost, reason=reason, model=model, latency_s=round(latency, 2))
    return AstraResult(reason == "ok", tool, args, reason, usage, latency)
