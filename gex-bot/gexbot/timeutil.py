from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
RTH_OPEN = time(9, 30)
RTH_CLOSE = time(16, 0)


def now_et() -> datetime:
    return datetime.now(tz=ET)


def market_open(now: datetime | None = None) -> bool:
    """Regular session, Mon-Fri. Holidays aren't checked: on a holiday ThetaData just returns no data."""
    now = now or now_et()
    return now.weekday() < 5 and RTH_OPEN <= now.time() < RTH_CLOSE


def parse_hhmm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))
