"""Suitability scores: several recommendations per session, 60/70/80 % display, the 50 % floor and real P&L."""

from datetime import date, timedelta

import pytest

from app import suitability as su
from app.config import Strategy


@pytest.mark.parametrize("actual,shown", [(100, 80), (99, 70), (95, 70), (90, 70), (89, 60), (80, 60),
                                          (70, 60), (50, 60), (49, None), (0, None), (None, None)])
def test_display_mapping_is_fixed_and_never_above_80(actual, shown):
    assert su.display_pct(actual) == shown


def test_display_is_monotonic():
    shown = [su.display_pct(a) for a in range(50, 101)]
    assert shown == sorted(shown) and set(shown) == {60, 70, 80}


def stats(**kw):
    base = {"active_days": 30, "win_days": 18, "loss_days": 12, "win_rate": 0.6, "profit_factor": 1.8,
            "max_drawdown": -5000, "max_drawdown_pct_margin": -5.0}
    return {**base, **kw}


def test_performance_score_needs_a_real_record():
    assert su.performance_score(None) is None
    assert su.performance_score(stats(active_days=su.MIN_ACTIVE_DAYS - 1)) is None
    best = su.performance_score(stats(win_rate=0.7, profit_factor=2.5, max_drawdown_pct_margin=0))
    worst = su.performance_score(stats(win_rate=0.3, profit_factor=0.6, max_drawdown_pct_margin=-40))
    assert best == 100 and worst == 0
    # no losing days: PF is undefined in perf_stats; with winning days that is the best case, not missing data
    assert su.performance_score(stats(profit_factor=None, loss_days=0, win_rate=1.0, max_drawdown_pct_margin=0)) == 100
    assert su.performance_score(stats(profit_factor=None, win_days=0, loss_days=0)) is None


def test_actual_score_blends_only_with_a_record():
    assert su.actual_score(90, None) == round(0.6 * 90 + 0.4 * su.NEUTRAL_PERFORMANCE)   # unknown record = neutral
    assert su.actual_score(90, 100) == 94 and su.actual_score(90, 0) == 54
    assert su.actual_score(100, 100) == 100 and su.display_pct(su.actual_score(100, None)) == 60


def strat(sid, trend, underlyings=("NIFTY50",)):
    return Strategy(id=sid, name=sid.replace("_", " ").title(), category="trend", underlyings=list(underlyings),
                    ideal_conditions={"trend": trend, "trend_strength": ["moderate", "strong"], "volatility": []})


TRENDING = {"trend": "up", "trend_strength": "strong", "volatility": "normal", "squeeze": False, "label": "strong up"}


def test_build_recommends_several_and_separates_unsuitable_and_unscheduled():
    ss = [strat("trend_a", ["up", "down"]), strat("trend_b", ["up", "down"]), strat("range_c", ["sideways"]),
          strat("expiry_d", ["sideways"])]
    rec = {"top_strategy_id": "trend_a", "excluded": [{"strategy_id": "expiry_d", "kind": "schedule",
                                                       "reasons": ["Trades only on expiry day"]}],
           "rankings": [{"strategy_id": "trend_a", "fit_score": 100, "why": "", "watch_out": "w"},
                        {"strategy_id": "trend_b", "fit_score": 100, "why": "", "watch_out": "w"},
                        {"strategy_id": "range_c", "fit_score": 33, "why": "", "watch_out": "w"}]}
    scores = [{"strategy_id": "trend_a", "rule_score": 100, "breakdown": {"trend": 1, "trend_strength": 1, "volatility": 1},
               "on": "NIFTY 50", "regime": TRENDING},
              {"strategy_id": "trend_b", "rule_score": 100, "breakdown": {"trend": 1, "trend_strength": 1, "volatility": 1},
               "on": "NIFTY 50", "regime": TRENDING},
              {"strategy_id": "range_c", "rule_score": 33, "breakdown": {"trend": 0, "trend_strength": 0, "volatility": 1},
               "on": "NIFTY 50", "regime": TRENDING}]
    perf = {"trend_b": {"research_id": "r", "stats": stats(win_rate=0.7, profit_factor=2.5, max_drawdown_pct_margin=0)}}
    out = su.build(rec, scores, ss, {"NIFTY50": TRENDING}, perf, engine="rules", labels={"NIFTY50": "NIFTY 50"})
    good = out["recommended"]
    assert [g["strategy_id"] for g in good] == ["trend_b", "trend_a"]          # same market fit: proven record first
    assert [g["display_pct"] for g in good] == [80, 60] and [g["actual_score"] for g in good] == [100, 80]
    assert good[0]["stats"]["profit_factor"] == 2.5 and good[1]["stats"] is None and good[1]["evidence"] == "none"
    assert good[0]["market_condition"]["label"] == "Trending"
    bad = {b["strategy_id"]: b for b in out["not_recommended"]}
    assert set(bad) == {"range_c", "expiry_d"}
    assert "below the 50% minimum" in bad["range_c"]["reasons"][0]
    assert any("sideways" in r for r in bad["range_c"]["reasons"])
    assert bad["expiry_d"]["kind"] == "schedule" and bad["expiry_d"]["reasons"] == ["Trades only on expiry day"]

    su.apply(rec, out)
    assert rec["top_strategy_id"] == "trend_b" and rec["suitability"] is out


