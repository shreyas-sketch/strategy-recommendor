import sqlite3

import pytest

from app.migrations import Migration, run
from app.research.db import ResearchDB
from app.research.migrations import MIGRATIONS


def _legacy_db(root):
    """A research.db as the previous release created it: ATM Roll seeded as SENSEX, with P&L rows."""
    db = ResearchDB(root)
    db.conn.execute("DELETE FROM schema_version WHERE id = 'R002'")   # as before R002 shipped
    db.conn.commit()
    db.upsert_strategy({"id": "atm_roll_aggressive_diversified", "name": "ATM Roll", "underlying": "SENSEX",
                        "margin": 600000, "cost_per_active_day": 78.7, "tradetron_id": "8147425",
                        "config_strategy_id": "atm_roll_aggressive_diversified_kapoor", "notes": "old"})
    db.upsert_strategy({"id": "other", "name": "Other", "underlying": "SENSEX", "margin": 1, "tradetron_id": "1"})
    db.upsert_strategy_days("atm_roll_aggressive_diversified", [("2026-10-01", 100.0, None, 1)], None)
    db.conn.close()
    return root


def test_fresh_db_has_selector_tables_and_versions(tmp_path):
    db = ResearchDB(tmp_path)
    tables = {r["name"] for r in db.all("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"selector_decisions", "risk_policies", "audit_log", "strategy_verification"} <= tables
    assert {r["id"] for r in db.all("SELECT id FROM schema_version")} == {"R001", "R002"}
    assert db.migration_report["backup"] is None                  # empty DB: nothing to back up
    assert ResearchDB(tmp_path).migration_report["applied"] == []  # idempotent


def test_r002_corrects_only_deployment_8147425_with_audit_and_backup(tmp_path):
    root = _legacy_db(tmp_path)
    conn = sqlite3.connect(root / "research.db")
    dry = run(conn, MIGRATIONS, root / "research.db", dry_run=True)
    assert [m["id"] for m in dry["applied"]] == ["R002"]
    assert conn.execute("SELECT underlying FROM strategies WHERE id='atm_roll_aggressive_diversified'").fetchone()[0] == "SENSEX"
    conn.close()

    db = ResearchDB(root)
    rep = db.migration_report
    assert rep["backup"] and (root / rep["backup"].split("/")[-1]).exists()
    assert db.get_strategy("atm_roll_aggressive_diversified")["underlying"] == "NIFTY50"
    assert db.get_strategy("other")["underlying"] == "SENSEX"                     # untouched
    assert db.one("SELECT gross_pnl FROM strategy_days")["gross_pnl"] == 100.0     # P&L untouched
    log = db.all("SELECT * FROM audit_log")
    assert len(log) == 1 and '"SENSEX"' in log[0]["before"] and "OQ-3" in log[0]["reason"]
    m = db.one("SELECT * FROM strategy_mapping_reviews")
    assert m["status"] == "pending" and m["engine_a_id"] == "atm_roll_aggressive_diversified_kapoor"


def test_failed_migration_rolls_back(tmp_path):
    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE t (a)")
    conn.commit()

    def bad(c):
        c.execute("INSERT INTO t VALUES (1)")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run(conn, [Migration("X001", "bad", bad)], tmp_path / "x.db")
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 0


def test_seed_file_has_corrected_underlying():
    import yaml
    from pathlib import Path
    seeds = yaml.safe_load((Path(__file__).parent.parent / "config" / "research_strategies.yaml").read_text())
    atm = next(s for s in seeds if s["tradetron_id"] == "8147425")
    assert atm["underlying"] == "NIFTY50"
