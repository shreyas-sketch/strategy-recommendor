"""MarketRegimeClassifier: classify one completed session from its OHLC.

Directional movement and overall movement are different things:
* the body |close - open| measures how far the session actually travelled from its open;
* the range high - low measures how much it moved in total.

A session is TRENDING only when the body is a large share of the range, the close sits near the end of
the range in the body's direction, and (when enough history exists) the body is large relative to the
previous sessions' ATR. A wide-range session that closes near its open is CONSOLIDATING
(VOLATILE_DIRECTIONLESS), however large its range.

ATR uses only sessions *before* the one being classified, so a session never sets its own yardstick.
Thresholds live in RegimeConfig and are configurable; the backtest reports how they perform.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from . import CONSOLIDATING, TRENDING


@dataclass(frozen=True)
class RegimeConfig:
    # --- session classification -------------------------------------------------------------------
    body_ratio_trend: float = 0.5        # body / range at or above this can be directional
    close_location_trend: float = 0.7    # close in the top 30% (bull) / bottom 30% (bear) of the range
    body_atr_trend: float = 0.5          # body / prior ATR at or above this (skipped when ATR unknown)
    volatile_range_atr: float = 1.2      # range / prior ATR at or above this = wide-range session
    quiet_range_atr: float = 0.8         # range / prior ATR at or below this = quiet session
    atr_period: int = 14
    # --- probability model ------------------------------------------------------------------------
    min_history: int = 60                # classified sessions needed before predicting at all
    prior_strength: float = 20.0         # pseudo-observations shrinking each factor toward the base rate
    min_cell: int = 10                   # a factor with fewer historical cases is not applied
    high_edge: float = 0.15              # |p - 0.5| for HIGH confidence ...
    high_n: int = 40                     # ... with at least this many cases of the two-day pattern
    medium_edge: float = 0.07
    medium_n: int = 20
    high_z: float = 3.0                  # pattern effect vs base rate, in binomial standard errors
    medium_z: float = 2.0
    prob_floor: float = 0.02
    # --- strategy selection -----------------------------------------------------------------------
    min_regime_days: int = 15            # strategy days in the regime needed to be "proven"
    min_profit_factor: float = 1.0       # in the regime (strictly above)
    lower_quantile: float = 0.10         # conservative end of the bootstrap interval of the regime mean
    bootstrap: int = 400
    seed: int = 7
    recent_window: int = 60              # most recent strategy days used for "recent performance"
    weights: dict = field(default_factory=lambda: {"recent": 0.25, "expiry": 0.5, "tail": 0.02})

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_overrides(cls, overrides: dict | None) -> "RegimeConfig":
        base = cls()
        if not overrides:
            return base
        known = {f for f in asdict(base)}
        bad = set(overrides) - known
        if bad:
            raise ValueError(f"Unknown regime setting(s): {', '.join(sorted(bad))}")
        vals = {}
        for k, v in overrides.items():
            cur = getattr(base, k)
            vals[k] = {**cur, **v} if isinstance(cur, dict) else type(cur)(v)
        cfg = cls(**{**asdict(base), **vals})
        for k in ("body_ratio_trend", "close_location_trend", "lower_quantile"):
            if not 0 < getattr(cfg, k) < 1:
                raise ValueError(f"{k} must be between 0 and 1")
        if cfg.close_location_trend <= 0.5:
            raise ValueError("close_location_trend must be above 0.5")
        if cfg.quiet_range_atr >= cfg.volatile_range_atr:
            raise ValueError("quiet_range_atr must be below volatile_range_atr")
        return cfg


def valid_ohlc(o, h, l, c) -> str | None:
    """Reason the bar is invalid, or None."""
    vals = (o, h, l, c)
    if any(v is None or not math.isfinite(float(v)) or float(v) <= 0 for v in vals):
        return "missing or non-positive price"
    if h < max(o, c) - 1e-9 or l > min(o, c) + 1e-9 or h < l:
        return "high/low inconsistent with open/close"
    return None


def classify(o: float, h: float, l: float, c: float, atr_prev: float | None = None,
             prev_close: float | None = None, cfg: RegimeConfig = RegimeConfig()) -> dict:
    bad = valid_ohlc(o, h, l, c)
    if bad:
        return {"classification": "INVALID", "reason": bad}
    rng, body = h - l, abs(c - o)
    out = {"open": o, "high": h, "low": l, "close": c, "range": rng, "body": body,
           "atr_prev": atr_prev, "gap": (o - prev_close) if prev_close else None,
           "gap_pct": (o / prev_close - 1) * 100 if prev_close else None}
    if rng <= 0:
        return {**out, "classification": CONSOLIDATING, "subtype": "FLAT", "direction": "NEUTRAL",
                "body_ratio": None, "close_location": None, "range_atr": None, "body_atr": None,
                "reason": "no price movement"}
    br, clv = body / rng, (c - l) / rng
    atr_ok = atr_prev is not None and atr_prev > 0 and math.isfinite(atr_prev)
    range_atr = rng / atr_prev if atr_ok else None
    body_atr = body / atr_prev if atr_ok else None
    out.update(body_ratio=br, close_location=clv, range_atr=range_atr, body_atr=body_atr)
    # Directional consistency: did the close-to-close move agree with the session's own body?
    out["consistent_with_prev_close"] = (None if not prev_close else
                                         (c > o and c > prev_close) or (c < o and c < prev_close))
    big_body = br >= cfg.body_ratio_trend and (not atr_ok or body_atr >= cfg.body_atr_trend)
    if c > o and big_body and clv >= cfg.close_location_trend:
        cls_, sub, d = TRENDING, "BULLISH", "BULLISH"
    elif c < o and big_body and clv <= 1 - cfg.close_location_trend:
        cls_, sub, d = TRENDING, "BEARISH", "BEARISH"
    else:
        cls_, d = CONSOLIDATING, "NEUTRAL"
        if not atr_ok:
            sub = "UNSPECIFIED"
        elif range_atr >= cfg.volatile_range_atr:
            sub = "VOLATILE_DIRECTIONLESS"
        elif range_atr <= cfg.quiet_range_atr:
            sub = "QUIET_RANGE"
        else:
            sub = "NORMAL_RANGE"
    why = []
    if cls_ == TRENDING:
        why.append(f"body is {br:.0%} of the range and the close is at {clv:.0%} of the range")
        if atr_ok:
            why.append(f"body is {body_atr:.2f}x the prior ATR")
    else:
        if br < cfg.body_ratio_trend:
            why.append(f"close finished near the open (body only {br:.0%} of the range)")
        elif not (clv >= cfg.close_location_trend or clv <= 1 - cfg.close_location_trend):
            why.append(f"close at {clv:.0%} of the range, not near either end")
        elif atr_ok and body_atr < cfg.body_atr_trend:
            why.append(f"body only {body_atr:.2f}x the prior ATR")
        if sub == "VOLATILE_DIRECTIONLESS":
            why.append(f"wide range ({range_atr:.2f}x ATR) but no sustained direction")
    if not atr_ok:
        why.append("ATR unavailable (too little prior history): classified on body and close location only")
    return {**out, "classification": cls_, "subtype": sub, "direction": d, "reason": "; ".join(why)}


def session_table(daily: pd.DataFrame, cfg: RegimeConfig = RegimeConfig()) -> pd.DataFrame:
    """daily: index = IST date strings, columns open/high/low/close (completed regular sessions only).
    Returns one classified row per valid session, with ATR from earlier sessions only."""
    if daily is None or daily.empty:
        return pd.DataFrame(columns=["classification", "subtype", "direction"])
    d = daily.sort_index()[["open", "high", "low", "close"]].astype(float)
    reasons = [valid_ohlc(*r) for r in d.itertuples(index=False)]
    invalid = pd.Series(reasons, index=d.index)
    d = d[invalid.isna()]
    prev_c = d["close"].shift(1)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - prev_c).abs(), (d["low"] - prev_c).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / cfg.atr_period, adjust=False, min_periods=cfg.atr_period).mean()
    atr_prev = atr.shift(1)                                    # never includes the session itself
    rows = {}
    for day, o, h, l, c, a, pc in zip(d.index, d["open"], d["high"], d["low"], d["close"], atr_prev, prev_c):
        rows[day] = classify(o, h, l, c, None if pd.isna(a) else float(a), None if pd.isna(pc) else float(pc), cfg)
    t = pd.DataFrame.from_dict(rows, orient="index")
    t.attrs["invalid"] = {k: v for k, v in invalid.dropna().items()}
    t["weekday"] = pd.to_datetime(t.index).weekday
    t["trending"] = (t["classification"] == TRENDING).astype(int)
    return t