def test_nothing_at_or_above_50_means_no_trade():
    ss = [strat("range_c", ["sideways"])]
    rec = {"top_strategy_id": "range_c", "rankings": [{"strategy_id": "range_c", "fit_score": 40, "why": "", "watch_out": ""}],
           "why_top_over_others": "x", "whatsapp_line": "x"}
    out = su.build(rec, [], ss, {"NIFTY50": TRENDING}, {}, engine="claude")
    su.apply(rec, out)
    assert out["recommended"] == [] and rec["top_strategy_id"] == "NO_TRADE"
    assert "50%" in rec["why_top_over_others"]


# ---- end to end: daily pick, real imported P&L, member redaction --------------------------------------
def pnl_csv(days: int, win: float, loss: float, every: int = 3) -> bytes:
    rows, d = ["Date,P&L"], date(2026, 1, 5)
    while len(rows) <= days:
        if d.weekday() < 5:
            rows.append(f"{d.isoformat()},{loss if len(rows) % every == 0 else win}")
        d += timedelta(days=1)
    return ("\n".join(rows) + "\n").encode()


def link(admin, research_id, config_id):
    s = next(x for x in admin.get("/api/admin/research/strategies").json()["strategies"] if x["id"] == research_id)
    r = admin.put(f"/api/admin/research/strategies/{research_id}", json={**s, "config_strategy_id": config_id})
    assert r.status_code == 200, r.text


def test_daily_pick_recommends_several_strategies_with_tiered_percentages(web):
    a = web.admin()
    suit = a.get("/api/app/today").json()["recommendation"]["suitability"]
    shown = [r["display_pct"] for r in suit["recommended"]]
    assert len(shown) >= 2 and shown == sorted(shown, reverse=True) and set(shown) <= {60, 70, 80}
    assert all(r["actual_score"] >= 50 for r in suit["recommended"])
    assert all(r["actual_score"] < 50 or r["kind"] == "schedule" for r in suit["not_recommended"])
    assert all(r["stats"] is None and r["evidence"] == "none" for r in suit["recommended"])   # nothing invented


def test_real_pnl_record_changes_the_score_and_is_hidden_from_members(env, web):
    a = web.admin()
    before = {r["strategy_id"]: r for r in a.get("/api/app/today").json()["recommendation"]["suitability"]["recommended"]}
    assert "orb_breakout" in before
    # a losing record (PF well below 1, deep drawdown) pulls a borderline strategy under the 50% floor
    r = a.post("/api/admin/research/import", files={"file": ("p.csv", pnl_csv(30, 500, -4000, every=2), "text/csv")},
               data={"kind": "strategy_pnl", "target": "nifty_st_adx_i"})
    assert r.status_code == 200, r.text
    link(a, "nifty_st_adx_i", "orb_breakout")
    today = a.get("/api/app/today").json()
    suit = today["recommendation"]["suitability"]
    bad = {x["strategy_id"]: x for x in suit["not_recommended"]}
    assert "orb_breakout" in bad and "orb_breakout" not in {x["strategy_id"] for x in suit["recommended"]}
    assert bad["orb_breakout"]["evidence"] == "historical" and bad["orb_breakout"]["stats"]["profit_factor"] < 1
    assert bad["orb_breakout"]["record_note"].startswith("Weak historical record.")

    p = web.participant()
    member = p.get("/api/app/today").json()["recommendation"]["suitability"]
    assert member["stats_hidden"] is True
    m = next(x for x in member["not_recommended"] if x["strategy_id"] == "orb_breakout")
    assert m["stats"] is None and "win rate" not in m["record_note"]
    assert p.get("/api/me/today").json()["recommendation"]["suitability"]["stats_hidden"] is True
    env.settings.update_admin({"performance_for_participants": True})
    shared = p.get("/api/app/today").json()["recommendation"]["suitability"]
    assert next(x for x in shared["not_recommended"] if x["strategy_id"] == "orb_breakout")["stats"] is not None


def test_losing_record_and_wrong_market_are_never_recommended():
    ss = [strat("trend_a", ["up", "down"]), strat("range_c", ["sideways"])]
    rec = {"top_strategy_id": "trend_a", "rankings": [{"strategy_id": "trend_a", "fit_score": 100, "why": "", "watch_out": ""},
                                                      {"strategy_id": "range_c", "fit_score": 100, "why": "", "watch_out": ""}]}
    scores = [{"strategy_id": "trend_a", "rule_score": 100, "breakdown": {"trend": 1, "trend_strength": 1, "volatility": 1},
               "on": "NIFTY 50", "regime": TRENDING},
              {"strategy_id": "range_c", "rule_score": 67, "breakdown": {"trend": 0, "trend_strength": 1, "volatility": 1},
               "on": "NIFTY 50", "regime": TRENDING}]
    perf = {"trend_a": {"research_id": "r", "stats": stats(profit_factor=0.8, win_rate=0.45)}}
    out = su.build(rec, scores, ss, {"NIFTY50": TRENDING}, perf, engine="rules", labels={"NIFTY50": "NIFTY 50"})
    assert out["recommended"] == []
    bad = {b["strategy_id"]: b for b in out["not_recommended"]}
    assert bad["trend_a"]["kind"] == "losing_record" and "profit factor 0.80" in bad["trend_a"]["reasons"][0]
    assert bad["range_c"]["kind"] == "wrong_market" and "consolidating" in bad["range_c"]["reasons"][0]
    # Claude reads the full logic: the direction gate is a rule-engine safeguard only
    out = su.build(rec, scores, ss, {"NIFTY50": TRENDING}, {}, engine="claude")
    assert {r["strategy_id"] for r in out["recommended"]} == {"range_c", "trend_a"}
