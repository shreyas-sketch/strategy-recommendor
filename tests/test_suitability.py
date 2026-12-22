"""Suitability: an individual graded score per strategy, the 50 % floor, and no P&L on recommendations."""

import pytest

from app import suitability as su
from app.config import Strategy


@pytest.mark.parametrize("score,shown", [(100, 80), (95, 77), (90, 74), (80, 68), (75, 65), (60, 56), (50, 50),
                                         (49.4, 49), (40, 40), (0, 0), (None, None)])
def test_display_mapping(score, shown):
    assert su.display_pct(score) == shown


def test_display_is_monotonic_and_capped_at_80():
    shown = [su.display_pct(x / 2) for x in range(0, 201)]
    assert shown == sorted(shown) and max(shown) == 80


def strat(sid, trend, vol=(), underlyings=("NIFTY50",)):
    return Strategy(id=sid, name=sid.replace("_", " ").title(), category="trend", underlyings=list(underlyings),
                    ideal_conditions={"trend": trend, "trend_strength": [], "volatility": list(vol)})


def market(trend="up", strength="strong", vol=50, adx=30, er=0.4, chop=40):
    return {"regime": {"trend": trend, "trend_strength": strength, "volatility": "normal", "volatility_score": vol,
                       "squeeze": False, "label": f"{strength} {trend}"},
            "primary": {"adx": adx, "efficiency_ratio": er, "choppiness": chop}}


def test_graded_fit_follows_the_numbers():
    trend = strat("tt", ["up", "down"])
    strong, weak = su.graded_fit(trend, market(adx=35, er=0.5, chop=38.2)), su.graded_fit(trend, market(adx=20, er=0.2, chop=55))
    assert strong["score"] == 100 and 40 < weak["score"] < strong["score"]
    assert su.graded_fit(strat("rr", ["sideways"]), market(adx=35, er=0.5, chop=38.2))["score"] == 0     # range strat, strong trend
    assert su.graded_fit(strat("uu", ["up"]), market(trend="down"))["trend_fit"] == 0                     # wrong direction
    low_vol = strat("lv", ["up", "down"], vol=["low"])
    assert su.graded_fit(low_vol, market(vol=50))["vol_fit"] == 0 and su.graded_fit(low_vol, market(vol=30))["vol_fit"] == pytest.approx(0.56)
    assert su._vol_fit(["normal"], 50) == 1 and su._vol_fit(["normal"], 25) == pytest.approx(0.7)   # middle > edge
    assert su.graded_fit(low_vol, market(vol=50))["score"] < su.graded_fit(low_vol, market(vol=30))["score"]
    assert su.graded_fit(trend, {"regime": market()["regime"], "primary": {}}) is None                   # cannot score


def test_each_strategy_gets_its_own_score_and_below_50_is_not_recommended():
    ss = [strat("trend_any_vol", ["up", "down"]), strat("trend_calm", ["up", "down"], vol=["low"]),
          strat("range_c", ["sideways"]), strat("bank", ["up", "down"], underlyings=("BANKNIFTY",)),
          strat("no_data", ["up", "down"], underlyings=("SENSEX",)), strat("expiry_d", ["sideways"])]
    markets = {"NIFTY50": market(adx=30, er=0.35, chop=45, vol=60), "BANKNIFTY": market(adx=27, er=0.3, chop=48, vol=60),
               "SENSEX": {"regime": market()["regime"], "primary": {}}}
    rec = {"top_strategy_id": "x", "excluded": [{"strategy_id": "expiry_d", "kind": "schedule", "reasons": ["Expiry only"]}]}
    out = su.build(rec, ss, markets, engine="rules", labels={"NIFTY50": "NIFTY 50", "BANKNIFTY": "NIFTY BANK"})
    good = out["recommended"]
    got = {g["strategy_id"]: g for g in good}
    assert good[0]["strategy_id"] == "trend_any_vol" and set(got) == {"trend_any_vol", "trend_calm", "bank"}
    pcts = [g["display_pct"] for g in good]
    assert pcts == sorted(pcts, reverse=True) and len(set(pcts)) == 3 and min(pcts) >= 50   # individual percentages
    assert all(g["score"] >= 50 for g in good) and "is expected to trend up" in good[0]["explanation"]
    assert "volatility" in got["trend_calm"]["explanation"]                 # out-of-range volatility costs points
    bad = {b["strategy_id"]: b for b in out["not_recommended"]}
    assert bad["range_c"]["display_pct"] < 50 and "built for consolidating" in bad["range_c"]["reasons"][0]
    assert bad["no_data"]["kind"] == "unavailable" and bad["no_data"]["display_pct"] is None
    assert bad["expiry_d"]["kind"] == "schedule" and bad["expiry_d"]["reasons"] == ["Expiry only"]
    for item in good + out["not_recommended"]:
        assert not {"stats", "win_rate", "profit_factor", "record_note"} & set(item)

    su.apply(rec, out)
    assert rec["top_strategy_id"] == "trend_any_vol" and rec["suitability"] is out


def test_wrong_market_type_keeps_the_score_below_50():
    # a weak trend still labelled trending: a range strategy's raw trend fit is high, but the market type is wrong
    g = su.graded_fit(strat("range_c", ["sideways"], vol=["normal"]), market(strength="moderate", adx=16, er=0.12, chop=60))
    assert g["mismatch"] and g["score"] < 50
    out = su.build({}, [strat("range_c", ["sideways"], vol=["normal"])],
                   {"NIFTY50": market(strength="moderate", adx=16, er=0.12, chop=60)}, engine="rules")
    bad = out["not_recommended"][0]
    assert out["recommended"] == [] and bad["display_pct"] < 50 and "built for consolidating markets" in bad["reasons"][0]


def test_ai_scores_are_used_individually():
    ss = [strat("aa", ["up", "down"]), strat("bb", ["up", "down"])]
    rec = {"top_strategy_id": "aa", "rankings": [{"strategy_id": "aa", "fit_score": 88, "why": "A fits."},
                                                {"strategy_id": "bb", "fit_score": 42, "why": "B does not."}]}
    out = su.build(rec, ss, {"NIFTY50": market()}, engine="claude")
    assert [r["display_pct"] for r in out["recommended"]] == [su.display_pct(88)]
    assert out["not_recommended"][0]["display_pct"] == 42 and out["not_recommended"][0]["reasons"] == ["B does not."]


def test_nothing_recommended_means_no_trade():
    ss = [strat("range_c", ["sideways"])]
    rec = {"top_strategy_id": "range_c", "why_top_over_others": "x", "whatsapp_line": "x"}
    out = su.build(rec, ss, {"NIFTY50": market()}, engine="rules")
    su.apply(rec, out)
    assert out["recommended"] == [] and rec["top_strategy_id"] == "NO_TRADE" and "50%" in rec["why_top_over_others"]


# ---- end to end -------------------------------------------------------------------------------------
def test_daily_pick_scores_every_strategy_individually(web):
    today = web.admin().get("/api/app/today").json()
    suit = today["recommendation"]["suitability"]
    assert suit["recommended"], suit
    assert all(r["score"] >= 50 and r["display_pct"] >= 50 for r in suit["recommended"])
    assert all(r["display_pct"] is None or r["score"] < 50 for r in suit["not_recommended"])
    shown = [r["display_pct"] for r in suit["recommended"]]
    assert shown == sorted(shown, reverse=True) and max(shown) <= 80
    ids = {r["strategy_id"] for r in suit["recommended"]} | {r["strategy_id"] for r in suit["not_recommended"]}
    assert ids == set(today["strategies"])                                  # every strategy appears once
