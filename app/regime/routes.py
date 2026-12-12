"""HTTP routes for the regime engine.

GET  /api/regime/today?symbol=     participants, only when the admin switch regime_panel_for_participants is on
GET  /api/admin/regime/today       admins, always
POST /api/admin/regime/backtest    admins: walk-forward validation on the imported market data
"""

from __future__ import annotations

from fastapi import Body, Depends, HTTPException

from .service import RegimeService


def register(app, regime: RegimeService, current_user, require_admin) -> None:
    def _today(symbol: str | None):
        try:
            return regime.today(symbol)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    @app.get("/api/regime/today")
    def participant_today(symbol: str | None = None, user: dict = Depends(current_user)):
        if not regime.settings.admin.regime_panel_for_participants:
            raise HTTPException(404, "The market-regime panel is not enabled")
        out = _today(symbol)
        out.pop("config", None)
        return out

    @app.get("/api/admin/regime/today", dependencies=[Depends(require_admin)])
    def admin_today(symbol: str | None = None):
        return _today(symbol)

    @app.post("/api/admin/regime/backtest", dependencies=[Depends(require_admin)])
    def backtest(body: dict = Body(default={})):
        try:
            return regime.backtest(str(body.get("symbol") or "NIFTY50"), bool(body.get("sensitivity", False)))
        except ValueError as exc:
            raise HTTPException(422, str(exc))
