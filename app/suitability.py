"""Suitability scores: turn the market-fit ranking into multiple recommendations shown as 60 / 70 / 80 %.

Actual suitability (0-100) of a strategy that trades the session:

  market fit      the fit score of the active engine (Claude's fit_score, or the rule-engine match of the
                  strategy's ideal conditions against its own index), 0-100.
  performance     from the strategy's real imported Tradetron P&L (research module), only when it is linked
                  to the strategy (research strategy "config_strategy_id") and has at least
                  MIN_ACTIVE_DAYS days on which it traded:
                    profit factor  0 at PF <= 1.0 ... 1 at PF >= 2.0          weight 0.5
                    win rate       0 at <= 40 %  ... 1 at >= 65 %              weight 0.3
                    max drawdown   1 at 0 %      ... 0 at >= 25 % of margin    weight 0.2
                  performance = 100 x the weighted sum.
  actual          round(0.6 x market fit + 0.4 x performance). Without a usable record the performance part
                  is neutral (NEUTRAL_PERFORMANCE = 50): an unproven strategy never outranks a proven one with
                  the same market fit, and a strategy with a poor record ranks below an unproven one. The
                  neutral value is only used in the score; the card shows "—" and says no P&L is linked.

Recommended: actual >= MIN_SUITABILITY (50), and neither gate applies:
  * losing record   the strategy's imported P&L has a profit factor below 1.0 (it lost money overall);
  * wrong market    rule-engine mode only: the index's direction is one the strategy's ideal conditions rule out
                    (e.g. a straddle built for sideways markets on a trending day). Claude reads the full logic
                    and scores that itself.
Everything else, and every strategy that does not trade the session, is "not recommended" with a reason.

Displayed percentage (never above 80 %: no strategy is certain to work):
  display = clamp(floor(actual / 10) x 10 - 20, 60, 80)
  i.e. actual 100 -> 80 %, 90-99 -> 70 %, 50-89 -> 60 %. The mapping is monotonic, so the displayed
  order always agrees with the actual scores, and the same actual score always shows the same value.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math

log = logging.getLogger(__name__)

MIN_SUITABILITY = 50
MIN_ACTIVE_DAYS = 20
NEUTRAL_PERFORMANCE = 50.0
FIT_WEIGHT, PERF_WEIGHT = 0.6, 0.4
DISPLAY_TIERS = (60, 70, 80)
TIER_LABELS = {80: "Strong match", 70: "Good match", 60: "Moderate match"}
METHOD = {
    "threshold": MIN_SUITABILITY,
    "display_tiers": list(DISPLAY_TIERS),
    "min_active_days": MIN_ACTIVE_DAYS,
    "summary": (f"Suitability combines how well tomorrow's market suits each strategy ({FIT_WEIGHT:.0%}) with its "
                f"real Tradetron P&L record ({PERF_WEIGHT:.0%}: profit factor, win rate, max drawdown) when at least "
                f"{MIN_ACTIVE_DAYS} traded days are imported (a strategy without one counts as neutral). Strategies below "
                f"{MIN_SUITABILITY}% are not recommended. Shown as 60/70/80% — never 100%, because no strategy is certain."),
}


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def display_pct(actual: float | None) -> int | None:
    """60 / 70 / 80 for a recommended score; None below the threshold."""
    if actual is None or actual < MIN_SUITABILITY:
        return None
    return int(_clamp(math.floor(actual / 10) * 10 - 20, DISPLAY_TIERS[0], DISPLAY_TIERS[-1]))


def performance_score(stats: dict | None) -> float | None:
    """0-100 from a real P&L record, or None when there is no usable record."""
    if not stats or (stats.get("active_days") or 0) < MIN_ACTIVE_DAYS:
        return None
    pf, wr, dd = stats.get("profit_factor"), stats.get("win_rate"), stats.get("max_drawdown_pct_margin")
    if pf is None:
        # perf_stats leaves PF undefined when there are no losing days; with winning days that is the best case.
        if not stats.get("win_days") or stats.get("loss_days"):
            return None
        pf_part = 1.0
    else:
        pf_part = _clamp((pf - 1.0) / 1.0)
    wr_part = _clamp(((wr or 0.0) - 0.40) / 0.25)
    dd_part = 1.0 - _clamp(abs(dd or 0.0) / 25.0)
    return round(100 * (0.5 * pf_part + 0.3 * wr_part + 0.2 * dd_part), 1)


def actual_score(fit: float, perf: float | None) -> int:
    fit = _clamp(float(fit), 0, 100)
    return round(FIT_WEIGHT * fit + PERF_WEIGHT * (NEUTRAL_PERFORMANCE if perf is None else perf))


# ---- strategy P&L from the research module -------------------------------------------------------
class PerformanceSource:
    """Real per-strategy P&L statistics for catalog strategies, from imported Tradetron P&L.

    A research strategy carries a strategy's P&L for the selector when its `config_strategy_id` names the
    catalog strategy (set in Admin → Strategy research → Data). Nothing is estimated or inferred from names.
    """

    def __init__(self, research):
        self.research = research

    def fingerprint(self) -> str:
        """Changes whenever linked P&L or links change, so cached picks are refreshed."""
        try:
            rows = self.research.db.all(
                "SELECT s.id, s.config_strategy_id, s.margin, s.active, COUNT(d.day) AS n, MAX(d.day) AS last, "
                "ROUND(SUM(d.gross_pnl), 2) AS gross, ROUND(SUM(COALESCE(d.charges, 0)), 2) AS charges "
                "FROM strategies s LEFT JOIN strategy_days d ON d.strategy_id = s.id "
                "WHERE s.config_strategy_id != '' GROUP BY s.id ORDER BY s.id")
        except Exception:                             # noqa: BLE001 - no research data means "no performance"
            log.warning("research data unavailable for suitability", exc_info=True)
            return "none"
        return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str).encode()).hexdigest()[:12] if rows else "none"

    def by_strategy(self) -> dict[str, dict]:
        try:
            links = {r["id"]: r.get("config_strategy_id") or "" for r in self.research.strategies_view()
                     if r.get("active", 1)}
            if not any(links.values()):
                return {}
            report = self.research.performance()
        except Exception:                             # noqa: BLE001
            log.warning("strategy performance unavailable for suitability", exc_info=True)
            return {}
        out: dict[str, dict] = {}
        for s in report.get("strategies", []):
            cid, st = links.get(s["id"]), s.get("stats")
            if not cid or not st:
                continue
            item = {"research_id": s["id"], "source_name": s.get("name"), "first_day": s.get("first_day"),
                    "last_day": s.get("last_day"), "stats": st}
            # Two P&L series linked to one strategy: keep the longer record.
            if cid not in out or (st.get("active_days") or 0) > (out[cid]["stats"].get("active_days") or 0):
                out[cid] = item
        return out


# ---- building the recommendation ------------------------------------------------------------------
def condition_of(regime: dict | None) -> dict:
    """Trending / Consolidating label for one index's regime (as classified by app.analysis.regime)."""
    if not regime:
        return {"label": "Unknown", "kind": "unknown"}
    trending = regime.get("trend") in ("up", "down") and regime.get("trend_strength") in ("moderate", "strong")
    return {"label": "Trending" if trending else "Consolidating", "kind": "trend" if trending else "range",
            "direction": regime.get("trend"), "strength": regime.get("trend_strength"),
            "volatility": regime.get("volatility"), "detail": regime.get("label")}


