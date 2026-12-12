"""Minimal, explicit SQLite migration runner (ADR-005).

* Numbered migrations, recorded in a `schema_version` table, each applied once in one transaction.
* Before applying anything to an on-disk database a consistent copy is taken with SQLite's backup
  API (`<db>.bak-<migration>-<utc timestamp>`).
* `dry_run=True` applies the pending migrations to a temporary copy and reports what they did
  without touching the real file.
* Migrations must be additive or audited data corrections. Nothing here drops tables or columns.

Command line (dry run against a copy, then apply):
    python -m app.migrations research data/research/research.db --dry-run
    python -m app.migrations research data/research/research.db
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_version (
    id TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '{}'
)"""


@dataclass(frozen=True)
class Migration:
    id: str                                         # sortable, e.g. "R001"
    description: str
    apply: Callable[[sqlite3.Connection], dict]     # returns a JSON-able report; must not commit


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def applied(conn: sqlite3.Connection) -> set[str]:
    conn.execute(VERSION_TABLE)
    return {r[0] for r in conn.execute("SELECT id FROM schema_version")}


def pending(conn: sqlite3.Connection, migrations: list[Migration]) -> list[Migration]:
    done = applied(conn)
    return [m for m in sorted(migrations, key=lambda m: m.id) if m.id not in done]


def backup(conn: sqlite3.Connection, db_path: Path, tag: str) -> Path:
    dest = db_path.with_name(f"{db_path.name}.bak-{tag}-{_utc()}")
    with sqlite3.connect(dest) as out:
        conn.backup(out)
    return dest


def _has_data(conn: sqlite3.Connection) -> bool:
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                         "AND name NOT LIKE 'sqlite_%' AND name != 'schema_version'")]
    return any(conn.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() for t in tables)


def run(conn: sqlite3.Connection, migrations: list[Migration], db_path: Path | None = None,
        dry_run: bool = False) -> dict:
    """Apply pending migrations. Returns {"applied": [...], "backup": path|None, "dry_run": bool}."""
    todo = pending(conn, migrations)
    report: dict = {"dry_run": dry_run, "applied": [], "backup": None}
    if not todo:
        return report
    if dry_run:
        with tempfile.TemporaryDirectory() as tmp:
            copy = sqlite3.connect(Path(tmp) / "dry.db")
            conn.backup(copy)
            report["applied"] = _apply_all(copy, todo)
            copy.close()
        return report
    if db_path is not None and _has_data(conn):
        report["backup"] = str(backup(conn, Path(db_path), todo[0].id))
    report["applied"] = _apply_all(conn, todo)
    return report


def _apply_all(conn: sqlite3.Connection, todo: list[Migration]) -> list[dict]:
    out = []
    conn.execute(VERSION_TABLE)
    if conn.in_transaction:
        conn.commit()
    for m in todo:
        try:
            conn.execute("BEGIN")
            details = m.apply(conn) or {}
            conn.execute("INSERT INTO schema_version(id, description, applied_at, details) VALUES (?,?,?,?)",
                         (m.id, m.description, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          json.dumps(details, default=str)))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        out.append({"id": m.id, "description": m.description, **({"details": details} if details else {})})
    return out


def main(argv: list[str]) -> int:  # pragma: no cover - thin CLI
    if len(argv) < 2 or argv[0] not in ("research",):
        print(__doc__)
        return 2
    from .research.migrations import MIGRATIONS
    path = Path(argv[1])
    conn = sqlite3.connect(path, isolation_level=None)
    print(json.dumps(run(conn, MIGRATIONS, path, dry_run="--dry-run" in argv), indent=1))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
