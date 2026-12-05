"""Selector core tests. All P&L here is SYNTHETIC test data, not strategy performance."""
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from app.selector.core import DecisionInputs, decide
from app.selector.evidence import outcomes
from app.selector.explain import deterministic, explain, validate
from app.selector.policy import RiskPolicy
from app.selector.registry import Candidate, build
from app.selector.risk import drawdown_stats, metrics
from app.selector.signals import SignalReading, SignalRegistry, runtime_keys

IST = ZoneInfo("Asia/Kolkata")
SESSIONS = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2025-01-01", "2025-12-31")]
TARGET = "2025-12-01"


def synthetic_panel(seed=1, skip=()):
    rng = np.random.default_rng(seed)
    rows = []
    for i, d in enumerate(s for s in SESSIONS if s < "2025-12-31"):
        reg = "trend" if (i // 20) % 2 == 0 else "range"
        if d not in skip:
            rows.append(("good", d, (6.0 if reg == "trend" else 1.0) + rng.normal(0, 3), reg))
        rows.append(("bad", d, -2.0 + rng.normal(0, 3), reg))
    return pd.DataFrame(rows, columns=["strategy", "day", "ret", "regime"])


def cands():
    return [Candidate("research:good", "research", "good", "Good", ("NIFTY50",), evidence_id="good"),
            Candidate("research:bad", "research", "bad", "Bad", ("NIFTY50",), evidence_id="bad"),
            Candidate("engine_a:kc", "engine_a", "kc", "KC", ("NIFTY50",), runtime_keys=("NIFTY_key1",)),
            Candidate("engine_a:atm", "engine_a", "atm", "ATM", ("NIFTY50",), active_days="expiry_and_day_before")]


def inputs(**kw):
    base = dict(target_day=TARGET, as_of=datetime(2025, 12, 1, 5, 35, tzinfo=IST), horizon="1d",
                assessment="premarket", candidates=cands(), panel=synthetic_panel(), sessions=SESSIONS,
                market={"NIFTY50": {"regime": "trend", "last_session": "2025-11-28"}},
                expected_last_session="2025-11-28", expiry={"NIFTY50": None})
    base.update(kw)
    return DecisionInputs(**base)


def test_every_candidate_once_and_reason_coded():
    d = decide(inputs())
    keys = [r["key"] for r in d["ranked"]] + [r["key"] for r in d["excluded"]]
    assert sorted(keys) == sorted(c.key for c in cands())
    ex = {r["key"]: r["reasons"] for r in d["excluded"]}
    assert "external_signal_unverified" in ex["engine_a:kc"]
    assert "expiry_calendar_unavailable" in ex["engine_a:atm"]          # fail closed, no invented schedule
    assert "no_historical_evidence" in ex["engine_a:atm"]
    assert d["selected"] == "research:good" and d["decision"] == "PICK"
    assert not d["publishable"] and any("risk_policy_not_approved" in g for g in d["publication_gates"])


def test_deterministic_hash_and_no_lookahead():
    a, b = decide(inputs()), decide(inputs())
    assert a["decision_hash"] == b["decision_hash"]
    p = synthetic_panel()
    p.loc[p["day"] >= TARGET, "ret"] = -1e6                              # mutate the future
    c = decide(inputs(panel=p))
    assert c["decision_hash"] == a["decision_hash"]


def test_no_trade_when_no_positive_edge_and_when_data_stale():
    p = synthetic_panel()
    p.loc[p["strategy"] == "good", "ret"] -= 50
    d = decide(inputs(panel=p))
    assert d["decision"] == "NO_TRADE" and d["no_trade_reasons"] == ["no_positive_risk_adjusted_edge"]
    s = decide(inputs(market={"NIFTY50": {"regime": "trend", "last_session": "2025-11-20"}}))
    assert s["decision"] == "NO_TRADE" and s["no_trade_reasons"] == ["no_eligible_strategy"]
    assert all("market_data_stale" in e["reasons"] for e in s["excluded"] if e["source"] == "research")
    u = decide(inputs(market={"NIFTY50": {"regime": "unknown", "last_session": "2025-11-28"}}))
    assert u["decision"] == "NO_TRADE"
    assert "NO_TRADE" in deterministic(u)


def test_weekly_and_monthly_windows_do_not_overlap_and_skip_missing():
    p = synthetic_panel(skip={"2025-06-04"})
    o = outcomes(p[p["strategy"] == "good"], SESSIONS, TARGET, 5)
    assert o.incomplete_windows == 1 and len(o.starts) == len(set(o.starts))
    starts = [SESSIONS.index(s) for s in o.starts]
    assert all(b - a >= 5 for a, b in zip(starts, starts[1:]))
    last_window_end = SESSIONS[SESSIONS.index(o.starts[-1]) + 4]
    assert last_window_end < TARGET
    for h in ("1w", "1m"):
        d = decide(inputs(horizon=h))
        assert any("OQ-7" in g for g in d["publication_gates"])


def test_policy_limits_exclude_and_approved_policy_is_complete():
    pol = RiskPolicy(max_cvar_95=0.5, status="approved", version=1)
    d = decide(inputs(policy=pol))
    assert all("cvar_exceeds_policy" in e["reasons"] for e in d["excluded"] if e["source"] == "research")
    assert not pol.approved and "capital_per_participant" in pol.missing()


def test_intraday_requires_known_entry_window():
    d = decide(inputs(assessment="intraday", time_hhmm="11:00", running=frozenset({"research:bad"})))
    ex = {r["key"]: r["reasons"] for r in d["excluded"]}
    assert "already_running" in ex["research:bad"] and "entry_window_unknown" in ex["research:good"]
    assert d["decision"] == "NO_TRADE"


def test_signal_registry_needs_verified_confirmed_source():
    class Src:
        name, verified = "kc", False
        def keys(self): return {"NIFTY_key1"}
        def reading(self, key, as_of):
            return SignalReading(key, 1, as_of, confirmed=False, source="kc")
    reg = SignalRegistry([Src()])
    assert reg.status(["NIFTY_key1"])[0] is False
    Src.verified = True
    assert reg.status(["NIFTY_key1"])[0] is True
    assert reg.reading("NIFTY_key1", datetime(2025, 1, 1, tzinfo=IST)) is None   # unconfirmed value ignored


def test_runtime_keys_and_registry_build(env):
    import yaml
    from pathlib import Path
    from app.config import Strategy
    root = Path(__file__).parent.parent / "config" / "strategies"
    kc = Strategy(**yaml.safe_load((root / "kc_trend_ride_nifty_50_option_buying.yaml").read_text()))
    assert runtime_keys(kc.logic) == ["NIFTY_key1", "NIFTY_key2"]
    research = [{"id": "atm_roll_aggressive_diversified", "name": "ATM Roll", "underlying": "NIFTY50",
                 "tradetron_id": "8147425", "config_strategy_id": "atm_roll_aggressive_diversified_kapoor"}]
    cs = build({kc.id: kc}, research)
    assert {c.key for c in cs} == {"engine_a:" + kc.id, "research:atm_roll_aggressive_diversified"}
    # an APPROVED mapping moves the evidence onto the Engine A candidate and drops the duplicate
    cs2 = build({kc.id: kc}, research, approved_mappings={kc.id: "atm_roll_aggressive_diversified"})
    assert len(cs2) == 1 and cs2[0].evidence_id == "atm_roll_aggressive_diversified"


def test_risk_metrics_unknown_is_not_zero():
    m = metrics([])
    assert m["max_drawdown"] is None and m["sharpe"] is None and m["cvar_95"] is None
    dd = drawdown_stats(np.array([1.0, -3.0, 1.0, 2.0, 1.0]))
    assert dd["max_drawdown"] == -3.0 and dd["recovered"] and dd["max_dd_duration"] == 2
    m = metrics(np.r_[np.ones(30), -np.ones(10)], SESSIONS[:40])
    assert m["win_rate"] == pytest.approx(0.75) and m["max_consecutive_losses"] == 10
    assert m["worst_week"] is not None and m["profit_factor"] == pytest.approx(3.0)


def test_llm_explanation_validation():
    d = decide(inputs())
    assert explain(d)["source"] == "deterministic"
    bad = "Good is guaranteed to make 999 tomorrow."
    r = explain(d, bad)
    assert r["source"] == "deterministic_fallback" and r["problems"]
    assert any("unknown strategy id" in p for p in validate("Run made_up_strategy today. Good.", d))
    ok = "Good is ranked first because its history in the trend regime is stronger than Bad."
    assert validate(ok, d) == []
    nt = decide(inputs(market={"NIFTY50": {"regime": "unknown", "last_session": "2025-11-28"}}))
    assert validate("We recommend deploying Good today.", nt)
