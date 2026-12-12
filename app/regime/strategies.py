"""StrategyPerformanceAnalyzer and StrategyRecommendationEngine.

Every strategy-day of imported Tradetron P&L is labelled with the *realised* classification of that
session on the strategy's own index (TRENDING or CONSOLIDATING). This is historical attribution, so it
uses only sessions before the target. A strategy is suitable for a regime only when its own P&L shows:
  * at least `min_regime_days` recorded days in that regime;
  * a positive conservative (bootstrap lower-bound) mean in that regime;
  * a higher mean in that regime than in the other one;
  * a profit factor above `min_profit_factor` in that regime.
So each strategy is suitable for at most one regime and the two lists never mix. Names, categories and
the authors' declared "ideal conditions" are never used to decide eligibility; strategies without P&L
are listed as not evaluated.

Ranking score, in ₹ per ₹1,00,000 margin per session:
  lower bound of the regime mean
  + w_recent * shrunk(recent regime mean - regime mean)
  + w_expiry * shrunk(expiry regime mean - regime mean)       only when the target is an expiry session
  - w_tail   * |CVaR 95 in the regime|                         when 20+ regime days exist
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ..selector.risk import block_bootstrap_means, metrics, stable_seed
from . import CONSOLIDATING, TRENDING
from .model import WEEKDAYS, expiry_flag


def _shrink(delta: float, n: int, k: float = 20.0) -> float:
    return delta * n / (n + k)


def regime_stats(y: np.ndarray, days: list[str], trades, key: str, regime: str, cfg) -> dict:
    m = metrics(y, days) if len(y) else metrics([])
    lcb = None
    if len(y) >= 2:
        boot = block_bootstrap_means(y, cfg.bootstrap, stable_seed(cfg.seed, key, regime))
        lcb = float(np.quantile(boot, cfg.lower_quantile))
    return {"days": int(len(y)), "mean": m["mean"], "lower_bound": lcb, "win_rate": m["win_rate"],
            "profit_factor": m["profit_factor"], "max_drawdown": m["max_drawdown"], "cvar_95": m["cvar_95"],
            "total": float(y.sum()) if len(y) else None,
            "trades": int(np.nansum(trades)) if trades is not None and len(trades) and not np.all(np.isnan(trades))
            else None}


def analyse(panel: pd.DataFrame, research: list[dict], tables: dict, expiry_by_symbol: dict, target_day: str,
            cfg) -> dict:
    """Per-strategy performance by realised regime. Returns {strategy_id: {...}}."""
    out = {}
    p = panel[panel["day"] < target_day] if not panel.empty else panel
    for s in sorted(research, key=lambda r: r["id"]):
        sid, u = s["id"], s["underlying"]
        rows = p[p["strategy"] == sid] if not p.empty else p
        base = {"id": sid, "name": s["name"], "underlying": u, "tradetron_id": s.get("tradetron_id") or None}
        if rows.empty:
            out[sid] = {**base, "status": "not_evaluated", "reason": "no imported Tradetron P&L"}
            continue
        tab = tables.get(u)
        if tab is None or tab.empty:
            out[sid] = {**base, "status": "not_evaluated", "reason": f"no market data for {u}"}
            continue
        cls = tab["classification"]
        rows = rows.assign(regime=rows["day"].map(cls))
        unlabelled = int(rows["regime"].isna().sum() + (rows["regime"] == "INVALID").sum())
        rows = rows[rows["regime"].isin([TRENDING, CONSOLIDATING])]
        trades = rows["trades"].to_numpy(float) if "trades" in rows else None
        stats = {}
        for r in (TRENDING, CONSOLIDATING):
            g = rows[rows["regime"] == r]
            st = regime_stats(g["ret"].to_numpy(float), g["day"].tolist(),
                              trades[(rows["regime"] == r).to_numpy()] if trades is not None else None, sid, r, cfg)
            recent = g.tail(cfg.recent_window)
            st["recent_mean"] = float(recent["ret"].mean()) if len(recent) else None
            st["recent_days"] = int(len(recent))
            exp = g[g["day"].map(lambda d: expiry_flag(d, expiry_by_symbol.get(u, {})) is True)]
            st["expiry_days"] = int(len(exp))
            st["expiry_mean"] = float(exp["ret"].mean()) if len(exp) else None
            stats[r] = st
        wd = rows.assign(w=pd.to_datetime(rows["day"]).dt.weekday).groupby("w")["ret"].agg(["mean", "count"])
        by_weekday = {WEEKDAYS[int(w)]: {"mean": float(v["mean"]), "days": int(v["count"])} for w, v in wd.iterrows()}
        suit, why = suitability(stats, cfg)
        out[sid] = {**base, "status": "evaluated", "first_day": rows["day"].min() if len(rows) else None,
                    "last_day": rows["day"].max() if len(rows) else None, "unlabelled_days": unlabelled,
                    "by_regime": stats, "by_weekday": by_weekday, "suitable_regime": suit, "suitability_reasons": why}
    return out


def suitability(stats: dict, cfg) -> tuple[str | None, list[str]]:
    reasons = []
    for r, other in ((TRENDING, CONSOLIDATING), (CONSOLIDATING, TRENDING)):
        a, b = stats[r], stats[other]
        fails = []
        if a["days"] < cfg.min_regime_days:
            fails.append(f"{a['days']} {r.lower()} days (need {cfg.min_regime_days})")
        if a["lower_bound"] is None or a["lower_bound"] <= 0:
            fails.append(f"conservative {r.lower()} mean not positive")
        if a["mean"] is not None and b["mean"] is not None and a["mean"] <= b["mean"]:
            fails.append(f"does not do better in {r.lower()} than in {other.lower()} sessions")
        no_losses = a["profit_factor"] is None and a["win_rate"] == 1.0      # undefined PF: no losing days
        if not no_losses and (a["profit_factor"] is None or a["profit_factor"] <= cfg.min_profit_factor):
            fails.append(f"{r.lower()} profit factor not above {cfg.min_profit_factor:g}")
        if not fails:
            return r, [f"proven in {r.lower()} sessions"]
        reasons.append(f"{r}: " + "; ".join(fails))
    return None, reasons


def score(st: dict, target_is_expiry: bool, cfg) -> tuple[float, dict]:
    w = cfg.weights
    parts = {"lower_bound": st["lower_bound"]}
    s = st["lower_bound"]
    if st["recent_mean"] is not None and st["mean"] is not None:
        parts["recent_adj"] = w.get("recent", 0) * _shrink(st["recent_mean"] - st["mean"], st["recent_days"])
        s += parts["recent_adj"]
    if target_is_expiry and st["expiry_days"] >= cfg.min_cell and st["expiry_mean"] is not None:
        parts["expiry_adj"] = w.get("expiry", 0) * _shrink(st["expiry_mean"] - st["mean"], st["expiry_days"])
        s += parts["expiry_adj"]
    if st["cvar_95"] is not None:
        parts["tail_adj"] = -w.get("tail", 0) * abs(st["cvar_95"])
        s += parts["tail_adj"]
    return float(s), parts


def recommend(perf: dict, predictions: dict, engine_a: dict, cfg) -> dict:
    """predictions: {symbol: {"expected_regime", "is_expiry", ...}}. Returns primary and other lists."""
    primary, other, not_eval = [], [], []
    for sid, p in perf.items():
        if p["status"] != "evaluated":
            not_eval.append({"key": f"research:{sid}", "name": p["name"], "underlying": p["underlying"],
                             "reason": p["reason"]})
            continue
        pred = predictions.get(p["underlying"]) or {}
        regime = pred.get("expected_regime")
        item = {"key": f"research:{sid}", "name": p["name"], "underlying": p["underlying"],
                "suitable_regime": p["suitable_regime"], "by_regime": p["by_regime"]}
        if regime not in (TRENDING, CONSOLIDATING):
            other.append({**item, "reason": f"no confident regime forecast for {p['underlying']}"})
        elif p["suitable_regime"] != regime:
            other.append({**item, "reason": "; ".join(p["suitability_reasons"]) if not p["suitable_regime"] else
                          f"suited to {p['suitable_regime'].lower()} sessions, forecast is {regime.lower()}"})
        else:
            st = p["by_regime"][regime]
            sc, parts = score(st, bool(pred.get("is_expiry")), cfg)
            why = (f"In {st['days']} past {regime.lower()} sessions on {p['underlying']} it averaged "
                   f"₹{st['mean']:,.0f} per lakh of margin (conservative ₹{st['lower_bound']:,.0f}), "
                   f"win rate {st['win_rate']:.0%}, profit factor "
                   f"{'n/a (no losing days)' if st['profit_factor'] is None else format(st['profit_factor'], '.2f')}, "
                   f"max drawdown ₹{st['max_drawdown']:,.0f}.")
            if "expiry_adj" in parts:
                why += f" Expiry-session record ({st['expiry_days']} days) adjusts the score by {parts['expiry_adj']:+,.0f}."
            primary.append({**item, "score": sc, "score_parts": parts, "why": why})
    primary.sort(key=lambda r: (-r["score"], r["key"]))
    for i, r in enumerate(primary, 1):
        r["rank"] = i
    for sid in sorted(engine_a):
        s = engine_a[sid]
        not_eval.append({"key": f"engine_a:{sid}", "name": s.name,
                         "underlying": ",".join(s.underlyings) or None,
                         "reason": "no historical P&L linked to this strategy (mapping/export unverified)",
                         "declared_ideal_trend": list(s.ideal_conditions.trend),
                         "note": "declared by the strategy author; not evidence and not used for selection"})
    return {"primary": primary, "other": other, "not_evaluated": not_eval}
