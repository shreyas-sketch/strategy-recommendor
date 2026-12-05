"""The selector decision: eligibility -> evidence -> risk -> ranking -> pick or NO_TRADE.

`decide()` is a pure function: the same `DecisionInputs` always give the same decision and the same
`decision_hash`. It reads no clock, file or network. Every candidate appears exactly once, either
ranked or excluded with machine-readable reason codes.

Hard eligibility and publication are separate:
* a hard failure (no evidence, stale data, unverified external signal, not scheduled, ...) removes a
  candidate from ranking, in every mode;
* publication gates (strategy verification pending, risk policy not approved, compliance, horizon or
  intraday publication not approved) never change the ranking; they only decide whether the result may
  be shown to participants. In shadow mode nothing is published regardless.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from . import ENGINE_VERSION
from .evidence import evidence, outcomes
from .policy import RiskPolicy, SelectorConfig
from .registry import Candidate
from .signals import SignalRegistry

REASONS = {
    "verification_blocked": "Strategy definition is blocked",
    "external_signal_unverified": "Depends on an external signal with no verified source",
    "no_historical_evidence": "No historical P&L linked to this strategy",
    "market_data_missing": "No market data for its index",
    "market_data_stale": "Market data for its index is not up to date",
    "regime_unknown": "Current market regime of its index cannot be determined",
    "expiry_calendar_unavailable": "Expiry calendar unavailable for an expiry-restricted strategy",
    "not_scheduled_today": "Does not trade on this session (expiry schedule)",
    "insufficient_history": "Too few historical outcomes for this horizon",
    "insufficient_regime_evidence": "Too few historical outcomes in the current regime",
    "cvar_exceeds_policy": "Tail loss (CVaR 95) exceeds the approved policy",
    "drawdown_exceeds_policy": "Historical drawdown exceeds the approved policy",
    "worst_day_exceeds_policy": "Worst historical day exceeds the approved daily-loss limit",
    "entry_window_unknown": "Entry window not captured, so fresh intraday deployment cannot be confirmed",
    "entry_window_closed": "Its entry window has closed for this session",
    "already_running": "Already running this session; not a fresh deployment",
}

REASSESS = {
    "external_signal_unverified": "a verified signal source for its runtime keys is registered",
    "no_historical_evidence": "its Tradetron P&L is imported or an approved mapping links it to imported P&L",
    "market_data_missing": "market data for its index is imported",
    "market_data_stale": "the latest completed session's market data is imported",
    "regime_unknown": "enough market history exists to classify the regime",
    "expiry_calendar_unavailable": "the expiry calendar is available",
    "insufficient_history": "more history accumulates",
    "insufficient_regime_evidence": "more history in this regime accumulates",
}


@dataclass
class DecisionInputs:
    target_day: str                       # session the decision is for (YYYY-MM-DD, IST)
    as_of: datetime                       # tz-aware decision time; nothing later may be used
    horizon: str                          # 1d | 1w | 1m
    assessment: str                       # premarket | intraday
    candidates: list[Candidate]
    panel: pd.DataFrame                   # strategy, day, ret, regime
    sessions: list[str]                   # exchange sessions known (sorted)
    market: dict                          # symbol -> {"regime", "direction", "last_session"}
    expected_last_session: str | None     # last completed session before target_day
    expiry: dict = field(default_factory=dict)      # symbol -> expiry facts | None
    signals: SignalRegistry = field(default_factory=SignalRegistry)
    policy: RiskPolicy = field(default_factory=RiskPolicy)
    config: SelectorConfig = field(default_factory=SelectorConfig)
    running: frozenset = frozenset()      # candidate keys already running (intraday)
    time_hhmm: str | None = None          # IST time of an intraday assessment


def _sessions_behind(sessions: list[str], last: str | None, expected: str | None) -> int | None:
    if expected is None:
        return None
    if last is None:
        return None
    if last >= expected:
        return 0
    return sum(1 for s in sessions if last < s <= expected) or 1


def _check(c: Candidate, x: DecisionInputs) -> tuple[list[str], dict]:
    fails: list[str] = []
    ctx: dict = {}
    if c.verification == "blocked":
        fails.append("verification_blocked")
    ok, why = x.signals.status(list(c.runtime_keys))
    if not ok:
        fails.append("external_signal_unverified")
        ctx["signal"] = why
    if not c.evidence_id:
        fails.append("no_historical_evidence")
    regimes = []
    for u in c.underlyings or ():
        m = x.market.get(u)
        if not m or not m.get("last_session"):
            fails.append("market_data_missing")
            continue
        behind = _sessions_behind(x.sessions, m["last_session"], x.expected_last_session)
        limit = x.policy.max_data_age_sessions if x.policy.max_data_age_sessions is not None \
            else x.config.max_data_age_sessions
        if behind is None or behind > limit:
            fails.append("market_data_stale")
        if m.get("regime") in (None, "unknown"):
            fails.append("regime_unknown")
        regimes.append(m.get("regime"))
    if not c.underlyings:
        fails.append("market_data_missing")
    ctx["regime"] = regimes[0] if regimes else None
    if x.horizon == "1d" and c.active_days in ("expiry_day", "expiry_and_day_before"):
        infos = [x.expiry.get(u) for u in c.underlyings]
        if any(i is None for i in infos) or not infos:
            fails.append("expiry_calendar_unavailable")
        elif not any(i["is_expiry_day"] or (c.active_days == "expiry_and_day_before" and i["is_day_before_expiry"])
                     for i in infos):
            fails.append("not_scheduled_today")
    if x.assessment == "intraday":
        if c.key in x.running:
            fails.append("already_running")
        elif c.entry_window is None:
            fails.append("entry_window_unknown")
        elif x.time_hhmm and x.time_hhmm > c.entry_window[1]:
            fails.append("entry_window_closed")
    return list(dict.fromkeys(fails)), ctx


def _policy_fails(ev: dict, p: RiskPolicy) -> list[str]:
    out = []
    risk = ev.get("risk") or {}
    if p.max_cvar_95 is not None and ev.get("cvar_95") is not None and -ev["cvar_95"] > p.max_cvar_95:
        out.append("cvar_exceeds_policy")
    if p.max_drawdown is not None and risk.get("max_drawdown") is not None and -risk["max_drawdown"] > p.max_drawdown:
        out.append("drawdown_exceeds_policy")
    if p.max_daily_loss is not None and risk.get("worst_day") is not None and -risk["worst_day"] > p.max_daily_loss:
        out.append("worst_day_exceeds_policy")
    return out


def _digest(x: DecisionInputs) -> str:
    """Hash of every input the decision may depend on (only rows before the target are included)."""
    p = x.panel[x.panel["day"] < x.target_day][["strategy", "day", "ret", "regime"]].sort_values(["strategy", "day"])
    h = hashlib.sha256()
    h.update(pd.util.hash_pandas_object(p.round(8), index=False).values.tobytes())
    h.update(json.dumps({
        "target": x.target_day, "horizon": x.horizon, "assessment": x.assessment,
        "candidates": [c.as_dict() for c in x.candidates], "sessions": [s for s in x.sessions if s < x.target_day],
        "market": x.market, "expected_last_session": x.expected_last_session, "expiry": x.expiry,
        "policy": x.policy.as_dict(), "config": x.config.as_dict(), "running": sorted(x.running),
        "time": x.time_hhmm,
    }, sort_keys=True, default=str).encode())
    return h.hexdigest()


def decide(x: DecisionInputs) -> dict:
    cfg, pol = x.config, x.policy
    window = cfg.window_sessions[x.horizon]
    min_hist = (pol.min_history or cfg.min_history)[x.horizon]
    min_reg = (pol.min_regime_observations or cfg.min_regime_observations)[x.horizon]
    panel = x.panel[x.panel["day"] < x.target_day]          # look-ahead guard
    ranked, excluded = [], []
    for c in sorted(x.candidates, key=lambda c: c.key):
        fails, ctx = _check(c, x)
        ev = None
        if c.evidence_id and not (panel["strategy"] == c.evidence_id).any():
            fails.append("no_historical_evidence")      # reported whatever else fails; never scored as zero
        if c.evidence_id and "regime_unknown" not in fails and ctx.get("regime"):
            hist = panel[panel["strategy"] == c.evidence_id]
            ev = evidence(outcomes(hist, x.sessions, x.target_day, window), ctx["regime"], cfg, x.horizon, c.key)
            if ev["observations"] == 0:
                fails.append("no_historical_evidence" if window == 1 else "insufficient_history")
            else:
                if ev["observations"] < min_hist:
                    fails.append("insufficient_history")
                if ev["regime_observations"] < min_reg:
                    fails.append("insufficient_regime_evidence")
                fails += _policy_fails(ev, pol)
        row = {"key": c.key, "name": c.name, "source": c.source, "underlyings": list(c.underlyings),
               "regime": ctx.get("regime"), "verification": c.verification, "evidence": ev}
        if fails or ev is None or ev.get("score") is None:
            excluded.append({**row, "reasons": list(dict.fromkeys(fails)) or ["no_historical_evidence"],
                             **({"signal": ctx["signal"]} if "signal" in ctx else {})})
        else:
            ranked.append(row)
    ranked.sort(key=lambda r: (-r["evidence"]["score"], r["key"]))
    for i, r in enumerate(ranked, 1):
        r["rank"] = i
    top = ranked[0] if ranked else None
    no_trade = []
    if not ranked:
        no_trade.append("no_eligible_strategy")
    elif top["evidence"]["score"] <= cfg.min_score:
        no_trade.append("no_positive_risk_adjusted_edge")
    selected = None if no_trade else top["key"]

    gates = []
    if not pol.approved:
        gates.append("risk_policy_not_approved" + (f": missing {', '.join(pol.missing())}" if pol.missing() else ""))
    gates.append("compliance_review_not_recorded (OQ-12)")
    if x.horizon in ("1w", "1m"):
        gates.append("horizon_definition_not_approved (OQ-7)")
    if x.assessment == "intraday":
        gates.append("intraday_operation_not_approved (OQ-8)")
    if selected and top["verification"] != "verified":
        gates.append(f"selected_strategy_{top['verification']}")

    reassess = sorted({REASSESS[r] for e in excluded for r in e["reasons"] if r in REASSESS})
    out = {
        "engine_version": ENGINE_VERSION,
        "target_day": x.target_day, "as_of": x.as_of.isoformat(), "horizon": x.horizon,
        "assessment": x.assessment, "window_sessions": window,
        "decision": "PICK" if selected else "NO_TRADE", "selected": selected,
        "no_trade_reasons": no_trade, "ranked": ranked, "excluded": excluded,
        "evaluated": len(x.candidates), "publication_gates": gates, "publishable": False,
        "reassess_when": reassess, "policy_version": pol.version, "policy_status": pol.status,
        "config": cfg.as_dict(), "config_note": "technical defaults; risk limits not owner-approved"
        if not pol.approved else "approved policy in force",
        "input_digest": _digest(x),
    }
    out["publishable"] = not gates
    out["decision_hash"] = hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()
    return out