def suited_condition(strategy) -> str:
    """What the strategy's author declared it is built for (from its ideal conditions; not evidence)."""
    trend = set(strategy.ideal_conditions.trend or [])
    if not trend or (trend & {"up", "down"} and "sideways" in trend):
        return "Both"
    return "Consolidating" if trend == {"sideways"} else "Trending"


def _shortfalls(strategy, score: dict | None) -> list[str]:
    from .service import DIM_LABELS, _regime_value, _wanted     # local import: service imports this module
    if not score:
        return []
    regime, where = score.get("regime") or {}, score.get("on") or "the market"
    out = []
    for dim, v in (score.get("breakdown") or {}).items():
        if v < 1.0 and (dim != "squeeze" or regime.get("squeeze") is not None):
            label = "" if dim == "squeeze" else DIM_LABELS[dim] + " "
            out.append(f"wants {label}{_wanted(strategy, dim)} but {where} shows {_regime_value(regime, dim)}")
    return out


def _stats_view(perf: dict | None) -> dict | None:
    if not perf:
        return None
    st = perf["stats"]
    return {"win_rate": st.get("win_rate"), "profit_factor": st.get("profit_factor"),
            "max_drawdown": st.get("max_drawdown"), "max_drawdown_pct_margin": st.get("max_drawdown_pct_margin"),
            "net_pnl": st.get("net_pnl"), "active_days": st.get("active_days"), "days": st.get("days"),
            "first_day": perf.get("first_day"), "last_day": perf.get("last_day"),
            "research_id": perf.get("research_id"), "source_name": perf.get("source_name")}


