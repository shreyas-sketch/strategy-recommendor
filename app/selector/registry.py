"""Unified candidate registry: Engine A catalog strategies and the independent research strategies.

Nothing is inferred from strategy names. A research strategy is linked to an Engine A strategy only
through an approved row in `strategy_mapping_reviews`; ATM Roll's link is pending (OQ-3), so the two
catalogs stay separate candidates and their evidence is never double-counted.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .signals import runtime_keys

UNDERLYING_ALIASES = {"NIFTY": "NIFTY50", "NIFTY50": "NIFTY50", "BANKNIFTY": "BANKNIFTY", "SENSEX": "SENSEX"}


@dataclass(frozen=True)
class Candidate:
    key: str                              # "engine_a:<id>" | "research:<id>"
    source: str                           # engine_a | research
    id: str
    name: str
    underlyings: tuple[str, ...]
    verification: str = "pending_verification"     # pending_verification | verified | blocked
    verification_reason: str = "original export not owner-approved (OQ-1)"
    evidence_id: str | None = None        # research strategy id whose P&L is this candidate's evidence
    active_days: str = "any"              # any | expiry_day | expiry_and_day_before | unknown
    runtime_keys: tuple[str, ...] = ()
    deployment_id: str | None = None
    entry_window: tuple[str, str] | None = None   # "HH:MM" IST; None = not captured (OQ-1)
    notes: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict:
        return {"key": self.key, "source": self.source, "id": self.id, "name": self.name,
                "underlyings": list(self.underlyings), "verification": self.verification,
                "verification_reason": self.verification_reason, "evidence_id": self.evidence_id,
                "active_days": self.active_days, "runtime_keys": list(self.runtime_keys),
                "deployment_id": self.deployment_id, "entry_window": self.entry_window, "notes": list(self.notes)}


def build(engine_a: dict, research: list[dict], verification: dict[str, dict] | None = None,
          approved_mappings: dict[str, str] | None = None) -> list[Candidate]:
    """engine_a: {id: config.Strategy}; research: rows of the research `strategies` table.
    verification: {key: {"status", "reason"}} from strategy_verification.
    approved_mappings: {engine_a_id: research_id} for APPROVED mapping reviews only."""
    verification = verification or {}
    approved_mappings = approved_mappings or {}
    out: list[Candidate] = []
    mapped_research = set(approved_mappings.values())
    for sid in sorted(engine_a):
        s = engine_a[sid]
        key = f"engine_a:{sid}"
        v = verification.get(key, {})
        if not (s.source or {}).get("sha256"):
            # Hand-written or example strategy without an imported original export.
            v = v or {"status": "blocked", "reason": "no original Tradetron export recorded"}
        out.append(Candidate(
            key=key, source="engine_a", id=sid, name=s.name,
            underlyings=tuple(UNDERLYING_ALIASES.get(u, u) for u in (s.underlyings or [])),
            verification=v.get("status", "pending_verification"),
            verification_reason=v.get("reason", "original export not owner-approved (OQ-1)"),
            evidence_id=approved_mappings.get(sid), active_days=s.active_days or "any",
            runtime_keys=tuple(runtime_keys(s.logic)),
        ))
    for r in sorted(research, key=lambda r: r["id"]):
        if r["id"] in mapped_research:
            continue        # its evidence is carried by the mapped Engine A candidate; never counted twice
        key = f"research:{r['id']}"
        v = verification.get(key, {})
        out.append(Candidate(
            key=key, source="research", id=r["id"], name=r["name"],
            underlyings=(UNDERLYING_ALIASES.get(r["underlying"], r["underlying"]),),
            verification=v.get("status", "pending_verification"),
            verification_reason=v.get("reason", "strategy definition not supplied (OQ-1)"),
            evidence_id=r["id"], active_days="unknown",
            deployment_id=r.get("tradetron_id") or None,
            notes=(("Engine A link pending review: " + r["config_strategy_id"],) if r.get("config_strategy_id") else ()),
        ))
    return out
