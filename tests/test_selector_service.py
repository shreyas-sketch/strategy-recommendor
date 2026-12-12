"""Selector service + routes. P&L used here is SYNTHETIC test data."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from app.research.service import ResearchService
from app.selector.service import SelectorService
from tests.test_research import daily_csv, trading_days

IST = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def selector(env):
    research = ResearchService(env.settings)
    days = trading_days("2025-01-01", 260)
    research.import_file(daily_csv(days), "daily.csv", "market", "NIFTY50", "t")
    rng = np.random.default_rng(3)
    rows = "\n".join(f"{d.isoformat()},{rng.normal(300, 900):.2f}" for d in days)
    research.import_file(f"Date,P&L\n{rows}\n".encode(), "pnl.csv", "strategy_pnl", "nifty_st_adx_i", "t")
    last = days[-1]
    nxt = last + timedelta(days=3 if last.weekday() == 4 else 1)
    clock = lambda: datetime(nxt.year, nxt.month, nxt.day, 5, 35, tzinfo=IST)   # noqa: E731
    return SelectorService(env.settings, research, clock=clock), nxt.isoformat()


def test_shadow_run_persists_three_horizons_and_publishes_nothing(selector, monkeypatch):
    svc, target = selector
    monkeypatch.setenv("SELECTOR_MODE", "live")
    out = svc.run()
    assert out["effective_mode"] == "shadow" and "not authorised" in out["note"]
    assert set(out["decisions"]) == {"1d", "1w", "1m"}
    for h, d in out["decisions"].items():
        assert d["target_day"] == target and not d["publishable"]
        assert d["explanation"]["source"] == "deterministic"
        keys = {r["key"] for r in d["ranked"] + d["excluded"]}
        assert "research:atm_roll_aggressive_diversified" in keys
        assert any(k.startswith("engine_a:") for k in keys)
    ex = {r["key"]: r["reasons"] for r in out["decisions"]["1d"]["excluded"]}
    # Strategies without imported P&L are excluded, not scored as zero
    assert "no_historical_evidence" in ex["research:index_intraday_basket"]
    hist = svc.history()
    assert len(hist) == 3 and {r["mode"] for r in hist} == {"shadow"}
    svc.run()                                          # same inputs -> same hashes -> no duplicates
    assert len(svc.history()) == 3


def test_run_if_enabled_respects_mode(selector, monkeypatch):
    svc, _ = selector
    monkeypatch.delenv("SELECTOR_MODE", raising=False)
    assert svc.mode == "off" and svc.run_if_enabled() is None and svc.history() == []
    monkeypatch.setenv("SELECTOR_MODE", "shadow")
    assert svc.run_if_enabled() is not None


def test_calibration_proposes_and_policy_approval_requires_all_limits(selector):
    svc, _ = selector
    rep = svc.calibrate(by="tester")
    assert rep["status"] == "proposed" and "capital_per_participant" in rep["requires_owner_input"]
    assert svc.policy().status == "unset"                       # proposals never activate a policy
    with pytest.raises(ValueError, match="Missing required"):
        svc.approve_policy({"max_cvar_95": 500}, by="tester")
    full = {"capital_per_participant": 500000, "max_margin_utilisation": 0.5, "max_daily_loss": 3000,
            "max_drawdown": 10000, "max_cvar_95": 2500, "min_history": {"1d": 40, "1w": 12, "1m": 6},
            "min_regime_observations": {"1d": 15, "1w": 6, "1m": 3}, "max_data_age_sessions": 0}
    v = svc.approve_policy(full, by="tester")
    pol = svc.policy()
    assert pol.approved and pol.version == v["version"]
    assert svc.db.one("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'approve_risk_policy'")["n"] == 1
    d = svc.run(save=False)["decisions"]["1d"]
    assert not any("risk_policy" in g for g in d["publication_gates"])
    assert any("OQ-12" in g for g in d["publication_gates"]) and not d["publishable"]


def test_selector_routes_auth(web):
    admin = web.admin()
    assert admin.get("/api/admin/selector/status").status_code == 200
    assert web.client().get("/api/admin/selector/status").status_code == 401
    r = admin.post("/api/admin/selector/run", json={"save": False})
    assert r.status_code == 200 and set(r.json()["decisions"]) == {"1d", "1w", "1m"}
    assert admin.post("/api/admin/selector/run", json={"assessment": "x"}).status_code == 400
    assert admin.post("/api/admin/selector/policy", json={}).status_code == 400
    assert web.client().post("/api/admin/selector/calibrate").status_code == 401
