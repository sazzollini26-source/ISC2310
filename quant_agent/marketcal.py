"""NYSE session calendar shared by the broker, the risk gate and the agent."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")

# 2026 NYSE full-day closures and early (13:00 ET) closes.
NYSE_HOLIDAYS_2026 = {
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
}
NYSE_EARLY_CLOSE_2026 = {date(2026, 11, 27), date(2026, 12, 24)}


def is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in NYSE_HOLIDAYS_2026


def _close_time(day: date) -> time:
    return time(13, 0) if day in NYSE_EARLY_CLOSE_2026 else time(16, 0)


def nyse_is_open(now: datetime) -> bool:
    """True while the NYSE regular session is open at ``now``."""
    et = now.astimezone(ET)
    if not is_trading_day(et.date()):
        return False
    return time(9, 30) <= et.time() < _close_time(et.date())


def last_completed_session(now: datetime) -> date:
    """The most recent trading session whose close has already happened."""
    et = now.astimezone(ET)
    day = et.date()
    if is_trading_day(day) and et.time() >= _close_time(day):
        return day
    day -= timedelta(days=1)
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day
