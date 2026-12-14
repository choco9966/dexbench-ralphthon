"""Event time: every deadline in this repo is Asia/Seoul wall-clock time, whatever the host's TZ is.

``DEXBENCH_REHEARSAL_SHIFT_MIN`` (rehearsals only; unset on site) moves this clock back by that many minutes, so a
rehearsal run in the afternoon sees the morning's schedule. File times are not shifted, so the idle check reads 0."""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now_kst() -> datetime:
    try:
        shift = float(os.environ.get("DEXBENCH_REHEARSAL_SHIFT_MIN") or 0)
    except ValueError:
        shift = 0.0
    return datetime.now(KST) - timedelta(minutes=shift)
