"""Regime engine tests. Market bars and P&L here are SYNTHETIC test data."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from app.exchange_calendar import ExchangeSessions
from app.regime import CONSOLIDATING, TRENDING
from app.regime.backtest import in_sample, walk_forward
from app.regime.model import build_rows, direction_bias, pattern, predict
from app.regime.sessions import RegimeConfig, classify, session_table
from app.regime.strategies import analyse, recommend

IST = ZoneInfo("Asia/Kolkata")
CFG = RegimeConfig()


# ---------------------------------------------------------------------------------------------------
# Session classification: the four scenarios from the specification (ATR 200 points)
# ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ohlc,cls,sub", [
    ((24000, 24250, 23980, 24220), TRENDING, "BULLISH"),                 # A strong bullish trend
    ((24000, 24020, 23750, 23780), TRENDING, "BEARISH"),                 # B strong bearish trend
    ((24000, 24250, 23750, 24005), CONSOLIDATING, "VOLATILE_DIRECTIONLESS"),   # C big range, closes at open
    ((24000, 24050, 23970, 24010), CONSOLIDATING, "QUIET_RANGE"),        # D narrow range
])
def test_spec_scenarios(ohlc, cls, sub):
    r = classify(*ohlc, atr_prev=200.0, prev_close=24000.0)
    assert r["classification"] == cls and r["subtype"] == sub, r


def test_wide_range_is_not_trend_without_atr_and_invalid_bars_rejected():
    r = classify(24000, 24250, 23750, 24005)                             # no ATR history yet
    assert r["classification"] == CONSOLIDATING and "ATR unavailable" in r["reason"]
    assert classify(24000, 23900, 23800, 24050)["classification"] == "INVALID"   # high below close
    assert classify(24000, 24100, 0, 24050)["classification"] == "INVALID"


def test_small_body_relative_to_atr_is_not_a_trend():
    # Clean candle shape, but the body is tiny compared with normal daily movement
    r = classify(24000, 24032, 23998, 24030, atr_prev=300.0)
    assert r["classification"] == CONSOLIDATING and "prior ATR" in r["reason"]


# ---------------------------------------------------------------------------------------------------
# Synthetic market with a known regime process
# ---------------------------------------------------------------------------------------------------
def make_market(n=500, seed=1, after_cc=0.75, after_tt=0.2, other=0.45, start="2023-01-02", holidays=()):
    rng = np.random.default_rng(seed)
    cal = ExchangeSessions(holidays)
    days = cal.between(start, "2030-01-01")[:n]
    price, kinds, rows = 20000.0, [], []
    for d in days:
        if len(kinds) >= 2 and kinds[-1] == kinds[-2] == "C":
            pt = after_cc
        elif len(kinds) >= 2 and kinds[-1] == kinds[-2] == "T":
            pt = after_tt
        else:
            pt = other
        k = "T" if rng.random() < pt else "C"
        R = rng.uniform(150, 250)
        o = price
        if k == "T":
            s = 1 if rng.random() < 0.5 else -1
            c = o + s * 0.8 * R
            h, l = max(o, c) + 0.05 * R, min(o, c) - 0.05 * R
        else:
            c = o + rng.uniform(-0.05, 0.05) * R
            h, l = o + R / 2, o - R / 2
        rows.append((d, o, h, l, c))
        kinds.append(k)
        price = c
    df = pd.DataFrame(rows, columns=["day", "open", "high", "low", "close"]).set_index("day")
    return df, kinds, cal


def rows_for(df, cal, expiry=None, events=None, cfg=CFG):
    tab = session_table(df, cfg)
    return tab, build_rows(tab, cal.between(tab.index[0], tab.index[-1]), expiry or {}, events or {}, cfg)


def test_atr_uses_only_prior_sessions():
    df, _, _ = make_market(60)
    t1 = session_table(df)
    df2 = df.copy()
    df2.iloc[-1] = [df2.iloc[-1, 0], df2.iloc[-1, 0] + 5000, df2.iloc[-1, 0] - 5000, df2.iloc[-1, 0]]
    t2 = session_table(df2)
    assert t1["atr_prev"].iloc[-1] == t2["atr_prev"].iloc[-1]
    pd.testing.assert_frame_equal(t1.iloc[:-1][["classification", "atr_prev"]], t2.iloc[:-1][["classification", "atr_prev"]])


def test_synthetic_classes_recovered():
    df, kinds, _ = make_market(300)
    tab = session_table(df)
    got = ["T" if c == TRENDING else "C" for c in tab["classification"]]
    assert np.mean([a == b for a, b in zip(got[20:], kinds[20:])]) > 0.95


# ---------------------------------------------------------------------------------------------------
# Two-day patterns and direction bias
# ---------------------------------------------------------------------------------------------------
def s(cls, d="NEUTRAL", o=100.0, c=100.0, clv=0.5, atr=10.0):
    return {"classification": cls, "direction": d, "open": o, "close": c, "close_location": clv, "atr_prev": atr}


def test_patterns_and_bias():
    bull, bear, cons = s(TRENDING, "BULLISH", 100, 110, 0.9), s(TRENDING, "BEARISH", 110, 100, 0.1), s(CONSOLIDATING)
    assert pattern(cons, cons) == "CONSECUTIVE_CONSOLIDATION"
    assert pattern(bull, bull) == "CONSECUTIVE_TREND"
    assert pattern(bull, bear) == "OPPOSITE_TRENDS"
    assert pattern(bull, cons) == "TREND_THEN_CONSOLIDATION"
    assert pattern(cons, bear) == "CONSOLIDATION_THEN_TREND"
    assert pattern(None, cons) == "INSUFFICIENT_DATA"
    assert direction_bias(bull, bear, "OPPOSITE_TRENDS")[0] == "NEUTRAL"
    assert direction_bias(bull, bull, "CONSECUTIVE_TREND")[0] == "BULLISH"
    held = s(CONSOLIDATING, o=110, c=111, clv=0.7)
    assert direction_bias(bull, held, "TREND_THEN_CONSOLIDATION")[0] == "BULLISH"
    lost = s(CONSOLIDATING, o=110, c=98, clv=0.2)
    assert direction_bias(bull, lost, "TREND_THEN_CONSOLIDATION")[0] == "NEUTRAL"


# ---------------------------------------------------------------------------------------------------
# Probability engine: direction and size come from the data, not from code
# ---------------------------------------------------------------------------------------------------
def test_consecutive_consolidation_raises_trend_probability_when_history_says_so():
    df, _, cal = make_market(600, after_cc=0.8, after_tt=0.15)
    _, rows = rows_for(df, cal)
    p_cc = predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION", "weekday": "WEDNESDAY"}, CFG)
    p_tt = predict(rows, {"pattern": "CONSECUTIVE_TREND", "weekday": "WEDNESDAY"}, CFG)
    assert p_cc["trending_probability"] > p_cc["base_rate"] > p_tt["trending_probability"]
    assert p_cc["expected_regime"] == TRENDING and p_tt["expected_regime"] == CONSOLIDATING
    assert p_cc["confidence"] in ("MEDIUM", "HIGH")


def test_reversed_history_reverses_the_forecast():
    # If the market behaved the other way round, the model must say so (no hard-coded hypothesis)
    df, _, cal = make_market(600, after_cc=0.15, after_tt=0.8)
    _, rows = rows_for(df, cal)
    p_cc = predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION"}, CFG)
    assert p_cc["trending_probability"] < p_cc["base_rate"]


def test_no_pattern_effect_gives_low_confidence():
    df, _, cal = make_market(600, after_cc=0.45, after_tt=0.45, other=0.45)
    _, rows = rows_for(df, cal)
    p = predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION"}, CFG)
    assert p["expected_regime"] == "INSUFFICIENT_CONFIDENCE" and p["confidence"] == "LOW"


def test_insufficient_history():
    df, _, cal = make_market(40)
    _, rows = rows_for(df, cal)
    assert predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION"}, CFG)["status"] == "insufficient_data"


def test_event_blocks_consolidation_tilt_and_caps_confidence_without_event_history():
    df, _, cal = make_market(600, after_cc=0.8, after_tt=0.15)
    _, rows = rows_for(df, cal)
    no_ev = predict(rows, {"pattern": "CONSECUTIVE_TREND"}, CFG)
    ev = predict(rows, {"pattern": "CONSECUTIVE_TREND", "event": True}, CFG)
    pat = ev["factors"][0]
    assert not pat["applied"] and "event overrides" in pat["note"]
    assert ev["trending_probability"] > no_ev["trending_probability"]
    assert ev["confidence"] == "LOW" and ev["confidence_caps"]


def test_friday_effect_estimated_from_history():
    df, _, cal = make_market(700, after_cc=0.5, after_tt=0.5, other=0.5)
    # Make Fridays mostly consolidating in the history
    tab, rows = rows_for(df, cal)
    rows.loc[rows["weekday"] == "FRIDAY", "y"] = 0
    fri = predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION", "weekday": "FRIDAY"}, CFG)
    wed = predict(rows, {"pattern": "CONSECUTIVE_CONSOLIDATION", "weekday": "WEDNESDAY"}, CFG)
    assert fri["trending_probability"] < wed["trending_probability"]
    f = next(x for x in fri["factors"] if x["factor"] == "weekday")
    assert f["applied"] and f["trending_rate"] == 0


def test_rows_skip_missing_sessions_and_unknown_expiry_is_not_false():
    df, _, cal = make_market(80)
    gap = df.drop(df.index[40])
    tab, rows = rows_for(gap, cal, expiry={"dates": {df.index[50]}, "known_from": df.index[45], "known_to": df.index[60]})
    assert df.index[40] not in set(rows["day"]) and df.index[41] not in set(rows["day"])
    assert df.index[42] not in set(rows["day"])                        # its day-before-previous is missing
    by = rows.set_index("day")["expiry"]
    assert by[df.index[50]] is True and by[df.index[46]] is False and by[df.index[30]] is None


def test_previous_session_respects_holidays():
    cal = ExchangeSessions(["2026-10-19"])                              # Monday holiday
    assert cal.previous("2026-10-20") == "2026-10-16"
    assert cal.target(datetime(2026, 10, 19, 5, 30, tzinfo=IST)) == "2026-10-20"
    assert cal.target(datetime(2026, 10, 20, 5, 30, tzinfo=IST)) == "2026-10-20"
    assert cal.target(datetime(2026, 10, 20, 16, 0, tzinfo=IST)) == "2026-10-21"


# ---------------------------------------------------------------------------------------------------
# Backtest: out-of-sample, no look-ahead, separate from in-sample statistics
# ---------------------------------------------------------------------------------------------------
def test_walk_forward_has_skill_on_a_predictable_market_and_no_lookahead():
    df, _, cal = make_market(500, after_cc=0.85, after_tt=0.1)
    _, rows = rows_for(df, cal)
    wf = walk_forward(rows, CFG)
    assert wf["status"] == "ok" and wf["brier_skill"] > 0 and wf["accuracy_acted"] > wf["accuracy_majority_baseline"]
    assert wf["false_breakout"]["forecast_trend_after_two_consolidations"] > 0
    flipped = rows.copy()
    flipped.loc[flipped.index[-50:], "y"] = 1 - flipped.loc[flipped.index[-50:], "y"]
    wf2 = walk_forward(flipped, CFG)
    # forecasts before the changed period cannot change
    assert wf2["predictions"] == wf["predictions"]
    ins = in_sample(rows)
    assert ins["by_pattern"]["CONSECUTIVE_CONSOLIDATION"]["trending_rate"] > ins["all"]["trending_rate"]
    assert "Not an out-of-sample test" in ins["note"] and "Out-of-sample" in wf["note"]


def test_walk_forward_without_structure_has_no_skill():
    df, _, cal = make_market(500, after_cc=0.45, after_tt=0.45, other=0.45, seed=3)
    _, rows = rows_for(df, cal)
    wf = walk_forward(rows, CFG)
    assert wf["coverage"] < 0.15 and wf["brier_skill"] < 0.02   # abstains on a random market, no skill


# ---------------------------------------------------------------------------------------------------
# Strategy selection: own P&L by realised regime; never mixed
# ---------------------------------------------------------------------------------------------------
def strategy_panel(tab, seed=2):
    rng = np.random.default_rng(seed)
    rows = []
    for d, c in tab["classification"].items():
        t = c == TRENDING
        rows.append(("trendy", d, (900 if t else -300) + rng.normal(0, 200), True, 2))
        rows.append(("rangy", d, (-400 if t else 600) + rng.normal(0, 200), True, 2))
        if rng.random() < 0.03:
            rows.append(("thin", d, 500.0, True, 1))
    return pd.DataFrame(rows, columns=["strategy", "day", "ret", "active", "trades"])


def _research():
    return [{"id": x, "name": x.title(), "underlying": "NIFTY50"} for x in ("trendy", "rangy", "thin", "nodata")]


def test_strategies_filtered_by_regime_without_mixing():
    df, _, cal = make_market(400)
    tab = session_table(df)
    target = cal.next(tab.index[-1])
    perf = analyse(strategy_panel(tab), _research(), {"NIFTY50": tab}, {}, target, CFG)
    assert perf["trendy"]["suitable_regime"] == TRENDING and perf["rangy"]["suitable_regime"] == CONSOLIDATING
    assert perf["thin"]["suitable_regime"] is None and perf["nodata"]["status"] == "not_evaluated"

    class S:
        name, underlyings = "KC Trend", ["NIFTY50"]
        ideal_conditions = type("C", (), {"trend": ["up", "down"]})()
    for regime, want in ((TRENDING, "research:trendy"), (CONSOLIDATING, "research:rangy")):
        rec = recommend(perf, {"NIFTY50": {"expected_regime": regime, "is_expiry": False}}, {"kc": S()}, CFG)
        assert [r["key"] for r in rec["primary"]] == [want]
        assert "averaged" in rec["primary"][0]["why"]
        ne = {r["key"]: r for r in rec["not_evaluated"]}
        assert "engine_a:kc" in ne and "not evidence" in ne["engine_a:kc"]["note"]
    low = recommend(perf, {"NIFTY50": {"expected_regime": "INSUFFICIENT_CONFIDENCE"}}, {}, CFG)
    assert low["primary"] == []


def test_strategy_stats_use_only_days_before_target():
    df, _, cal = make_market(300)
    tab = session_table(df)
    panel = strategy_panel(tab)
    target = tab.index[200]
    a = analyse(panel, _research(), {"NIFTY50": tab}, {}, target, CFG)
    panel2 = panel.copy()
    panel2.loc[panel2["day"] >= target, "ret"] = -1e6
    b = analyse(panel2, _research(), {"NIFTY50": tab}, {}, target, CFG)
    assert a["trendy"]["by_regime"] == b["trendy"]["by_regime"]