def _record_line(st: dict) -> str:
    pf = "no losing days" if st.get("profit_factor") is None else f"profit factor {st['profit_factor']:.2f}"
    return (f"Its imported record over {st['active_days']} traded days: win rate {st['win_rate']:.0%}, {pf}, "
            f"max drawdown {abs(st.get('max_drawdown_pct_margin') or 0):.1f}% of margin.")


def build(rec: dict, scores: list[dict], strategies, markets: dict, performance: dict | None, *,
          engine: str, labels: dict | None = None) -> dict:
    """rec: the engine's recommendation (rankings, excluded, top_strategy_id). scores: rule_scores.
    markets: {index_key: regime dict}. performance: PerformanceSource.by_strategy(). labels: index -> label."""
    by_id = {s.id: s for s in strategies}
    performance, labels = performance or {}, labels or {}
    rule_by_id = {sc["strategy_id"]: sc for sc in scores}
    no_trade_call = rec.get("top_strategy_id") == "NO_TRADE" and engine == "claude"
    recommended, rejected = [], []

    for a in rec.get("rankings", []):
        s = by_id.get(a["strategy_id"])
        if s is None:
            continue
        idx = [u for u in s.underlyings if u in markets] or [k for k in markets if not s.underlyings][:1]
        conds = [condition_of(markets[u]) for u in idx]
        cond = conds[0] if conds and all(c["label"] == conds[0]["label"] for c in conds) else (
            {"label": "Mixed", "kind": "unknown", "detail": "; ".join(f"{labels.get(u, u)}: {c['label']}"
                                                                      for u, c in zip(idx, conds))} if conds
            else condition_of(None))
        cond = {**cond, "index": ", ".join(labels.get(u, u) for u in idx) or None}
        perf = performance.get(s.id)
        p_score = performance_score(perf["stats"] if perf else None)
        fit = a["fit_score"]
        actual = actual_score(fit, p_score)
        evidence = "historical" if p_score is not None else "thin" if perf else "none"
        item = {"strategy_id": s.id, "name": s.name, "category": s.category,
                "run_on": cond["index"], "market_condition": cond, "suited_condition": suited_condition(s),
                "actual_score": actual, "fit_score": fit, "performance_score": p_score, "evidence": evidence,
                "stats": _stats_view(perf), "watch_out": a.get("watch_out") or ""}
        market_why = a.get("why") or ""
        if engine != "claude":
            gaps = _shortfalls(s, rule_by_id.get(s.id))
            market_why = ("Matches all of its ideal conditions" if not gaps else
                          "Matches its ideal conditions only in part: " + "; ".join(gaps)) + \
                         (f" on {cond['index']} ({cond.get('detail') or cond['label'].lower()})." if cond["index"] else ".")
        if p_score is not None:
            item["record_note"] = _record_line(perf["stats"])
        elif perf:
            item["record_note"] = (f"Only {perf['stats'].get('active_days') or 0} traded days of P&L are imported "
                                   f"(need {MIN_ACTIVE_DAYS}), so its record counts as neutral in the score.")
        else:
            item["record_note"] = "No P&L history is linked to this strategy, so its record counts as neutral in the score."
        rs = rule_by_id.get(s.id) or {}
        losing = p_score is not None and perf["stats"].get("profit_factor") is not None \
            and perf["stats"]["profit_factor"] < 1.0
        wrong_market = engine != "claude" and (rs.get("breakdown") or {}).get("trend") == 0
        if actual >= MIN_SUITABILITY and not no_trade_call and not losing and not wrong_market:
            item.update(display_pct=display_pct(actual), tier=TIER_LABELS[display_pct(actual)],
                        explanation=market_why or "Fits the expected market for this session.")
            recommended.append(item)
        else:
            reasons = []
            if no_trade_call:
                reasons.append(rec.get("why_top_over_others") or "The AI analysis found no strategy that fits this session.")
            if actual < MIN_SUITABILITY:
                reasons.append(f"Suitability {actual}% is below the {MIN_SUITABILITY}% minimum.")
            elif losing:
                reasons.append(f"Its imported P&L loses money overall (profit factor "
                               f"{perf['stats']['profit_factor']:.2f}, below 1.0), so it is not recommended.")
            elif wrong_market:
                reasons.append(f"Built for {suited_condition(s).lower()} markets, but {cond['index'] or 'the market'} "
                               f"is expected to be {cond['label'].lower()}.")
            if engine == "claude":
                if market_why:
                    reasons.append(market_why)
            else:
                reasons.extend(g[0].upper() + g[1:] + "." for g in _shortfalls(s, rule_by_id.get(s.id))[:2])
            if p_score is not None and p_score < MIN_SUITABILITY:
                item["record_note"] = "Weak historical record. " + item["record_note"]
            kind = "unsuitable" if actual < MIN_SUITABILITY or no_trade_call else "losing_record" if losing else "wrong_market"
            rejected.append({**item, "kind": kind, "reasons": reasons or ["Does not fit the expected market."]})

    for x in rec.get("excluded") or []:
        s = by_id.get(x["strategy_id"])
        if s is not None:
            rejected.append({"strategy_id": s.id, "name": s.name, "category": s.category, "kind": x.get("kind", "schedule"),
                             "actual_score": None, "reasons": list(x.get("reasons") or []),
                             "suited_condition": suited_condition(s)})

    # Best first: suitability, then a real record over none, then the stronger record, then name.
    recommended.sort(key=lambda r: (-r["actual_score"], r["evidence"] != "historical",
                                    -(r["performance_score"] or 0), r["name"].lower()))
    for i, r in enumerate(recommended, 1):
        r["rank"] = i
    rejected.sort(key=lambda r: (r["kind"] == "schedule", -(r["actual_score"] or 0), r["name"].lower()))
    return {"recommended": recommended, "not_recommended": rejected, "method": METHOD}


