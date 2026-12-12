"""TwoDayPatternAnalyzer, Expiry/Weekday/Event factors and the MarketProbabilityEngine.

Probability model (documented, empirical, refit at every prediction from sessions before the target):

  p0           = (trending sessions + 1) / (sessions + 2)                    base rate, Beta(1,1) prior
  for each factor f in {two-day pattern, weekday, expiry, event, previous-session range}:
      cases    = past sessions sharing the target's value of f
      p_f      = (trending cases + m * p0) / (cases + m)                     shrunk toward p0, m = prior_strength
      lift_f   = logit(p_f) - logit(p0)                                      applied only if cases >= min_cell
  logit(p)     = logit(p0) + sum(lift_f)

The factors are combined as if independent (a naive-Bayes approximation). That is a modelling
assumption, so calibration is measured out of sample by the walk-forward backtest and reported next to
every prediction. Nothing is assumed in advance: "two consolidating sessions raise the chance of a
trend", "Fridays trend less" and "expiry days move more" are hypotheses whose sign and size come
entirely from the data. If the data shows the opposite, the model shows the opposite.

Events: a high-impact event on the target session (from the admin-maintained event calendar) stops a
two-day pattern from pulling the forecast toward consolidation. If past events are too few to quantify
their effect, confidence is capped at LOW, so no regime-specific recommendation is made.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import CONSOLIDATING, TRENDING

WEEKDAYS = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
FACTOR_LABELS = {"pattern": "Two-day pattern", "weekday": "Weekday", "expiry": "Expiry session",
                 "event": "Scheduled event", "prev_range": "Previous session's range vs ATR"}


def _logit(p: float) -> float:
    return math.log(p / (1 - p))


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


# --------------------------------------------------------------------------------------------------
# Two-day pattern
# --------------------------------------------------------------------------------------------------
def pattern(d2: dict | None, d1: dict | None) -> str:
    """d2 = day before the previous session, d1 = previous session."""
    if not d2 or not d1 or d2.get("classification") not in (TRENDING, CONSOLIDATING) \
            or d1.get("classification") not in (TRENDING, CONSOLIDATING):
        return "INSUFFICIENT_DATA"
    c2, c1 = d2["classification"], d1["classification"]
    if c2 == CONSOLIDATING and c1 == CONSOLIDATING:
        return "CONSECUTIVE_CONSOLIDATION"
    if c2 == TRENDING and c1 == TRENDING:
        return "CONSECUTIVE_TREND" if d2["direction"] == d1["direction"] else "OPPOSITE_TRENDS"
    return "TREND_THEN_CONSOLIDATION" if c2 == TRENDING else "CONSOLIDATION_THEN_TREND"


PATTERN_TEXT = {
    "CONSECUTIVE_CONSOLIDATION": "two consecutive consolidating sessions",
    "CONSECUTIVE_TREND": "two consecutive trending sessions in the same direction",
    "OPPOSITE_TRENDS": "two trending sessions in opposite directions",
    "TREND_THEN_CONSOLIDATION": "a trending session followed by a consolidating one",
    "CONSOLIDATION_THEN_TREND": "a consolidating session followed by a trending one",
    "INSUFFICIENT_DATA": "insufficient data for the previous two sessions",
}


def range_bucket(range_atr, cfg) -> str | None:
    if range_atr is None or (isinstance(range_atr, float) and np.isnan(range_atr)):
        return None
    return "wide" if range_atr >= cfg.volatile_range_atr else "quiet" if range_atr <= cfg.quiet_range_atr else "normal"


def direction_bias(d2: dict, d1: dict, pat: str) -> tuple[str, str]:
    """Descriptive bias from the last two sessions (not a probability)."""
    if pat == "INSUFFICIENT_DATA":
        return "NEUTRAL", "not enough data"
    if pat == "CONSECUTIVE_TREND":
        return d1["direction"], f"both sessions trended {d1['direction'].lower()}"
    if pat == "OPPOSITE_TRENDS":
        return "NEUTRAL", "the two sessions trended in opposite directions (reversal / conflicting sentiment)"
    if pat == "CONSOLIDATION_THEN_TREND":
        return d1["direction"], f"the previous session broke out {d1['direction'].lower()}"
    if pat == "TREND_THEN_CONSOLIDATION":
        clv = d1.get("close_location")
        held = clv is not None and ((d2["direction"] == "BULLISH" and clv >= 0.5)
                                    or (d2["direction"] == "BEARISH" and clv <= 0.5))
        net_with = (d1["close"] - d2["open"]) * (1 if d2["direction"] == "BULLISH" else -1) > 0
        if held and net_with:
            return d2["direction"], (f"consolidation after a {d2['direction'].lower()} trend held on the trend side "
                                     "of its range")
        return "NEUTRAL", "consolidation after the trend did not hold the trend's side of the range"
    # consecutive consolidation: bias only if the two-day net move is material vs ATR
    atr = d1.get("atr_prev")
    net = d1["close"] - d2["open"]
    if atr and abs(net) >= 0.5 * atr:
        return ("BULLISH" if net > 0 else "BEARISH"), f"two-day net move {net:+,.0f} is {abs(net) / atr:.2f}x ATR"
    return "NEUTRAL", "no material two-day net move"


# --------------------------------------------------------------------------------------------------
# Feature rows: one per session whose previous two sessions are the actual previous exchange sessions
# --------------------------------------------------------------------------------------------------
def build_rows(table: pd.DataFrame, sessions: list[str], expiry: dict, events: dict, cfg) -> pd.DataFrame:
    """expiry: {"dates": set[str], "known_from": str|None, "known_to": str|None}
    events: {"by_day": {day: event}, "known_from": str|None}"""
    pos = {s: i for i, s in enumerate(sessions)}
    days = list(table.index)
    out = []
    for i in range(2, len(days)):
        t, p1, p2 = days[i], days[i - 1], days[i - 2]
        if t not in pos or p1 not in pos or p2 not in pos or pos[t] - pos[p1] != 1 or pos[p1] - pos[p2] != 1:
            continue                                            # a missing session breaks the sequence
        d1, d2, cur = table.loc[p1].to_dict(), table.loc[p2].to_dict(), table.loc[t]
        out.append({"day": t, "y": int(cur["classification"] == TRENDING),
                    "pattern": pattern(d2, d1), "weekday": WEEKDAYS[int(cur["weekday"])],
                    "expiry": expiry_flag(t, expiry), "event": event_flag(t, events),
                    "prev_range": range_bucket(d1.get("range_atr"), cfg),
                    "range_atr": cur.get("range_atr")})
    return pd.DataFrame(out, columns=["day", "y", "pattern", "weekday", "expiry", "event", "prev_range", "range_atr"])


def expiry_flag(day: str, expiry: dict) -> bool | None:
    lo, hi = expiry.get("known_from"), expiry.get("known_to")
    if not lo or not hi or not lo <= day <= hi:
        return None                                            # outside the known calendar: unknown, not False
    return day in expiry["dates"]


def event_flag(day: str, events: dict) -> bool | None:
    if day in events.get("by_day", {}):
        return True
    lo = events.get("known_from")
    return False if lo and day >= lo else None


# --------------------------------------------------------------------------------------------------
# Probability engine
# --------------------------------------------------------------------------------------------------
def predict(hist: pd.DataFrame, target: dict, cfg) -> dict:
    """hist: rows from build_rows() strictly before the target. target: factor values for the target."""
    n = len(hist)
    if n < cfg.min_history or target.get("pattern") == "INSUFFICIENT_DATA":
        return {"status": "insufficient_data", "history_sessions": n,
                "reason": (f"only {n} classified sessions of history (need {cfg.min_history})"
                           if n < cfg.min_history else "previous two sessions unavailable")}
    k = int(hist["y"].sum())
    p0 = (k + 1) / (n + 2)
    m = cfg.prior_strength
    logit = _logit(p0)
    factors = []
    event_today = bool(target.get("event"))
    event_cell_ok = True
    for f in ("pattern", "weekday", "expiry", "event", "prev_range"):
        v = target.get(f)
        row = {"factor": f, "label": FACTOR_LABELS[f], "value": v, "applied": False}
        if v is None:
            row["note"] = "unknown for the target session"
            factors.append(row)
            continue
        cell = hist[hist[f].astype(object) == v] if f in hist else hist.iloc[0:0]
        nf, kf = len(cell), int(cell["y"].sum()) if len(cell) else 0
        row.update(cases=nf, trending_cases=kf, trending_rate=(kf / nf) if nf else None)
        if nf < cfg.min_cell:
            row["note"] = f"only {nf} past cases (need {cfg.min_cell}); not applied"
            if f == "event" and event_today:
                event_cell_ok = False
            factors.append(row)
            continue
        pf = (kf + m * p0) / (nf + m)
        lift = _logit(min(max(pf, 1e-6), 1 - 1e-6)) - _logit(p0)
        if f == "pattern" and event_today and lift < 0:
            row["note"] = "not applied: a scheduled high-impact event overrides a consolidation tilt"
            factors.append(row)
            continue
        row.update(applied=True, shrunk_rate=pf, effect_pct_points=(pf - p0) * 100)
        logit += lift
        factors.append(row)
    p = min(max(_sigmoid(logit), cfg.prob_floor), 1 - cfg.prob_floor)
    # Confidence rests on the two-day pattern's own evidence: how far its historical trending rate sits
    # from the base rate, in binomial standard errors. Small or noisy effects give LOW confidence.
    pat_row = factors[0]
    n_pat = pat_row.get("cases", 0) if pat_row.get("applied") else 0
    z = 0.0
    if n_pat:
        se = math.sqrt(p0 * (1 - p0) / n_pat)
        z = (pat_row["trending_rate"] - p0) / se if se > 0 else 0.0
        pat_row["z_score"] = z
    edge = abs(p - 0.5)
    if edge >= cfg.high_edge and n_pat >= cfg.high_n and abs(z) >= cfg.high_z:
        conf = "HIGH"
    elif edge >= cfg.medium_edge and n_pat >= cfg.medium_n and abs(z) >= cfg.medium_z:
        conf = "MEDIUM"
    else:
        conf = "LOW"
    caps = []
    if event_today and not event_cell_ok:
        conf = "LOW"
        caps.append("a high-impact event is scheduled and past events are too few to quantify its effect")
    score = round(min(1.0, 2 * edge) * min(1.0, abs(z) / cfg.high_z), 3)
    expected = "INSUFFICIENT_CONFIDENCE" if conf == "LOW" else (TRENDING if p >= 0.5 else CONSOLIDATING)
    return {"status": "ok", "history_sessions": n, "base_rate": p0, "trending_probability": p,
            "consolidating_probability": 1 - p, "expected_regime": expected,
            "leaning": TRENDING if p >= 0.5 else CONSOLIDATING, "confidence": conf, "confidence_score": score,
            "confidence_caps": caps, "factors": factors}


def reason_text(pred: dict, pat: str) -> str:
    if pred["status"] != "ok":
        return pred["reason"]
    parts = [f"Base rate: {pred['base_rate']:.0%} of the last {pred['history_sessions']} sessions trended."]
    for f in pred["factors"]:
        if f.get("applied"):
            v = f["value"]
            lead = {"pattern": f"After {PATTERN_TEXT.get(v, v)}",
                    "weekday": f"On {str(v).title()}s",
                    "expiry": "On expiry sessions" if v else "On non-expiry sessions",
                    "event": "On high-impact event sessions" if v else "On sessions without a high-impact event",
                    "prev_range": f"After a {v}-range session (range vs ATR)"}[f["factor"]]
            parts.append(f"{lead}, {f['trending_rate']:.0%} of {f['cases']} past sessions trended "
                         f"({f['effect_pct_points']:+.1f} pts after shrinkage).")
        elif f.get("note") and f["value"] is not None:
            parts.append(f"{f['label']} ({f['value']}): {f['note']}.")
    for c in pred["confidence_caps"]:
        parts.append(f"Confidence capped: {c}.")
    if pred["expected_regime"] == "INSUFFICIENT_CONFIDENCE":
        parts.append(f"Leaning {pred['leaning'].lower()} at {pred['trending_probability']:.0%}, but the evidence is "
                     "too weak to act on.")
    return " ".join(parts)
