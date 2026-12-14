"""Event time: every deadline in this repo is Asia/Seoul wall-clock time, whatever the host's TZ is.

``DEXBENCH_REHEARSAL_SHIFT_MIN`` (rehearsals only; unset on site) moves this clock back by that many minutes, so a
rehearsal run in the afternoon sees the morning's schedule. File times are not shifted, so the idle check reads 0."""
from __future__ import annotations

import math
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def rehearsal_shift_min() -> float:
    """The shift in minutes; 0 when unset or not a finite number within a day."""
    try:
        shift = float(os.environ.get("DEXBENCH_REHEARSAL_SHIFT_MIN") or 0)
    except ValueError:
        return 0.0
    return shift if math.isfinite(shift) and abs(shift) <= 24 * 60 else 0.0


def now_kst() -> datetime:
    return datetime.now(KST) - timedelta(minutes=rehearsal_shift_min())


def _left(at: str, now: datetime) -> str:
    t = datetime.fromisoformat(at)
    mins = int((t - now).total_seconds() // 60)
    return f"{t.astimezone(KST):%H:%M} ({mins} min left)" if mins >= 0 else f"{t.astimezone(KST):%H:%M} (passed)"


def status_lines(state: dict | None, now: datetime) -> list[str]:
    """What an agent needs to judge time: now, and the conductor's strategy deadline and freeze."""
    head = f"now {now:%Y-%m-%d %H:%M} KST"
    if not state:
        return [head, "no runs/conductor_state.json (no conductor deadline)"]
    try:
        limits = [datetime.fromisoformat(state[k]) for k in ("deadline_at", "freeze_at")]
        if any(t.tzinfo is None for t in limits):
            return [head, "runs/conductor_state.json has times without a zone (not written by the conductor)"]
        if any(t.astimezone(KST).date() != now.date() for t in limits):
            return [head, "runs/conductor_state.json is from another day (no conductor deadline today)"]
        return [head, f"strategy {state.get('strategy')} deadline {_left(state['deadline_at'], now)}, "
                      f"freeze {_left(state['freeze_at'], now)}"]
    except (KeyError, TypeError, ValueError):
        return [head, "runs/conductor_state.json unreadable; try again in a few seconds"]


def main() -> int:
    import json
    from pathlib import Path
    path = Path("runs/conductor_state.json")
    try:
        state = json.loads(path.read_text()) if path.exists() else None
    except (OSError, ValueError):  # the conductor may be rewriting it
        state = {"unreadable": True}
    print("\n".join(status_lines(state, now_kst())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
