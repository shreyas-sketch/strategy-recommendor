"""Migrations for research.db. Additive tables and audited data corrections only."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from ..migrations import Migration

ODR = "Owner Confirmation Register, 2026-12-05"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def audit(conn: sqlite3.Connection, actor: str, action: str, entity: str, before, after, reason: str) -> None:
    conn.execute("INSERT INTO audit_log(at, actor, action, entity, before, after, reason) VALUES (?,?,?,?,?,?,?)",
                 (_now(), actor, action, entity, json.dumps(before, default=str), json.dumps(after, default=str),
                  reason))


R001_SQL = """
    CREATE TABLE IF NOT EXISTS audit_log (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        actor TEXT NOT NULL,
        action TEXT NOT NULL,
        entity TEXT NOT NULL,
        before TEXT,
        after TEXT,
        reason TEXT NOT NULL DEFAULT ''
    );
    -- Verification state per candidate, kept separately from the editable strategies table.
    CREATE TABLE IF NOT EXISTS strategy_verification (
        strategy_key TEXT PRIMARY KEY,          -- 'engine_a:<id>' or 'research:<id>'
        status TEXT NOT NULL,                   -- pending_verification | verified | blocked
        reason TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        updated_by TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS strategy_mapping_reviews (
        research_id TEXT NOT NULL,
        engine_a_id TEXT NOT NULL,
        status TEXT NOT NULL,                   -- pending | approved | rejected
        evidence TEXT NOT NULL DEFAULT '',
        reviewer TEXT NOT NULL DEFAULT '',
        reviewed_at TEXT,
        PRIMARY KEY (research_id, engine_a_id)
    );
    CREATE TABLE IF NOT EXISTS risk_policies (
        version INTEGER PRIMARY KEY,
        status TEXT NOT NULL,                   -- proposed | approved | retired
        created_at TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT '',
        approved_at TEXT,
        approved_by TEXT,
        payload TEXT NOT NULL
    );
    -- Immutable selector decisions (shadow or live). Never updated except `outcome` once known.
    CREATE TABLE IF NOT EXISTS selector_decisions (
        id INTEGER PRIMARY KEY,
        decision_hash TEXT NOT NULL,
        created_at TEXT NOT NULL,
        mode TEXT NOT NULL,                     -- shadow | live
        assessment TEXT NOT NULL,               -- premarket | intraday
        horizon TEXT NOT NULL,                  -- 1d | 1w | 1m
        target_day TEXT NOT NULL,
        cutoff TEXT NOT NULL,                   -- latest information time used
        selected TEXT,                          -- strategy key, NULL = NO_TRADE
        engine_version TEXT NOT NULL,
        policy_version INTEGER,
        payload TEXT NOT NULL,
        outcome TEXT,
        UNIQUE (target_day, horizon, assessment, mode, decision_hash)
    );
    CREATE INDEX IF NOT EXISTS selector_decisions_day ON selector_decisions(target_day, horizon);
"""


def r001_selector_tables(conn: sqlite3.Connection) -> dict:
    # Statement by statement: executescript() would commit and break the migration's transaction.
    for stmt in (x.strip() for x in R001_SQL.split(";")):
        if stmt:
            conn.execute(stmt)
    return {"tables": ["audit_log", "strategy_verification", "strategy_mapping_reviews", "risk_policies",
                       "selector_decisions"]}


def r002_atm_roll_underlying(conn: sqlite3.Connection) -> dict:
    """OQ-3: Tradetron deployment 8147425 trades NIFTY 50 (owner-confirmed). Only this deployment's
    metadata is corrected; P&L rows and other ATM Roll versions are untouched, and the cross-catalog
    mapping stays pending."""
    changed = []
    for row in conn.execute("SELECT id, underlying, notes FROM strategies WHERE tradetron_id = '8147425'").fetchall():
        sid, before, notes = row[0], row[1], row[2]
        if before == "NIFTY50":
            continue
        conn.execute("UPDATE strategies SET underlying = 'NIFTY50' WHERE id = ?", (sid,))
        audit(conn, "migration:R002", "correct_underlying", f"research:{sid}",
              {"underlying": before, "notes": notes}, {"underlying": "NIFTY50"},
              f"OQ-3 deployment 8147425 trades NIFTY 50 ({ODR})")
        changed.append({"id": sid, "from": before, "to": "NIFTY50"})
    conn.execute("""INSERT OR IGNORE INTO strategy_mapping_reviews(research_id, engine_a_id, status, evidence)
                    SELECT id, config_strategy_id, 'pending',
                           'config_strategy_id in seed; version, effective date and P&L attribution unverified (OQ-3)'
                    FROM strategies WHERE config_strategy_id != ''""")
    return {"changed": changed}


MIGRATIONS = [
    Migration("R001", "selector, audit, verification, mapping-review and risk-policy tables", r001_selector_tables),
    Migration("R002", "OQ-3: deployment 8147425 underlying is NIFTY50", r002_atm_roll_underlying),
]