def apply(rec: dict, suit: dict) -> None:
    """Make the headline pick agree with the suitability ranking (the best recommended card, or NO_TRADE)."""
    rec["suitability"] = suit
    top = suit["recommended"][0] if suit["recommended"] else None
    old = rec.get("top_strategy_id")
    rec["top_strategy_id"] = top["strategy_id"] if top else "NO_TRADE"
    if top and top["strategy_id"] != old:
        # The engine's own text was about another strategy: replace it with this strategy's facts.
        rec["why"] = top["explanation"] + (" " + top["record_note"] if top["evidence"] == "historical" else "")
        others = suit["recommended"][1:]
        rec["why_top_over_others"] = (
            f"{top['name']} has the highest suitability ({top['display_pct']}%)"
            + (f"; next is {others[0]['name']} ({others[0]['display_pct']}%)." if others else ".")
            + (" Its imported P&L record lifts it above strategies with a similar market fit."
               if top["evidence"] == "historical" else ""))
        if "whatsapp_line" in rec:
            rec["whatsapp_line"] = f"{top['name']}: {top['display_pct']}% suitability for this session."
    elif not top and old != "NO_TRADE":
        rec["why_top_over_others"] = (f"No strategy reaches the {MIN_SUITABILITY}% minimum suitability for this "
                                      "session, so none is recommended.")
        if "whatsapp_line" in rec:
            rec["whatsapp_line"] = "No strategy fits this session well enough to recommend."


def redact_stats(payload: dict) -> dict:
    """Copy of a pick without P&L statistics, for viewers the admin has not shared performance with.
    The suitability scores still use the real record; only its numbers are withheld."""
    suit = (payload or {}).get("recommendation", {}).get("suitability")
    if not suit:
        return payload
    out = copy.deepcopy(payload)
    rec = out["recommendation"]
    for group in ("recommended", "not_recommended"):
        for item in rec["suitability"].get(group, []):
            if item.get("stats") is not None or item.get("evidence") in ("historical", "thin"):
                item["stats"] = None
                item["record_note"] = ("Its imported P&L record is part of this score (the numbers are not shared yet)."
                                       if item.get("evidence") == "historical" else
                                       "Not enough imported P&L yet, so its record counts as neutral in the score.")
    top = next(iter(rec["suitability"]["recommended"]), None)
    if top and top["strategy_id"] == rec.get("top_strategy_id") and "traded days" in (rec.get("why") or ""):
        rec["why"] = top["explanation"]
    rec["suitability"]["stats_hidden"] = True
    return out
