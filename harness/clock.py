"""Event time: every deadline in this repo is Asia/Seoul wall-clock time, whatever the host's TZ is."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")


def now_kst() -> datetime:
    return datetime.now(KST)
