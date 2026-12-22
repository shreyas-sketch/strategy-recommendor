"""Suitability: an individual 0-100 score for every strategy, recommended at 50 or more.

Market fit (the suitability score)
  AI engine    Claude's fit_score for the strategy (it reads each strategy's full logic and the market data).
  Rule engine  graded_fit() below, from the actual market numbers of the strategy's own index:
    trend fit       trendiness tau in [0, 1] = mean of
                      ADX            15 -> 0 ... 35 -> 1
                      efficiency     0.10 -> 0 ... 0.50 -> 1
                      choppiness     61.8 -> 0 ... 38.2 -> 1
                    built for trends (up/down)     fit = tau, or 0 when the index moves against its direction
                    built for ranges (sideways)    fit = 1 - tau
                    built for both / not stated    fit = 1
                    market type contradicts what it is built for (a range strategy when the index is expected
                    to trend, or the reverse): fit is capped at 0.3, which keeps the score below 50
    volatility fit  from the index's volatility percentile and the strategy's preferred range (its declared
                    levels: low 0-25, normal 25-75, high 75-93, extreme 93-100): 1 at the middle of the
                    range, 0.7 at its edges, then falling to 0 at 25 points outside it; 1 when not stated
    squeeze fit     1 when it matches the strategy's squeeze preference, else 0.3 (only when it states one)
    fit = 100 x trend^0.6 x (0.5 + 0.5 volatility)^0.4 [x (0.7 + 0.3 squeeze)]
    Multiplying means the strategy needs the right market type; volatility outside its range lowers the
    score but cannot rescue a wrong market. Averaged over the strategy's indices. No market data for its
    index -> unavailable (no number shown).

Recommended: score >= MIN_SUITABILITY (50); otherwise Not Recommended with the score and the reason.

Displayed percentage, never above 80 % (no strategy is certain to work); one number per score:
  below 50   the score itself (e.g. 40 %), in the Not Recommended section
  50 - 100   50 % + 0.6 x (score - 50)         e.g. 60 -> 56 %, 75 -> 65 %, 90 -> 74 %, 100 -> 80 %
The mapping is monotonic, so the order of percentages always matches the order of scores. Strategies
with the same score are the ones whose declared conditions and index are the same; they are not split
artificially.

Imported P&L is not used here and no performance statistic is shown with a recommendation.
"""

from __future__ import annotations

import math

