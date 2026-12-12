"""Admin routes for the selector (/api/admin/selector/*). Read access for admins; running, calibrating and
approving a risk policy are master-only. Nothing here publishes to participants."""

from __future__ import annotations

from fastapi import Body, Depends, HTTPException

from ..research.service import clean
from .service import SelectorService

PREFIX = "/api/admin/selector"


def register(app, selector: SelectorService, require_admin, require_master) -> None:
    admin = [Depends(require_admin)]

    @app.get(f"{PREFIX}/status", dependencies=admin)
    def status():
        return clean(selector.status())

    @app.get(f"{PREFIX}/decisions", dependencies=admin)
    def decisions(limit: int = 100):
        return {"decisions": selector.history(max(1, min(limit, 500)))}

    @app.get(f"{PREFIX}/decisions/{{did}}", dependencies=admin)
    def decision(did: int):
        d = selector.decision(did)
        if not d:
            raise HTTPException(404, "No such decision")
        return clean(d)

    @app.post(f"{PREFIX}/run")
    def run(body: dict = Body(default={}), principal: dict = Depends(require_master)):
        assessment = body.get("assessment", "premarket")
        if assessment not in ("premarket", "intraday"):
            raise HTTPException(400, "assessment must be premarket or intraday")
        return clean(selector.run(assessment=assessment, save=bool(body.get("save", True))))

    @app.post(f"{PREFIX}/calibrate")
    def calibrate(principal: dict = Depends(require_master)):
        return clean(selector.calibrate(by=str(principal.get("email") or principal.get("id") or "master")))

    @app.post(f"{PREFIX}/policy")
    def approve(body: dict = Body(...), principal: dict = Depends(require_master)):
        try:
            return selector.approve_policy(body, by=str(principal.get("email") or principal.get("id") or "master"))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc))
