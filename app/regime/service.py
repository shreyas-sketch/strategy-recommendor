"""StrategySelectorController for the regime engine: assembles market data, calendars and strategy P&L
from the existing app, and returns the structured analysis. All analysis happens here, server-side."""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import date

import pandas as pd

from ..data.providers import now_ist
from ..exchange_calendar import ExchangeSessions
from ..research.db import now_iso
from ..research.features import daily_candles
from ..research.service import MARKET_SYMBOLS, clean
from . import CONSOLIDATING, MODEL_VERSION, TRENDING
from .backtest import in_sample, sensitivity, walk_forward
from .model import PATTERN_TEXT, WEEKDAYS, build_rows, direction_bias, event_flag, expiry_flag, pattern, predict, \
    range_bucket, reason_text
from .sessions import RegimeConfig, session_table
from .strategies import analyse, recommend

log = logging.getLogger(__name__)


class RegimeService:
    def __init__(self, settings, research, calendar=None, clock=now_ist):
        self.settings, self.research, self.calendar, self.clock = settings, research, calendar, clock

    # ---- configuration and calendars ---------------------------------------------------------------
    @property
    def cfg(self) -> RegimeConfig:
        return RegimeConfig.from_overrides(self.settings.admin.regime_config)

    def sessions(self) -> ExchangeSessions:
        return ExchangeSessions(self.settings.admin.market_holidays)

    def events(self) -> dict:
        a = self.settings.admin
        high = {e.date: e.model_dump() for e in a.market_events if e.impact == "high"}
        known_from = a.market_events_since or (min(high) if high else None)
        return {"by_day": high, "known_from": known_from,
                "all": sorted((e.model_dump() for e in a.market_events), key=lambda e: e["date"])}

    def expiry(self, symbol: str) -> dict:
        """Known expiry dates for the symbol and the period they fully cover (whole fetched years)."""
        dates = None
        if self.calendar is not None:
            try:
                dates = self.calendar.dates(symbol)
            except Exception:                          # noqa: BLE001 - calendar problems mean "unknown"
                log.warning("expiry calendar unavailable for %s", symbol, exc_info=True)
        if not dates:
            return {"dates": set(), "known_from": None, "known_to": None, "source": "unavailable"}
        years = sorted({d.year for d in dates})
        return {"dates": {d.isoformat() for d in dates}, "known_from": f"{years[0]}-01-01",
                "known_to": f"{years[-1]}-12-31", "source": "Groww expiry calendar"}

    # ---- market data -------------------------------------------------------------------------------
    def table(self, symbol: str, before: str, cfg: RegimeConfig) -> pd.DataFrame:
        daily, _, _ = daily_candles(self.research.db, symbol)
        if daily.empty:
            return pd.DataFrame()
        daily = daily[daily.index < before]                     # completed sessions only
        return session_table(daily, cfg)

    # ---- one index ---------------------------------------------------------------------------------
    def analyse_symbol(self, symbol: str, target: str, cfg: RegimeConfig, cal: ExchangeSessions,
                       events: dict) -> dict:
        tab = self.table(symbol, target, cfg)
        exp = self.expiry(symbol)
        prev = cal.previous(target)
        prev2 = cal.previous(prev)
        is_exp = expiry_flag(target, exp)
        ev_flag = event_flag(target, events)
        factors = {"expiry_day": is_exp, "expiry_source": exp["source"],
                   "weekday": WEEKDAYS[date.fromisoformat(target).weekday()],
                   "is_friday": date.fromisoformat(target).weekday() == 4,
                   "news_impact": "HIGH" if ev_flag else ("NONE" if ev_flag is False else "UNKNOWN"),
                   "events": [e for e in events["all"] if e["date"] == target]}
        if tab.empty:
            return {"symbol": symbol, "status": "no_data", "target_day": target, "market_factors": factors,
                    "market_prediction": {"expected_regime": "INSUFFICIENT_DATA",
                                          "reason": f"no daily market data imported for {symbol}"}}
        d1 = tab.loc[prev].to_dict() if prev in tab.index else None
        d2 = tab.loc[prev2].to_dict() if prev2 in tab.index else None
        missing = [d for d, row in ((prev2, d2), (prev, d1)) if row is None]
        pat = pattern(d2, d1)
        first = tab.index[0]
        rows = build_rows(tab, cal.between(first, target), exp, events, cfg)
        feats = {"pattern": pat, "weekday": factors["weekday"], "expiry": is_exp, "event": ev_flag,
                 "prev_range": range_bucket(d1.get("range_atr"), cfg) if d1 else None}
        pred = predict(rows, feats, cfg)
        if missing:
            pred = {"status": "insufficient_data", "history_sessions": len(rows),
                    "reason": "market data missing for the previous session(s): " + ", ".join(missing)
                    + " (the current session may not have completed, or data was not imported)"}
        bias, bias_why = direction_bias(d2, d1, pat) if not missing else ("NEUTRAL", "not enough data")
        prediction = {"expected_regime": pred.get("expected_regime", "INSUFFICIENT_DATA"),
                      "trending_probability": _pct(pred.get("trending_probability")),
                      "consolidating_probability": _pct(pred.get("consolidating_probability")),
                      "leaning": pred.get("leaning"), "direction_bias": bias, "direction_reason": bias_why,
                      "confidence": pred.get("confidence", "LOW"), "confidence_score": pred.get("confidence_score"),
                      "base_rate": _pct(pred.get("base_rate")), "history_sessions": pred.get("history_sessions"),
                      "factors": pred.get("factors", []), "reason": reason_text(pred, pat)}
        return {"symbol": symbol, "status": pred["status"], "target_day": target,
                "market_analysis": {"previous_session": _session(prev, d1), "day_before_previous": _session(prev2, d2),
                                    "two_day_pattern": pat, "pattern_description": PATTERN_TEXT[pat],
                                    "last_session_in_data": tab.index[-1],
                                    "invalid_sessions_excluded": len(tab.attrs.get("invalid", {}))},
                "market_prediction": prediction, "market_factors": factors, "_table": tab}

    # ---- full response -------------------------------------------------------------------------------
    def today(self, symbol: str | None = None) -> dict:
        cfg, cal, events = self.cfg, self.sessions(), self.events()
        target = cal.target(self.clock())
        symbol = (symbol or self.settings.admin.portfolio_benchmark or "NIFTY50").upper()
        if symbol not in MARKET_SYMBOLS:
            raise ValueError(f"symbol must be one of {', '.join(MARKET_SYMBOLS)}")
        per = {s: self.analyse_symbol(s, target, cfg, cal, events) for s in MARKET_SYMBOLS}
        tables = {s: r.pop("_table") for s, r in per.items() if "_table" in r}
        preds = {s: {"expected_regime": r["market_prediction"]["expected_regime"],
                     "is_expiry": r["market_factors"]["expiry_day"]} for s, r in per.items()}
        data = self.research._data()
        perf = analyse(data["panel"], data["strategies"], tables, {s: self.expiry(s) for s in MARKET_SYMBOLS},
                       target, cfg)
        recs = recommend(perf, preds, self.settings.strategies, cfg)
        main = per[symbol]
        regime = main["market_prediction"]["expected_regime"]
        primary = [r for r in recs["primary"] if r["underlying"] == symbol]
        if regime not in (TRENDING, CONSOLIDATING):
            note = ("No regime-specific recommendation: " + main["market_prediction"]["reason"])
        elif not primary:
            note = (f"No strategy on {symbol} has a proven record in {regime.lower()} sessions, so none is "
                    "recommended.")
        else:
            note = f"Showing only strategies with a proven record in {regime.lower()} sessions on {symbol}."
        return clean({
            "model_version": MODEL_VERSION, "generated_at": now_iso(), "symbol": symbol, "target_day": target,
            "market_analysis": main.get("market_analysis"), "market_prediction": main["market_prediction"],
            "market_factors": main["market_factors"],
            "strategy_recommendations": {"eligible_regime": regime if regime in (TRENDING, CONSOLIDATING) else None,
                                         "strategies": primary, "note": note},
            "by_underlying": {s: {k: r.get(k) for k in ("status", "market_prediction", "market_factors",
                                                       "market_analysis")} for s, r in per.items()},
            "other_strategies": recs["other"], "not_evaluated": recs["not_evaluated"],
            "validation": self.validation_status(symbol),
            "config": cfg.as_dict(),
            "disclaimer": "Probabilities are empirical frequencies from past sessions, not guarantees. "
                          "Historical strategy results do not guarantee future results.",
        })

    # ---- validation ----------------------------------------------------------------------------------
    def _rows(self, symbol: str, cfg: RegimeConfig) -> pd.DataFrame:
        cal, events = self.sessions(), self.events()
        target = cal.target(self.clock())
        tab = self.table(symbol, target, cfg)
        if tab.empty:
            return pd.DataFrame(columns=["day", "y", "pattern", "weekday", "expiry", "event", "prev_range", "range_atr"])
        return build_rows(tab, cal.between(tab.index[0], target), self.expiry(symbol), events, cfg)

    def backtest(self, symbol: str, with_sensitivity: bool = False) -> dict:
        symbol = symbol.upper()
        if symbol not in MARKET_SYMBOLS:
            raise ValueError(f"symbol must be one of {', '.join(MARKET_SYMBOLS)}")
        cfg = self.cfg
        rows = self._rows(symbol, cfg)
        out = {"symbol": symbol, "model_version": MODEL_VERSION, "config": cfg.as_dict(), "run_at": now_iso(),
               "sessions": int(len(rows)), "in_sample": in_sample(rows), "walk_forward": walk_forward(rows, cfg)}
        if with_sensitivity:
            out["sensitivity"] = sensitivity(lambda c: self._rows(symbol, c), cfg)
        wf = out["walk_forward"]
        self.research.db.set_kv(f"regime_backtest:{symbol}", clean({
            "run_at": out["run_at"], "config_hash": _hash(cfg.as_dict()), "predictions": wf.get("predictions", 0),
            "brier_skill": wf.get("brier_skill"), "accuracy_acted": wf.get("accuracy_acted"),
            "coverage": wf.get("coverage"), "first_day": wf.get("first_day"), "last_day": wf.get("last_day")}))
        return clean(out)

    def validation_status(self, symbol: str) -> dict:
        s = self.research.db.get_kv(f"regime_backtest:{symbol}")
        if not s:
            return {"validated": False, "note": "No walk-forward backtest has been run on this data yet; "
                                                "probabilities are not yet checked for calibration."}
        current = s.get("config_hash") == _hash(self.cfg.as_dict())
        skill = s.get("brier_skill")
        return {**s, "validated": bool(current and skill is not None), "config_current": current,
                "beats_base_rate": skill is not None and skill > 0,
                "note": ("Settings changed since the last backtest; re-run it." if not current else
                         "Out-of-sample Brier skill vs the base rate: "
                         + (f"{skill:+.3f}" if skill is not None else "n/a")
                         + (" (no better than the base rate)" if skill is not None and skill <= 0 else ""))}


def _pct(x):
    return None if x is None else round(100 * float(x), 1)


def _hash(d: dict) -> str:
    return hashlib.sha256(json.dumps(d, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _session(day: str, row: dict | None) -> dict:
    if row is None:
        return {"date": day, "classification": "MISSING"}
    keys = ("classification", "subtype", "direction", "open", "high", "low", "close", "range", "body",
            "body_ratio", "close_location", "range_atr", "body_atr", "gap", "gap_pct", "consistent_with_prev_close",
            "reason")
    return {"date": day, **{k: row.get(k) for k in keys}}
