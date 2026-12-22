"""Read-only endpoints behind the main app shell (/), shared by participants and admins.

Everything here is computed from data the backend already holds: the daily pick, the regime engine,
imported strategy P&L and real daily candles. Nothing is invented. When a source is missing the
endpoint says so and returns empty data, never placeholder numbers.

GET /api/app/me                         who is signed in (participant or admin) and what they may see
GET /api/app/today                      today's shared strategy pick (same as /api/me/today)
GET /api/app/regime                     today's regime analysis: admins always, participants when enabled
GET /api/app/performance                per-strategy stats from imported P&L: admins always, participants when enabled
GET /api/app/performance/{strategy_id}  one strategy in full: equity curve, months, regimes
GET /api/app/market/{instrument}/candles  real daily OHLC for a configured instrument
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta

from .suitability import redact_stats
from fastapi import Depends, HTTPException, Request

from . import auth
from .data.base import FetchSpec, ProviderError
from .data.providers import now_ist

log = logging.getLogger(__name__)
CANDLE_TTL_S = 600
MAX_EQUITY_POINTS = 400


def _thin(points: list, limit: int = MAX_EQUITY_POINTS) -> list:
    """Downsample a long series for list views, always keeping the last point."""
    if len(points) <= limit:
        return points
    step = len(points) / limit
    out = [points[int(i * step)] for i in range(limit)]
    if out[-1] != points[-1]:
        out[-1] = points[-1]
    return out


def register(app, *, settings, store, service, research, regime, current_user, admin_principal, shared_today) -> dict:
    candle_cache: dict[tuple, tuple[float, dict]] = {}

    def current_viewer(request: Request) -> dict:
        """A signed-in participant or admin. Admin rights still come only from the admin session."""
        admin = admin_principal(request)
        token = request.cookies.get(auth.SESSION_COOKIE)
        user = store.session_user(token) if token else None
        if user is None and admin is None:
            raise HTTPException(401, "Please sign in")
        return {"user": user, "admin": admin}

    def can_see_regime(v: dict) -> bool:
        return v["admin"] is not None or settings.admin.regime_panel_for_participants

    def can_see_performance(v: dict) -> bool:
        return v["admin"] is not None or settings.admin.performance_for_participants

    @app.get("/api/app/me")
    def app_me(v: dict = Depends(current_viewer)):
        user, admin = v["user"], v["admin"]
        out = {"is_admin": admin is not None, "admin_role": admin["role"] if admin else None,
               "can_see_regime": can_see_regime(v), "can_see_performance": can_see_performance(v),
               "notifications_live": settings.admin.notify_enabled, "notify_time": settings.admin.notify_time}
        if user:
            out.update(kind="user", id=user["id"], name=user["name"], first_name=user["first_name"],
                       last_name=user["last_name"], email=user["email"],
                       phone=auth.mask_phone(user["phone"]) if user["phone"] else None,
                       phone_verified=bool(user["phone_verified"]), status=user["status"], theme=user["theme"],
                       has_password=bool(user["password_hash"]), created=user["created"],
                       last_login=user["last_login"], notify_opt_in=bool(user["notify_opt_in"]))
        else:
            row = store.get_admin(admin["id"]) if admin["id"] is not None else None
            name = (row["name"] if row else "") or admin["name"] or "Admin"
            first, _, last = name.partition(" ")
            out.update(kind="admin", id=None, name=name, first_name=first, last_name=last.strip(),
                       email=row["email"] if row else None,
                       phone=auth.mask_phone(row["phone"]) if row and row["phone"] else None,
                       phone_verified=None, status="active" if not row or row["active"] else "inactive",
                       theme=row["theme"] if row else "system", has_password=bool(row and row["password_hash"]),
                       created=row["created"] if row else None, last_login=row["last_login"] if row else None,
                       notify_opt_in=None)
        return out

    @app.get("/api/app/today")
    def app_today(v: dict = Depends(current_viewer)):
        out = shared_today()
        return out if can_see_performance(v) else redact_stats(out)

    @app.get("/api/app/regime")
    def app_regime(symbol: str | None = None, v: dict = Depends(current_viewer)):
        if not can_see_regime(v):
            raise HTTPException(404, "The market-regime panel is not enabled")
        try:
            out = regime.today(symbol)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if v["admin"] is None:
            out.pop("config", None)
        return out

    def _performance(start: str | None, end: str | None) -> dict:
        try:
            return research.performance(start, end)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.get("/api/app/performance")
    def app_performance(start: str | None = None, end: str | None = None, v: dict = Depends(current_viewer)):
        if not can_see_performance(v):
            raise HTTPException(404, "Strategy performance is not enabled for participants")
        rep = _performance(start, end)
        links = {r["id"]: r.get("config_strategy_id") or None for r in research.strategies_view()}
        out = []
        for s in rep.get("strategies", []):
            item = {k: s.get(k) for k in ("id", "name", "underlying", "margin", "first_day", "last_day", "stats")}
            item["config_strategy_id"] = links.get(s["id"])   # links imported P&L to a selector strategy
            item["equity"] = _thin(s.get("equity") or [], 120)
            item["by_regime"] = s.get("by_regime") or []
            out.append(item)
        return {"strategies": out, "message": rep.get("message")}

    @app.get("/api/app/performance/{strategy_id}")
    def app_performance_one(strategy_id: str, start: str | None = None, end: str | None = None,
                            v: dict = Depends(current_viewer)):
        if not can_see_performance(v):
            raise HTTPException(404, "Strategy performance is not enabled for participants")
        for s in _performance(start, end).get("strategies", []):
            if s["id"] == strategy_id:
                return {**s, "equity": _thin(s.get("equity") or [])}
        raise HTTPException(404, "Unknown strategy")

    def _imported_daily(symbol: str, days: int) -> list:
        rows = research.db.all(
            "SELECT day, open, high, low, close FROM market_bars WHERE symbol = ? AND interval = '1d'"
            " ORDER BY day DESC LIMIT ?", (symbol, days))
        if rows:
            return [[r["day"], r["open"], r["high"], r["low"], r["close"]] for r in reversed(rows)]
        last = research.db.all("SELECT DISTINCT day FROM market_bars WHERE symbol = ? AND interval = '1m'"
                               " ORDER BY day DESC LIMIT ?", (symbol, days))
        if not last:
            return []
        bars = research.db.all("SELECT day, open, high, low, close FROM market_bars WHERE symbol = ? AND interval = '1m'"
                               " AND day >= ? ORDER BY ts", (symbol, last[-1]["day"]))
        out: dict[str, list] = {}
        for b in bars:   # minute bars -> one daily candle per session
            c = out.get(b["day"])
            if c is None:
                out[b["day"]] = [b["day"], b["open"], b["high"], b["low"], b["close"]]
            else:
                c[2], c[3], c[4] = max(c[2], b["high"]), min(c[3], b["low"]), b["close"]
        return list(out.values())

    @app.get("/api/app/market/{instrument}/candles")
    def app_candles(instrument: str, days: int = 90, v: dict = Depends(current_viewer)):
        inst = next((i for i in settings.instruments if i["key"] == instrument), None)
        if inst is None:
            raise HTTPException(404, "Unknown instrument")
        days = max(20, min(int(days), 365))
        key = (instrument, days)
        hit = candle_cache.get(key)
        if hit and time.time() - hit[0] < CANDLE_TTL_S:
            return hit[1]
        out = {"instrument": instrument, "label": inst.get("label", instrument), "candles": [], "source": None}
        try:
            end = now_ist()
            df, provider = service.router.fetch(inst, FetchSpec("1d", end - timedelta(days=int(days * 1.5) + 7), end),
                                                settings.admin.provider_order)
            df = df.tail(days)
            out["candles"] = [[ts.strftime("%Y-%m-%d"), round(float(r.open), 2), round(float(r.high), 2),
                               round(float(r.low), 2), round(float(r.close), 2)] for ts, r in df.iterrows()]
            out["source"] = provider
        except Exception as exc:   # ProviderError or a provider bug: fall back to imported research bars
            log.warning("live candles unavailable for %s: %s", instrument, exc)
        if not out["candles"]:
            out["candles"] = _imported_daily(instrument, days)
            out["source"] = "imported" if out["candles"] else None
        if not out["candles"]:
            out["message"] = "No market data is available for this instrument yet."
        candle_cache[key] = (time.time(), out)
        return out

    return {"current_viewer": current_viewer}
