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
