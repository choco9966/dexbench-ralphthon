"""The strategy's flags, as the harness passes them (``DEXBENCH_STRATEGY_FLAGS``, JSON)."""
from __future__ import annotations

import json
import os


def flags() -> dict:
    return json.loads(os.environ.get("DEXBENCH_STRATEGY_FLAGS") or "{}")
