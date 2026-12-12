"""Exchange session sequencing: weekdays minus the admin-maintained holiday list (IST dates).

Used wherever "previous session" or "next session" matters, so nothing subtracts calendar days.
Special sessions (e.g. Muhurat) are not regular sessions and are excluded from market data upstream.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

MARKET_OPEN = time(9, 15)


class ExchangeSessions:
    def __init__(self, holidays):
        self.holidays = set(holidays or [])

    def is_session(self, d: date | str) -> bool:
        d = date.fromisoformat(d) if isinstance(d, str) else d
        return d.weekday() < 5 and d.isoformat() not in self.holidays

    def next(self, day: str) -> str:
        d = date.fromisoformat(day)
        while True:
            d += timedelta(days=1)
            if self.is_session(d):
                return d.isoformat()

    def previous(self, day: str) -> str:
        d = date.fromisoformat(day)
        while True:
            d -= timedelta(days=1)
            if self.is_session(d):
                return d.isoformat()

    def between(self, start: str, end: str) -> list[str]:
        """Sessions from start to end inclusive."""
        d, out = date.fromisoformat(start), []
        while d.isoformat() <= end:
            if self.is_session(d):
                out.append(d.isoformat())
            d += timedelta(days=1)
        return out

    def target(self, now: datetime) -> str:
        """The session a pre-market decision is for: today before the open, otherwise the next session."""
        today = now.date()
        if self.is_session(today) and now.time() < MARKET_OPEN:
            return today.isoformat()
        return self.next(today.isoformat())
