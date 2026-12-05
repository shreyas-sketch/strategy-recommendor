"""Assembles selector inputs from the app's data, runs decisions and stores them.

SELECTOR_MODE (environment):
  off     (default) nothing runs automatically; admins can still run a shadow decision by hand.
  shadow  decisions are computed after the daily prepare job and stored; nothing is published.
  live    not authorised yet (OQ-5/6/12): treated exactly like shadow and reported as such.

Decisions are never sent to participants or to WhatsApp by this module.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, time

from ..data.providers import now_ist
from ..research.db import now_iso
from ..research.features import next_session
from . import ENGINE_VERSION, HORIZONS
from .calibration import calibrate
from .core import DecisionInputs, decide
from .explain import explain
from .policy import REQUIRED_FOR_PUBLICATION, RiskPolicy, SelectorConfig
from .registry import build
from .signals import SignalRegistry

log = logging.getLogger(__name__)
MARKET_OPEN = time(9, 15)


def selector_mode() -> str:
    m = os.environ.get("SELECTOR_MODE", "off").strip().lower()
    return m if m in ("off", "shadow", "live") else "off"


class SelectorService:
    def __init__(self, settings, research, calendar=None, clock=now_ist, signals: SignalRegistry | None = None):
        self.settings, self.research, self.calendar, self.clock = settings, research, calendar, clock
        self.signals = signals or SignalRegistry()
        self.db = research.db

    # ---- state --------------------------------------------------------------
    @property
    def mode(self) -> str:
        return selector_mode()

    @property
    def effective_mode(self) -> str:
        return "shadow" if self.mode in ("shadow", "live") else "off"

    def _holidays(self) -> set[str]:
        return set(self.settings.admin.market_holidays or [])

    def _is_session(self, d: date) -> bool:
        return d.weekday() < 5 and d.isoformat() not in self._holidays()

    def target_day(self, now: datetime) -> str:
        today = now.date()
        if self._is_session(today) and now.time() < MARKET_OPEN:
            return today.isoformat()
        return next_session(today.isoformat(), self._holidays())

    def previous_session(self, day: str) -> str:
        d = date.fromisoformat(day)
        from datetime import timedelta
        while True:
            d -= timedelta(days=1)
            if self._is_session(d):
                return d.isoformat()

    def sessions(self, start: str, end: str) -> list[str]:
        from datetime import timedelta
        d, out = date.fromisoformat(start), []
        while d.isoformat() <= end:
            if self._is_session(d):
                out.append(d.isoformat())
            d += timedelta(days=1)
        return out

    def policy(self) -> RiskPolicy:
        row = self.db.one("SELECT * FROM risk_policies WHERE status = 'approved' ORDER BY version DESC LIMIT 1")
        if not row:
            return RiskPolicy()
        return RiskPolicy.from_dict({**json.loads(row["payload"]), "version": row["version"], "status": "approved",
                                     "approved_by": row["approved_by"], "approved_at": row["approved_at"]})

    def candidates(self):
        ver = {r["strategy_key"]: {"status": r["status"], "reason": r["reason"]}
               for r in self.db.all("SELECT * FROM strategy_verification")}
        maps = {r["engine_a_id"]: r["research_id"]
                for r in self.db.all("SELECT * FROM strategy_mapping_reviews WHERE status = 'approved'")}
        return build(self.settings.strategies, self.db.list_strategies(active_only=True), ver, maps)

    # ---- inputs -------------------------------------------------------------
    def inputs(self, horizon: str, assessment: str = "premarket", now: datetime | None = None,
               running: frozenset = frozenset()) -> DecisionInputs:
        now = now or self.clock()
        target = self.target_day(now) if assessment == "premarket" else now.date().isoformat()
        data = self.research._data()
        market = {}
        for sym, f in data["features"].items():
            prior = f[f.index < target]
            if prior.empty:
                market[sym] = {"regime": "unknown", "direction": "unknown", "last_session": None}
            else:
                row = prior.iloc[-1]
                market[sym] = {"regime": str(row.get("regime", "unknown")),
                               "direction": str(row.get("direction", "unknown")), "last_session": prior.index[-1]}
        panel = data["panel"]
        first = min([panel["day"].min()] if not panel.empty else [target])
        expiry = {}
        for c in self.candidates():
            for u in c.underlyings:
                if u not in expiry:
                    expiry[u] = self.calendar.info(u, date.fromisoformat(target)) if self.calendar else None
        return DecisionInputs(
            target_day=target, as_of=now, horizon=horizon, assessment=assessment, candidates=self.candidates(),
            panel=panel[["strategy", "day", "ret", "regime"]] if not panel.empty
            else panel.reindex(columns=["strategy", "day", "ret", "regime"]),
            sessions=self.sessions(first, target), market=market,
            expected_last_session=self.previous_session(target), expiry=expiry, signals=self.signals,
            policy=self.policy(), config=SelectorConfig(), running=running,
            time_hhmm=now.strftime("%H:%M") if assessment == "intraday" else None)

    # ---- running ------------------------------------------------------------
    def run(self, assessment: str = "premarket", save: bool = True, now: datetime | None = None) -> dict:
        now = now or self.clock()
        out = {"mode": self.mode, "effective_mode": "shadow", "engine_version": ENGINE_VERSION, "decisions": {}}
        if self.mode == "live":
            out["note"] = "live publication is not authorised (OQ-5, OQ-6, OQ-12); ran in shadow"
        for h in HORIZONS:
            dec = decide(self.inputs(h, assessment, now))
            dec["explanation"] = explain(dec)
            out["decisions"][h] = dec
            if save:
                self.db.write(
                    "INSERT OR IGNORE INTO selector_decisions(decision_hash, created_at, mode, assessment, horizon, "
                    "target_day, cutoff, selected, engine_version, policy_version, payload) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (dec["decision_hash"], now_iso(), "shadow", assessment, h, dec["target_day"], dec["as_of"],
                     dec["selected"], ENGINE_VERSION, dec["policy_version"], json.dumps(dec, default=str)))
        return out

    def run_if_enabled(self) -> dict | None:
        """Called after the daily prepare job. Failures never affect the legacy pick."""
        if self.effective_mode != "shadow":
            return None
        try:
            return self.run()
        except Exception:                                  # pragma: no cover - defensive
            log.exception("shadow selector run failed")
            return None

    def history(self, limit: int = 100) -> list[dict]:
        rows = self.db.all("SELECT id, decision_hash, created_at, mode, assessment, horizon, target_day, selected, "
                           "engine_version, policy_version FROM selector_decisions ORDER BY id DESC LIMIT ?", (limit,))
        return rows

    def decision(self, did: int) -> dict | None:
        row = self.db.one("SELECT * FROM selector_decisions WHERE id = ?", (did,))
        return {**row, "payload": json.loads(row["payload"])} if row else None

    def status(self) -> dict:
        pol = self.policy()
        return {"mode": self.mode, "effective_mode": self.effective_mode, "engine_version": ENGINE_VERSION,
                "candidates": [c.as_dict() for c in self.candidates()], "policy": pol.as_dict(),
                "policy_missing": pol.missing(), "signal_sources": [s.name for s in self.signals.sources],
                "publication": "disabled (shadow only)"}

    # ---- risk policy ----------------------------------------------------------
    def calibrate(self, by: str = "") -> dict:
        data = self.research._data()
        cutoff = self.target_day(self.clock())
        rep = calibrate(data["panel"], cutoff) if not data["panel"].empty else \
            {"status": "insufficient_data", "proposals": []}
        ver = (self.db.one("SELECT MAX(version) AS v FROM risk_policies")["v"] or 0) + 1
        self.db.write("INSERT INTO risk_policies(version, status, created_at, created_by, payload) VALUES (?,?,?,?,?)",
                      (ver, "proposed", now_iso(), by, json.dumps({"calibration": rep}, default=str)))
        return {**rep, "version": ver, "status": "proposed"}

    def approve_policy(self, values: dict, by: str) -> dict:
        """Owner/master approves explicit numerical limits. Every required field must be supplied."""
        pol = RiskPolicy.from_dict({**values, "status": "approved"})
        missing = pol.missing()
        if missing:
            raise ValueError("Missing required limits: " + ", ".join(missing))
        for k in REQUIRED_FOR_PUBLICATION:
            v = getattr(pol, k)
            if isinstance(v, (int, float)) and v < 0:
                raise ValueError(f"{k} must not be negative")
        if not 0 < pol.max_margin_utilisation <= 1:
            raise ValueError("max_margin_utilisation must be a fraction between 0 and 1")
        ver = (self.db.one("SELECT MAX(version) AS v FROM risk_policies")["v"] or 0) + 1
        payload = {k: v for k, v in pol.as_dict().items() if k not in ("version", "status", "approved_by", "approved_at")}
        with self.db._lock:
            self.db.conn.execute("UPDATE risk_policies SET status = 'retired' WHERE status = 'approved'")
            self.db.conn.execute(
                "INSERT INTO risk_policies(version, status, created_at, created_by, approved_at, approved_by, payload) "
                "VALUES (?,?,?,?,?,?,?)", (ver, "approved", now_iso(), by, now_iso(), by, json.dumps(payload)))
            self.db.conn.execute("INSERT INTO audit_log(at, actor, action, entity, before, after, reason) "
                                 "VALUES (?,?,?,?,?,?,?)", (now_iso(), by, "approve_risk_policy", f"risk_policy:{ver}",
                                                            None, json.dumps(payload), "admin approval"))
            self.db.conn.commit()
        return {"version": ver, "status": "approved", **payload}
