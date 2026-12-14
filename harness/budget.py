"""A persistent Astra cost ledger: reserve before a call, settle after, refuse past the budget or per-run call cap."""

from __future__ import annotations

import fcntl
import json
import math
import os
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

DEFAULT_MAX_USD = 50.0
DEFAULT_MAX_CALLS_PER_RUN = 200


class Ledger:
    def __init__(self, path: Path, max_usd: float = DEFAULT_MAX_USD,
                 max_calls_per_run: int = DEFAULT_MAX_CALLS_PER_RUN):
        self.path = Path(path)
        self.max_usd = max_usd
        self.max_calls_per_run = max_calls_per_run

    @classmethod
    def from_env(cls) -> "Ledger":
        return cls(Path(os.environ.get("ASTRA_LEDGER_PATH", "runs/astra_ledger.jsonl")),
                   float(os.environ.get("ASTRA_MAX_USD", DEFAULT_MAX_USD)),
                   int(os.environ.get("ASTRA_MAX_CALLS_PER_RUN", DEFAULT_MAX_CALLS_PER_RUN)))

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                f.seek(0)
                yield f
            finally:
                f.flush()  # the line must reach the file before another process may read it
                os.fsync(f.fileno())
                fcntl.flock(f, fcntl.LOCK_UN)

    @staticmethod
    def _events(f) -> list[dict]:
        out = []
        for line in f.read().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    @staticmethod
    def _totals(events: list[dict]) -> tuple[float, float]:
        reserved = {e["id"]: e["usd"] for e in events if e.get("type") == "reserve"}
        spent = 0.0
        for e in events:
            if e.get("type") == "settle":
                reserved.pop(e["id"], None)
                spent += e["usd"]
        return spent, sum(reserved.values())

    def _read(self) -> list[dict]:
        if not self.path.is_file():
            return []
        with self._locked() as f:
            return self._events(f)

    def spent(self) -> float:
        return self._totals(self._read())[0]

    def reserved(self) -> float:
        return self._totals(self._read())[1]

    def calls(self, run_id: str) -> int:
        return sum(1 for e in self._read() if e.get("type") == "reserve" and e.get("run_id") == run_id)

    def reserve(self, run_id: str, est_usd: float) -> str | None:
        with self._locked() as f:
            events = self._events(f)
            spent, reserved = self._totals(events)
            calls = sum(1 for e in events if e.get("type") == "reserve" and e.get("run_id") == run_id)
            if not math.isfinite(est_usd) or est_usd < 0 or spent + reserved + est_usd > self.max_usd \
                    or calls >= self.max_calls_per_run:
                return None
            res_id = uuid.uuid4().hex[:12]
            f.seek(0, os.SEEK_END)
            f.write(json.dumps({"type": "reserve", "id": res_id, "run_id": run_id, "usd": est_usd,
                                "t": time.time()}) + "\n")
            return res_id

    def settle(self, res_id: str, usd: float, **info) -> None:
        """A cost that is not a finite non-negative number is settled at what was reserved."""
        with self._locked() as f:
            if not isinstance(usd, (int, float)) or not math.isfinite(usd) or usd < 0:
                usd = next((e["usd"] for e in self._events(f) if e.get("type") == "reserve" and e["id"] == res_id),
                           0.0)
            f.seek(0, os.SEEK_END)
            f.write(json.dumps({"type": "settle", "id": res_id, "usd": usd, "t": time.time(), **info}) + "\n")

    def run_totals(self, run_id: str) -> tuple[int, float]:
        events = self._read()
        mine = {e["id"] for e in events if e.get("type") == "reserve" and e.get("run_id") == run_id}
        usd = sum(e["usd"] for e in events if e.get("type") == "settle" and e["id"] in mine)
        return len(mine), usd
