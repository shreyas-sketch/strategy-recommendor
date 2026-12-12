"""End-to-end regime workflow through the real app services and HTTP routes. SYNTHETIC data."""
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from app.expiries import ExpiryCalendar
from app.regime import TRENDING
from app.regime.service import RegimeService
from app.regime.sessions import session_table
from app.research.service import ResearchService
from tests.test_expiries import FakeGroww
from tests.test_regime_engine import make_market

IST = ZoneInfo("Asia/Kolkata")


def _setup(env, root, n=420, **kw):
    research = ResearchService(env.settings, root=env.settings.data_dir / root)
    df, kinds, cal = make_market(n, start="2025-01-01", **kw)
    csv = df.rename_axis("time").reset_index().to_csv(index=False).encode()
    research.import_file(csv, "nifty_daily.csv", "market", "NIFTY50", "t")
    tab = session_table(df)
    rng = np.random.default_rng(4)
    rows = []
    for d, c in tab["classification"].items():
        rows.append(f"{d},{(1800 if c == TRENDING else -700) + rng.normal(0, 300):.2f}")
    research.import_file(("Date,P&L\n" + "\n".join(rows) + "\n").encode(), "adx.csv", "strategy_pnl",
                         "nifty_st_adx_i", "t")
    return research, df, cal


def _clock_before_open(cal, last_day):
    nxt = cal.next(last_day)
    y, m, d = map(int, nxt.split("-"))
    return nxt, (lambda: datetime(y, m, d, 5, 35, tzinfo=IST))


def test_today_full_workflow(env):
    research, df, cal = _setup(env, "r1", after_cc=0.85, after_tt=0.1)
    target, clock = _clock_before_open(cal, df.index[-1])
    svc = RegimeService(env.settings, research, calendar=None, clock=clock)
    out = svc.today("NIFTY50")
    assert out["target_day"] == target
    ma = out["market_analysis"]
    assert ma["previous_session"]["date"] == df.index[-1] and ma["day_before_previous"]["date"] == df.index[-2]
    assert ma["two_day_pattern"] != "INSUFFICIENT_DATA"
    mp = out["market_prediction"]
    assert mp["trending_probability"] + mp["consolidating_probability"] == pytest.approx(100, abs=0.2)
    assert mp["reason"] and mp["factors"]
    assert out["market_factors"]["expiry_day"] is None            # no calendar -> unknown, not False
    assert out["market_factors"]["news_impact"] == "UNKNOWN"
    sr = out["strategy_recommendations"]
    if mp["expected_regime"] == TRENDING:
        assert [s["key"] for s in sr["strategies"]] == ["research:nifty_st_adx_i"]
    else:
        assert sr["strategies"] == []
    assert all(s["key"] != "research:nifty_st_adx_i" or s["suitable_regime"] == TRENDING
               for s in out["other_strategies"])
    assert any(r["key"].startswith("engine_a:") for r in out["not_evaluated"])
    assert out["validation"]["validated"] is False
    bt = svc.backtest("NIFTY50")
    assert bt["walk_forward"]["status"] == "ok" and bt["in_sample"]["by_pattern"]
    v = svc.today("NIFTY50")["validation"]
    assert v["validated"] and v["config_current"]
    env.settings.update_admin({"regime_config": {"body_ratio_trend": 0.55}})
    assert svc.today("NIFTY50")["validation"]["config_current"] is False


def test_incomplete_current_session_and_events_and_expiry(env):
    research, df, cal = _setup(env, "r2", after_cc=0.85, after_tt=0.1)
    # Mid-session on the day after the data ends: that session is not complete, so no prediction
    nxt = cal.next(df.index[-1])
    y, m, d = map(int, nxt.split("-"))
    svc = RegimeService(env.settings, research, clock=lambda: datetime(y, m, d, 11, 0, tzinfo=IST))
    out = svc.today()
    assert out["market_prediction"]["expected_regime"] == "INSUFFICIENT_DATA"
    assert "missing" in out["market_prediction"]["reason"] and out["strategy_recommendations"]["strategies"] == []
    # Before the open, with a high-impact event entered by an admin
    target, clock = _clock_before_open(cal, df.index[-1])
    env.settings.update_admin({"market_events": [{"date": target, "name": "RBI policy", "impact": "high",
                                                  "source": "RBI MPC calendar"}],
                               "market_events_since": df.index[0]})
    svc = RegimeService(env.settings, research, clock=clock)
    out = svc.today()
    assert out["market_factors"]["news_impact"] == "HIGH" and out["market_factors"]["events"][0]["name"] == "RBI policy"
    # no past high-impact events -> effect cannot be quantified -> confidence capped
    assert out["market_prediction"]["confidence"] == "LOW"
    assert out["market_prediction"]["expected_regime"] in ("INSUFFICIENT_CONFIDENCE", "INSUFFICIENT_DATA")


def test_expiry_from_calendar(env):
    research, df, cal = _setup(env, "r3", n=300)
    target, clock = _clock_before_open(cal, df.index[-1])
    from tests import test_expiries
    test_expiries.CALENDAR["NIFTY"] = [target]
    try:
        ec = ExpiryCalendar(env.settings, groww=FakeGroww(), clock=clock)
        svc = RegimeService(env.settings, research, calendar=ec, clock=clock)
        f = svc.today()["market_factors"]
        assert f["expiry_day"] is True and f["expiry_source"] == "Groww expiry calendar"
    finally:
        test_expiries.CALENDAR["NIFTY"] = ["2026-10-06", "2026-10-13", "2026-10-20", "2026-10-27", "2026-11-03",
                                           "2026-11-24"]


def test_routes(web, env):
    admin = web.admin()
    r = admin.get("/api/admin/regime/today")
    assert r.status_code == 200 and r.json()["market_prediction"]["expected_regime"] == "INSUFFICIENT_DATA"
    assert admin.get("/api/admin/regime/today?symbol=XYZ").status_code == 422
    assert admin.post("/api/admin/regime/backtest", json={"symbol": "NIFTY50"}).json()["walk_forward"]["status"] \
        == "insufficient_data"
    user = web.participant()
    assert user.get("/api/regime/today").status_code == 404                 # off by default
    assert admin.put("/api/admin/settings", json={"regime_panel_for_participants": True}).status_code == 200
    j = user.get("/api/regime/today").json()
    assert "config" not in j and "market_prediction" in j
    assert web.client().get("/api/regime/today").status_code == 401
    bad = admin.put("/api/admin/settings", json={"regime_config": {"body_ratio_trend": 2}})
    assert bad.status_code == 422