MIN_SUITABILITY = 50
MAX_DISPLAY = 80
VOL_BANDS = {"low": (0, 25), "normal": (25, 75), "high": (75, 93), "extreme": (93, 100)}
METHOD = {
    "threshold": MIN_SUITABILITY,
    "max_display": MAX_DISPLAY,
    "summary": ("Each strategy is scored on how well tomorrow's expected market on its own index suits the way it "
                f"trades. {MIN_SUITABILITY}% or more is recommended. Shown up to {MAX_DISPLAY}% — never 100%, "
                "because no strategy is certain to work."),
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def display_pct(score: float | None) -> int | None:
    if score is None:
        return None
    s = _clamp(float(score), 0, 100)
    if s < MIN_SUITABILITY:
        return int(round(s))
    return int(round(MIN_SUITABILITY + (s - MIN_SUITABILITY) * (MAX_DISPLAY - MIN_SUITABILITY) / (100 - MIN_SUITABILITY)))


def tier_of(pct: int | None, recommended: bool) -> str:
    if pct is None:
        return "Unavailable"
    if not recommended:
        return "Not recommended"
    return "Strong match" if pct >= 70 else "Good match" if pct >= 60 else "Fair match"


# ---- graded market fit (rule engine) ---------------------------------------------------------------
def trendiness(primary: dict | None) -> float | None:
    p = primary or {}
    parts = []
    if p.get("adx") is not None:
        parts.append(_clamp((p["adx"] - 15) / 20))
    if p.get("efficiency_ratio") is not None:
        parts.append(_clamp((p["efficiency_ratio"] - 0.10) / 0.40))
    if p.get("choppiness") is not None:
        parts.append(_clamp((61.8 - p["choppiness"]) / 23.6))
    return sum(parts) / len(parts) if parts else None


def _trend_fit(wants: set, direction: str, tau: float) -> float:
    if not wants or wants >= {"up", "down", "sideways"}:
        return 1.0
    dirs = wants & {"up", "down"}
    with_trend = tau if (direction in dirs or direction == "sideways") else 0.0
    if "sideways" not in wants:
        return with_trend
    if not dirs:
        return 1.0 - tau
    return max(1.0 - tau, with_trend)


def _vol_fit(wanted: list[str], pct: float | None) -> float:
    bands = [VOL_BANDS[w] for w in wanted or [] if w in VOL_BANDS]
    if not bands or pct is None:
        return 1.0
    lo, hi = min(b[0] for b in bands), max(b[1] for b in bands)
    if lo <= pct <= hi:
        half = (hi - lo) / 2 or 1
        return 1 - 0.3 * abs(pct - (lo + hi) / 2) / half
    return 0.7 * _clamp(1 - min(abs(pct - lo), abs(pct - hi)) / 25)


MISMATCH_CAP = 0.3


def graded_fit(strategy, market: dict) -> dict | None:
    """market: {"regime": ..., "primary": ...} for one index. None when it cannot be scored."""
    regime, tau = market.get("regime") or {}, trendiness(market.get("primary"))
    if not regime or tau is None:
        return None
    c = strategy.ideal_conditions
    t = _trend_fit(set(c.trend or []), regime.get("trend"), tau)
    built, kind = suited_condition(strategy), condition_of(regime)["kind"]
    mismatch = (built == "Trending" and kind == "range") or (built == "Consolidating" and kind == "trend")
    if mismatch:
        t = min(t, MISMATCH_CAP)
    v = _vol_fit(list(c.volatility or []), regime.get("volatility_score"))
    score = 100 * t ** 0.6 * (0.5 + 0.5 * v) ** 0.4
    if c.squeeze != "any":
        score *= 0.7 + 0.3 * (1.0 if bool(c.squeeze) == bool(regime.get("squeeze")) else 0.0)
    return {"score": round(score, 1), "trend_fit": t, "vol_fit": v, "trendiness": tau, "mismatch": mismatch}


# ---- wording ---------------------------------------------------------------------------------------
def condition_of(regime: dict | None) -> dict:
    """Trending / Consolidating label for one index's expected regime."""
    if not regime:
        return {"label": "Unknown", "kind": "unknown"}
    trending = regime.get("trend") in ("up", "down") and regime.get("trend_strength") in ("moderate", "strong")
    return {"label": "Trending" if trending else "Consolidating", "kind": "trend" if trending else "range",
            "direction": regime.get("trend") if trending else None, "volatility": regime.get("volatility")}


def suited_condition(strategy) -> str:
    """The market type the strategy is built for, from its declared ideal conditions."""
    trend = set(strategy.ideal_conditions.trend or [])
    if not trend or (trend & {"up", "down"} and "sideways" in trend):
        return "Both"
    return "Consolidating" if trend == {"sideways"} else "Trending"


def _market_phrase(cond: dict, where: str) -> str:
    if cond["kind"] == "trend":
        return f"{where} is expected to trend {cond['direction']}"
    if cond["kind"] == "range":
        return f"{where} is expected to move sideways"
    return f"the market on {where} is unclear"


def _rules_text(strategy, cond: dict, where: str, g: dict, per_index: list | None = None) -> tuple[str, list[str]]:
    """Plain-language reason for a rule-engine score: (sentence, list of shortfalls)."""
    built = suited_condition(strategy)
    if per_index and len(per_index) > 1 and cond["kind"] == "unknown":
        market = " and ".join(_market_phrase(c, w) for w, c in per_index)
    else:
        market = _market_phrase(cond, where)
    gaps = []
    if g.get("mismatch"):
        gaps.append(f"it is built for {built.lower()} markets")
    elif g["trend_fit"] < 0.5:
        if built == "Trending" and cond["kind"] == "trend":
            gaps.append(f"it trades the other direction to the one {where} is expected to take")
        elif built == "Trending":
            gaps.append(f"it needs a clear trend and {where} lacks one")
        elif built == "Consolidating":
            gaps.append(f"it needs a quiet, sideways market and {where} is trending")
    elif g["trend_fit"] < 0.75 and built != "Both":
        gaps.append("the trend is only moderately clear" if built == "Trending" else "the market is not fully calm")
    if g["vol_fit"] < 0.7 and cond.get("volatility"):
        gaps.append(f"volatility is {cond['volatility']}, outside the range it prefers")
    if not gaps:
        return f"{market[0].upper() + market[1:]}, the conditions this {built.lower()}-market strategy is built for.", []
    return f"{market[0].upper() + market[1:]}, but " + " and ".join(gaps) + ".", gaps


# ---- building the recommendation ------------------------------------------------------------------
def build(rec: dict, strategies, markets: dict, *, engine: str, labels: dict | None = None) -> dict:
    """rec: the engine's recommendation (rankings, excluded, top_strategy_id, why_top_over_others).
    strategies: every strategy considered for the session (scored or not).
    markets: {index_key: {"regime": ..., "primary": ...}}. labels: index key -> display label."""
    labels = labels or {}
    by_rank = {a["strategy_id"]: a for a in rec.get("rankings", [])}
    excluded = {x["strategy_id"]: x for x in rec.get("excluded") or []}
    no_trade_call = engine == "claude" and rec.get("top_strategy_id") == "NO_TRADE"
    recommended, rejected = [], []

    for s in strategies:
        if s.id in excluded:
            continue
        idx = [u for u in s.underlyings if u in markets] or ([] if s.underlyings else list(markets)[:1])
        where = ", ".join(labels.get(u, u) for u in idx) or "its index"
        conds = [condition_of(markets[u].get("regime")) for u in idx]
        cond = conds[0] if conds and all(c["label"] == conds[0]["label"] for c in conds) else (
            {"label": "Mixed", "kind": "unknown"} if conds else condition_of(None))
        item = {"strategy_id": s.id, "name": s.name, "category": s.category, "run_on": where if idx else None,
                "market_condition": {**cond, "index": where if idx else None},
                "suited_condition": suited_condition(s)}

        score, gaps, why = None, [], ""
        if engine == "claude" and s.id in by_rank:
            score = float(_clamp(by_rank[s.id]["fit_score"], 0, 100))
            why = by_rank[s.id].get("why") or ""
        elif engine != "claude" and idx:
            fits = [graded_fit(s, markets[u]) for u in idx]
            if all(fits):
                g = {k: sum(f[k] for f in fits) / len(fits) for k in ("score", "trend_fit", "vol_fit")}
                g["mismatch"] = any(f["mismatch"] for f in fits)
                score = g["score"]
                why, gaps = _rules_text(s, cond, where, g, [(labels.get(u, u), c) for u, c in zip(idx, conds)])
        if score is None:
            rejected.append({**item, "kind": "unavailable", "score": None, "display_pct": None,
                             "tier": tier_of(None, False),
                             "reasons": [f"Not enough market data for {where} to score it reliably."]})
            continue

        ok = score >= MIN_SUITABILITY and not no_trade_call
        pct = display_pct(score)
        item.update(score=round(score, 1), display_pct=pct, tier=tier_of(pct, ok))
        if ok:
            recommended.append({**item, "explanation": why or "Suits the market expected for this session."})
        else:
            reasons = []
            if no_trade_call:
                reasons.append(rec.get("why_top_over_others") or "The AI analysis found no strategy that fits this session.")
            if why and why not in reasons:
                reasons.append(why)
            rejected.append({**item, "kind": "unsuitable",
                             "reasons": reasons or ["Does not suit the market expected for this session."]})

    for sid, x in excluded.items():
        s = next((t for t in strategies if t.id == sid), None)
        if s is not None:
            rejected.append({"strategy_id": s.id, "name": s.name, "category": s.category, "kind": "schedule",
                             "score": None, "display_pct": None, "tier": "Not trading",
                             "suited_condition": suited_condition(s), "reasons": list(x.get("reasons") or [])})

    recommended.sort(key=lambda r: (-r["score"], r["name"].lower()))
    for i, r in enumerate(recommended, 1):
        r["rank"] = i
    order = {"unsuitable": 0, "unavailable": 1, "schedule": 2}
    rejected.sort(key=lambda r: (order.get(r["kind"], 3), -(r["score"] or 0), r["name"].lower()))
    return {"recommended": recommended, "not_recommended": rejected, "method": METHOD}


def apply(rec: dict, suit: dict) -> None:
    """Make the headline pick agree with the suitability ranking (the best recommended card, or NO_TRADE)."""
    rec["suitability"] = suit
    top = suit["recommended"][0] if suit["recommended"] else None
    old = rec.get("top_strategy_id")
    rec["top_strategy_id"] = top["strategy_id"] if top else "NO_TRADE"
    if top and top["strategy_id"] != old:
        rec["why"] = top["explanation"]
        nxt = suit["recommended"][1] if len(suit["recommended"]) > 1 else None
        rec["why_top_over_others"] = (f"{top['name']} suits this session best ({top['display_pct']}%)"
                                      + (f"; next is {nxt['name']} ({nxt['display_pct']}%)." if nxt else "."))
        if "whatsapp_line" in rec:
            rec["whatsapp_line"] = f"{top['name']}: {top['display_pct']}% suitability for this session."
    elif not top and old != "NO_TRADE":
        rec["why_top_over_others"] = (f"No strategy reaches {MIN_SUITABILITY}% suitability for this session, "
                                      "so none is recommended.")
        if "whatsapp_line" in rec:
            rec["whatsapp_line"] = "No strategy fits this session well enough to recommend."
