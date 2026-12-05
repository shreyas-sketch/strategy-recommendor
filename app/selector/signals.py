"""External strategy signals (KC Trend and any other strategy driven by Tradetron runtime variables).

The KC strategies trade on runtime keys set by an external indicator system (Renko bricks + 9 EMA +
Supertrend). That system's producer specification, key mapping and timestamped history have not been
supplied (OQ-2), so no verified source is registered and every such strategy is reported as
`external_signal_unverified`. The signal is never approximated from candles or by an AI model.

A real source plugs in by implementing `SignalSource` and being registered as verified for the
runtime keys it serves, once its specification has been checked against the original.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

RUNTIME_RE = re.compile(r"runtime variable '([A-Za-z0-9_]+)' \(set outside this strategy\)")


def runtime_keys(logic: str) -> list[str]:
    """Runtime variables a strategy depends on, as written by the tt-strategy/v2 importer."""
    return sorted(set(RUNTIME_RE.findall(logic or "")))


@dataclass(frozen=True)
class SignalReading:
    key: str
    value: float
    observed_at: datetime          # when the producer published it (tz-aware)
    confirmed: bool                # brick/bar closed; never True for a still-forming value
    source: str


class SignalSource(Protocol):
    name: str
    verified: bool                 # True only after the owner-supplied specification was checked

    def keys(self) -> set[str]: ...

    def reading(self, key: str, as_of: datetime) -> SignalReading | None:
        """The latest *confirmed* reading published at or before `as_of`, or None."""


class SignalRegistry:
    def __init__(self, sources: list[SignalSource] | None = None):
        self.sources = list(sources or [])

    def status(self, keys: list[str]) -> tuple[bool, str]:
        """(available, reason) for a strategy that needs `keys`."""
        if not keys:
            return True, ""
        for k in keys:
            src = next((s for s in self.sources if k in s.keys()), None)
            if src is None:
                return False, f"no signal source registered for runtime key {k}"
            if not src.verified:
                return False, f"signal source {src.name} for {k} is not verified"
        return True, ""

    def reading(self, key: str, as_of: datetime) -> SignalReading | None:
        for s in self.sources:
            if s.verified and key in s.keys():
                r = s.reading(key, as_of)
                if r is not None and r.confirmed and r.observed_at <= as_of:
                    return r
        return None
