"""SQLite storage: usage/cost, caches, participants, sessions, notifications, job locks.

Data-isolation rule: every participant-data method takes the user_id resolved from the
server-side session. No method looks up personal data by anything the client sends.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, month TEXT NOT NULL, model TEXT NOT NULL, served_model TEXT,
    instrument TEXT, horizon TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cache_write_tokens INTEGER, cache_read_tokens INTEGER,
    cost_usd REAL NOT NULL, request_id TEXT
);
CREATE INDEX IF NOT EXISTS usage_month ON usage(month);
CREATE TABLE IF NOT EXISTS rec_cache (key TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    phone TEXT UNIQUE,                 -- WhatsApp / phone+password login (optional)
    email TEXT UNIQUE,                 -- pre-approved Google sign-in (optional)
    password_hash TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    notify_opt_in INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL,
    last_login TEXT
);
CREATE TABLE IF NOT EXISTS login_codes (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    code_hash TEXT NOT NULL,
    expires REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    password_hash TEXT,
    role TEXT NOT NULL CHECK (role IN ('master', 'admin')),
    active INTEGER NOT NULL DEFAULT 1,
    created TEXT NOT NULL,
    last_login TEXT
);
CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    admin_id INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_invites (
    token_hash TEXT PRIMARY KEY,
    admin_id INTEGER NOT NULL REFERENCES admins(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quotas (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day, kind)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL, status TEXT NOT NULL, detail TEXT, ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS notifications_day ON notifications(day, user_id);
CREATE TABLE IF NOT EXISTS phone_otps (
    purpose TEXT NOT NULL,             -- register | reset | verify:<user_id>
    phone TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    expires REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    verified INTEGER NOT NULL DEFAULT 0,   -- 1 once the code was entered: code_hash then holds a ticket hash
    PRIMARY KEY (purpose, phone)
);
CREATE TABLE IF NOT EXISTS admin_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    admin_id INTEGER,                  -- NULL when the ADMIN_TOKEN was used
    admin_email TEXT NOT NULL,
    action TEXT NOT NULL,
    target_user_id INTEGER,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS admin_audit_user ON admin_audit(target_user_id);
CREATE TABLE IF NOT EXISTS job_runs (
    kind TEXT NOT NULL, day TEXT NOT NULL, started TEXT NOT NULL, finished TEXT, summary TEXT,
    PRIMARY KEY (kind, day)
);
"""


USER_STATUSES = ("active", "pending", "inactive", "suspended")
THEMES = ("light", "dark", "system")


def token_hash(token: str) -> str:
    """Sessions and invites are stored hashed, so a leaked DB file does not leak live logins."""
    return hashlib.sha256(token.encode()).hexdigest()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self._conn = sqlite3.connect(str(path), check_same_thread=False, timeout=15)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=15000")
            self._conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        self._migrate_legacy()
        self._migrate_accounts()

    # Columns added for self-registration, account status and theme preference. ADD COLUMN only:
    # existing rows are kept and back-filled, nothing is dropped.
    USER_COLUMNS = {
        "first_name": "TEXT NOT NULL DEFAULT ''",
        "last_name": "TEXT NOT NULL DEFAULT ''",
        "phone_verified": "INTEGER NOT NULL DEFAULT 0",
        "status": "TEXT NOT NULL DEFAULT 'active'",     # active | pending | inactive | suspended
        "theme": "TEXT NOT NULL DEFAULT 'system'",      # light | dark | system
        "updated": "TEXT",
        "registered_via": "TEXT NOT NULL DEFAULT 'admin'",   # admin | self
    }

    def _migrate_accounts(self) -> None:
        have = {r["name"] for r in self._conn.execute("PRAGMA table_info(users)")}
        added = [c for c in self.USER_COLUMNS if c not in have]
        for col in added:
            self._conn.execute(f"ALTER TABLE users ADD COLUMN {col} {self.USER_COLUMNS[col]}")
        if "status" in added:
            self._conn.execute("UPDATE users SET status = CASE WHEN active = 1 THEN 'active' ELSE 'inactive' END")
        if "first_name" in added:
            for row in self._conn.execute("SELECT id, name FROM users").fetchall():
                first, _, last = (row["name"] or "").strip().partition(" ")
                self._conn.execute("UPDATE users SET first_name = ?, last_name = ? WHERE id = ?",
                                   (first, last.strip(), row["id"]))
        admin_cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(admins)")}
        if "theme" not in admin_cols:
            self._conn.execute("ALTER TABLE admins ADD COLUMN theme TEXT NOT NULL DEFAULT 'system'")
        if "phone" not in admin_cols:
            self._conn.execute("ALTER TABLE admins ADD COLUMN phone TEXT")

    def _migrate_legacy(self) -> None:
        """Bring databases created by earlier versions up to the current users schema."""
        # Recommendations are market-only now: earlier versions stored per-user portfolios and
        # trading profiles. Delete that personal data rather than keep it around unused.
        self._conn.execute("DROP TABLE IF EXISTS portfolios")
        self._conn.execute("DROP TABLE IF EXISTS daily_recs")
        info = {r["name"]: r for r in self._conn.execute("PRAGMA table_info(users)")}
        if "profile" in info:
            try:
                self._conn.execute("ALTER TABLE users DROP COLUMN profile")
            except sqlite3.OperationalError:     # SQLite < 3.35
                self._conn.execute("UPDATE users SET profile = NULL")
        if "email" in info and not info["phone"]["notnull"]:
            return
        # Phone became optional and email was added: SQLite needs a table rebuild for that.
        self._conn.execute("PRAGMA foreign_keys=OFF")
        self._conn.executescript("""
            CREATE TABLE users_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT UNIQUE, email TEXT UNIQUE,
                password_hash TEXT, active INTEGER NOT NULL DEFAULT 1, notify_opt_in INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL, last_login TEXT);
            INSERT INTO users_new (id, name, phone, password_hash, active, notify_opt_in, created, last_login)
                SELECT id, name, phone, password_hash, active, notify_opt_in, created, last_login FROM users;
            DROP TABLE users;
            ALTER TABLE users_new RENAME TO users;
        """)
        self._conn.execute("PRAGMA foreign_keys=ON")

    def _all(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args)]

    def _one(self, sql: str, args=()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
            return dict(row) if row else None

    def _write(self, sql: str, args=()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, args)

    # ---- usage ----------------------------------------------------------
    @staticmethod
    def _month(now: datetime | None = None) -> str:
        return (now or datetime.now(timezone.utc)).strftime("%Y-%m")

    def record_usage(self, *, model: str, served_model: str, instrument: str, horizon: str,
                     input_tokens: int, output_tokens: int, cache_write_tokens: int,
                     cache_read_tokens: int, cost_usd: float, request_id: str | None) -> None:
        now = datetime.now(timezone.utc)
        self._write(
            "INSERT INTO usage (ts, month, model, served_model, instrument, horizon, input_tokens,"
            " output_tokens, cache_write_tokens, cache_read_tokens, cost_usd, request_id)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (now.isoformat(), self._month(now), model, served_model, instrument, horizon,
             input_tokens, output_tokens, cache_write_tokens, cache_read_tokens, cost_usd, request_id))

    def month_spend(self, month: str | None = None) -> float:
        row = self._one("SELECT COALESCE(SUM(cost_usd), 0) AS s FROM usage WHERE month = ?",
                        (month or self._month(),))
        return float(row["s"])

    def usage_summary(self, month: str | None = None, recent: int = 25) -> dict:
        month = month or self._month()
        by_model = self._all(
            "SELECT model, COUNT(*) AS calls, SUM(input_tokens) AS input_tokens,"
            " SUM(output_tokens) AS output_tokens, SUM(cache_read_tokens) AS cache_read_tokens,"
            " ROUND(SUM(cost_usd), 4) AS cost_usd FROM usage WHERE month = ? GROUP BY model", (month,))
        recent_rows = self._all(
            "SELECT ts, model, served_model, instrument, horizon, input_tokens, output_tokens,"
            " ROUND(cost_usd, 5) AS cost_usd FROM usage ORDER BY id DESC LIMIT ?", (recent,))
        return {"month": month, "total_usd": round(self.month_spend(month), 4),
                "by_model": by_model, "recent": recent_rows}

    # ---- market recommendation cache (not personal data) ------------------
    def cache_get(self, key: str, max_age_s: float, now: float) -> dict | None:
        row = self._one("SELECT created, payload FROM rec_cache WHERE key = ?", (key,))
        if row and now - row["created"] <= max_age_s:
            return json.loads(row["payload"])
        return None

    def cache_put(self, key: str, payload: dict, now: float) -> None:
        with self._lock, self._conn:
            self._conn.execute("INSERT OR REPLACE INTO rec_cache (key, created, payload) VALUES (?,?,?)",
                               (key, now, json.dumps(payload)))
            self._conn.execute("DELETE FROM rec_cache WHERE created < ?", (now - 7 * 86400,))

    def cache_clear(self) -> None:
        self._write("DELETE FROM rec_cache")

    # ---- participants -----------------------------------------------------
    def create_user(self, name: str, phone: str | None, email: str | None = None, *,
                    first_name: str | None = None, last_name: str | None = None,
                    password_hash: str | None = None, phone_verified: bool = False,
                    status: str = "active", registered_via: str = "admin") -> int:
        if not (phone or email):
            raise ValueError("Give a phone number, an email, or both")
        if first_name is None:
            first_name, _, last_name = name.strip().partition(" ")
        last_name = (last_name or "").strip()
        now = _now_iso()
        try:
            cur = self._write(
                "INSERT INTO users (name, phone, email, created, updated, first_name, last_name, password_hash,"
                " phone_verified, status, active, registered_via) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (name, phone, email, now, now, first_name, last_name, password_hash, int(phone_verified),
                 status, int(status == "active"), registered_via))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"A participant with this {'phone' if 'phone' in str(exc) else 'email'} already exists") from exc
        return int(cur.lastrowid)

    def get_user(self, user_id: int) -> dict | None:
        return self._one("SELECT * FROM users WHERE id = ?", (user_id,))

    def get_user_by_phone(self, phone: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE phone = ?", (phone,))

    def get_user_by_email(self, email: str) -> dict | None:
        return self._one("SELECT * FROM users WHERE email = ?", (email,))

    def list_users(self) -> list[dict]:
        return self._all(
            "SELECT u.id, u.name, u.phone, u.email, u.active, u.notify_opt_in, u.created, u.last_login,"
            " u.password_hash IS NOT NULL AS activated,"
            " (SELECT status FROM notifications n WHERE n.user_id = u.id ORDER BY n.id DESC LIMIT 1) AS last_notification"
            " FROM users u ORDER BY u.name")

    def update_user(self, user_id: int, **fields) -> None:
        """Raises ValueError if a new phone/email is already used by someone else."""
        allowed = {"name", "active", "notify_opt_in", "password_hash", "last_login", "email", "phone",
                   "first_name", "last_name", "phone_verified", "status", "theme"}
        cols = {k: v for k, v in fields.items() if k in allowed}
        if not cols:
            return
        # `active` (used by sessions and notifications) and `status` always agree.
        if "status" in cols:
            if cols["status"] not in USER_STATUSES:
                raise ValueError(f"Unknown account status {cols['status']!r}")
            cols["active"] = int(cols["status"] == "active")
        elif "active" in cols:
            cols["status"] = "active" if cols["active"] else "inactive"
        if "first_name" in cols or "last_name" in cols:
            cur = self.get_user(user_id) or {}
            first = cols.get("first_name", cur.get("first_name", ""))
            last = cols.get("last_name", cur.get("last_name", ""))
            cols["name"] = f"{first} {last}".strip()
        elif "name" in cols:
            cols["first_name"], _, last = cols["name"].strip().partition(" ")
            cols["last_name"] = last.strip()
        if set(cols) - {"last_login"}:
            cols["updated"] = _now_iso()
        sets = ", ".join(f"{k} = ?" for k in cols)
        try:
            self._write(f"UPDATE users SET {sets} WHERE id = ?", (*cols.values(), user_id))
        except sqlite3.IntegrityError as exc:
            raise ValueError("That phone number or email is already used by another participant") from exc

    def delete_user(self, user_id: int) -> None:
        # ON DELETE CASCADE removes sessions, invites, login codes, quotas, notifications.
        self._write("DELETE FROM users WHERE id = ?", (user_id,))

    def opted_in_users(self) -> list[dict]:
        return self._all("SELECT * FROM users WHERE active = 1 AND notify_opt_in = 1 AND phone IS NOT NULL ORDER BY id")

    # ---- invites & sessions -----------------------------------------------
    def create_invite(self, user_id: int, token: str, ttl_s: float) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM invites WHERE user_id = ?", (user_id,))
            self._conn.execute("INSERT INTO invites (token_hash, user_id, expires) VALUES (?,?,?)",
                               (token_hash(token), user_id, time.time() + ttl_s))

    def consume_invite(self, token: str) -> int | None:
        h = token_hash(token)
        with self._lock, self._conn:
            row = self._conn.execute("SELECT user_id, expires FROM invites WHERE token_hash = ?", (h,)).fetchone()
            self._conn.execute("DELETE FROM invites WHERE token_hash = ?", (h,))
        if row and row["expires"] >= time.time():
            return int(row["user_id"])
        return None

    def create_session(self, user_id: int, token: str, ttl_s: float) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM sessions WHERE expires < ?", (now,))
            self._conn.execute("INSERT INTO sessions (token_hash, user_id, expires) VALUES (?,?,?)",
                               (token_hash(token), user_id, now + ttl_s))

    def session_user(self, token: str) -> dict | None:
        row = self._one(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.token_hash = ? AND s.expires >= ? AND u.active = 1", (token_hash(token), time.time()))
        return row

    def delete_session(self, token: str) -> None:
        self._write("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def delete_user_sessions(self, user_id: int) -> None:
        self._write("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    # ---- WhatsApp login codes -------------------------------------------------
    def put_login_code(self, user_id: int, code_hash: str, ttl_s: float) -> None:
        self._write("INSERT OR REPLACE INTO login_codes (user_id, code_hash, expires, attempts) VALUES (?,?,?,0)",
                    (user_id, code_hash, time.time() + ttl_s))

    def check_login_code(self, user_id: int, code_hash: str, max_attempts: int) -> bool:
        """Constant-time check; a code works once, expires, and locks after max_attempts wrong tries."""
        import hmac as _hmac
        with self._lock, self._conn:
            row = self._conn.execute("SELECT code_hash, expires, attempts FROM login_codes WHERE user_id = ?",
                                     (user_id,)).fetchone()
            if not row or row["expires"] < time.time() or row["attempts"] >= max_attempts:
                return False
            if _hmac.compare_digest(row["code_hash"], code_hash):
                self._conn.execute("DELETE FROM login_codes WHERE user_id = ?", (user_id,))
                return True
            self._conn.execute("UPDATE login_codes SET attempts = attempts + 1 WHERE user_id = ?", (user_id,))
            return False

    # ---- phone verification codes (registration, password reset, phone change) ------
    def put_phone_otp(self, purpose: str, phone: str, code_hash: str, ttl_s: float) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM phone_otps WHERE expires < ?", (time.time(),))
            self._conn.execute(
                "INSERT OR REPLACE INTO phone_otps (purpose, phone, code_hash, expires, attempts, verified)"
                " VALUES (?,?,?,?,0,0)", (purpose, phone, code_hash, time.time() + ttl_s))

    def check_phone_otp(self, purpose: str, phone: str, code_hash: str, max_attempts: int) -> bool:
        """Constant-time; single use; expires; locks after max_attempts wrong codes."""
        import hmac as _hmac
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT code_hash, expires, attempts FROM phone_otps WHERE purpose = ? AND phone = ? AND verified = 0",
                (purpose, phone)).fetchone()
            if not row or row["expires"] < time.time() or row["attempts"] >= max_attempts:
                return False
            if _hmac.compare_digest(row["code_hash"], code_hash):
                self._conn.execute("DELETE FROM phone_otps WHERE purpose = ? AND phone = ?", (purpose, phone))
                return True
            self._conn.execute("UPDATE phone_otps SET attempts = attempts + 1 WHERE purpose = ? AND phone = ?",
                               (purpose, phone))
            return False

    def put_phone_ticket(self, purpose: str, phone: str, ticket: str, ttl_s: float) -> None:
        """After a correct code: a one-time ticket that proves this phone was verified (stored hashed)."""
        self._write("INSERT OR REPLACE INTO phone_otps (purpose, phone, code_hash, expires, attempts, verified)"
                    " VALUES (?,?,?,?,0,1)", (purpose, phone, token_hash(ticket), time.time() + ttl_s))

    def consume_phone_ticket(self, purpose: str, phone: str, ticket: str) -> bool:
        import hmac as _hmac
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT code_hash, expires FROM phone_otps WHERE purpose = ? AND phone = ? AND verified = 1",
                (purpose, phone)).fetchone()
            ok = bool(row) and row["expires"] >= time.time() and _hmac.compare_digest(row["code_hash"], token_hash(ticket))
            if ok:
                self._conn.execute("DELETE FROM phone_otps WHERE purpose = ? AND phone = ?", (purpose, phone))
            return ok

    # ---- user management (admin console) ---------------------------------------
    USER_PUBLIC = ("u.id, u.first_name, u.last_name, u.name, u.email, u.phone, u.phone_verified, u.status,"
                   " u.created, u.updated, u.last_login, u.notify_opt_in, u.registered_via, u.theme,"
                   " u.password_hash IS NOT NULL AS has_password")

    def user_stats(self, recent_days: int = 7) -> dict:
        row = self._one(
            "SELECT COUNT(*) AS total,"
            " SUM(status = 'active') AS active, SUM(status = 'inactive') AS inactive,"
            " SUM(status = 'suspended') AS suspended, SUM(status = 'pending') AS pending,"
            " SUM(phone_verified = 1) AS phone_verified, SUM(phone_verified = 0) AS phone_unverified,"
            " SUM(created >= ?) AS recent FROM users",
            (datetime.fromtimestamp(time.time() - recent_days * 86400, timezone.utc).isoformat(timespec="seconds"),))
        stats = {k: int(v or 0) for k, v in row.items()}
        stats["recent_days"] = recent_days
        stats["recent_users"] = self._all(f"SELECT {self.USER_PUBLIC} FROM users u ORDER BY u.created DESC, u.id DESC LIMIT 6")
        since = datetime.fromtimestamp(time.time() - 29 * 86400, timezone.utc).date().isoformat()
        stats["registrations_by_day"] = self._all(
            "SELECT substr(created, 1, 10) AS day, COUNT(*) AS n FROM users WHERE substr(created, 1, 10) >= ?"
            " GROUP BY day ORDER BY day", (since,))
        return stats

    def search_users(self, q: str = "", status: str = "", verified: str = "", page: int = 1,
                     per_page: int = 25, sort: str = "newest") -> dict:
        where, args = [], []
        q = (q or "").strip().lower()
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            digits = "".join(ch for ch in q if ch.isdigit())
            clause = ("(LOWER(u.first_name || ' ' || u.last_name) LIKE ? ESCAPE '\\' OR LOWER(u.name) LIKE ? ESCAPE '\\'"
                      " OR LOWER(COALESCE(u.email, '')) LIKE ? ESCAPE '\\'")
            args += [like, like, like]
            if len(digits) >= 3:
                clause += " OR COALESCE(u.phone, '') LIKE ?"
                args.append(f"%{digits}%")
            if q.isdigit():
                clause += " OR u.id = ?"
                args.append(int(q))
            where.append(clause + ")")
        if status in USER_STATUSES:
            where.append("u.status = ?")
            args.append(status)
        if verified in ("1", "0"):
            where.append("u.phone_verified = ?")
            args.append(int(verified))
        sql_where = (" WHERE " + " AND ".join(where)) if where else ""
        order = {"newest": "u.created DESC, u.id DESC", "oldest": "u.created ASC, u.id ASC",
                 "name": "LOWER(u.first_name), LOWER(u.last_name), u.id",
                 "last_login": "u.last_login IS NULL, u.last_login DESC, u.id DESC"}.get(sort, "u.created DESC, u.id DESC")
        per_page = max(1, min(int(per_page), 100))
        total = int(self._one(f"SELECT COUNT(*) AS n FROM users u{sql_where}", args)["n"])
        pages = max(1, -(-total // per_page))
        page = max(1, min(int(page), pages))
        rows = self._all(f"SELECT {self.USER_PUBLIC} FROM users u{sql_where} ORDER BY {order} LIMIT ? OFFSET ?",
                         (*args, per_page, (page - 1) * per_page))
        return {"users": rows, "total": total, "page": page, "pages": pages, "per_page": per_page}

    def user_public(self, user_id: int) -> dict | None:
        return self._one(f"SELECT {self.USER_PUBLIC} FROM users u WHERE u.id = ?", (user_id,))

    def audit(self, principal: dict, action: str, target_user_id: int | None = None, detail: dict | None = None) -> None:
        self._write("INSERT INTO admin_audit (ts, admin_id, admin_email, action, target_user_id, detail) VALUES (?,?,?,?,?,?)",
                    (_now_iso(), principal.get("id"), principal.get("email") or "?", action, target_user_id,
                     json.dumps(detail or {}, default=str)[:2000]))

    def audit_log(self, limit: int = 100, target_user_id: int | None = None) -> list[dict]:
        if target_user_id is None:
            rows = self._all("SELECT * FROM admin_audit ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self._all("SELECT * FROM admin_audit WHERE target_user_id = ? ORDER BY id DESC LIMIT ?",
                             (target_user_id, limit))
        for r in rows:
            try:
                r["detail"] = json.loads(r["detail"] or "{}")
            except ValueError:
                pass
        return rows

    # ---- admin accounts -----------------------------------------------------
    def create_admin(self, email: str, role: str, name: str = "", password_hash: str | None = None) -> int:
        try:
            cur = self._write("INSERT INTO admins (email, name, password_hash, role, created) VALUES (?,?,?,?,?)",
                              (email, name, password_hash, role, _now_iso()))
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"An admin with email {email} already exists") from exc
        return int(cur.lastrowid)

    def get_admin(self, admin_id: int) -> dict | None:
        return self._one("SELECT * FROM admins WHERE id = ?", (admin_id,))

    def get_admin_by_email(self, email: str) -> dict | None:
        return self._one("SELECT * FROM admins WHERE email = ?", (email,))

    def master_admin(self) -> dict | None:
        return self._one("SELECT * FROM admins WHERE role = 'master' ORDER BY id LIMIT 1")

    def get_admin_by_phone(self, phone: str) -> dict | None:
        return self._one("SELECT * FROM admins WHERE phone = ? ORDER BY id LIMIT 1", (phone,))

    def list_admins(self) -> list[dict]:
        return self._all("SELECT id, email, name, role, active, created, last_login,"
                         " password_hash IS NOT NULL AS has_password FROM admins ORDER BY role DESC, email")

    def update_admin(self, admin_id: int, **fields) -> None:
        cols = {k: v for k, v in fields.items() if k in {"name", "password_hash", "active", "last_login", "role", "theme", "phone"}}
        if cols:
            sets = ", ".join(f"{k} = ?" for k in cols)
            self._write(f"UPDATE admins SET {sets} WHERE id = ?", (*cols.values(), admin_id))

    def delete_admin(self, admin_id: int) -> None:
        self._write("DELETE FROM admins WHERE id = ?", (admin_id,))

    def create_admin_session(self, admin_id: int, token: str, ttl_s: float) -> None:
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM admin_sessions WHERE expires < ?", (now,))
            self._conn.execute("INSERT INTO admin_sessions (token_hash, admin_id, expires) VALUES (?,?,?)",
                               (token_hash(token), admin_id, now + ttl_s))

    def admin_session(self, token: str) -> dict | None:
        return self._one(
            "SELECT a.* FROM admin_sessions s JOIN admins a ON a.id = s.admin_id"
            " WHERE s.token_hash = ? AND s.expires >= ? AND a.active = 1", (token_hash(token), time.time()))

    def delete_admin_session(self, token: str) -> None:
        self._write("DELETE FROM admin_sessions WHERE token_hash = ?", (token_hash(token),))

    def delete_admin_sessions(self, admin_id: int) -> None:
        self._write("DELETE FROM admin_sessions WHERE admin_id = ?", (admin_id,))

    def create_admin_invite(self, admin_id: int, token: str, ttl_s: float) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM admin_invites WHERE admin_id = ?", (admin_id,))
            self._conn.execute("INSERT INTO admin_invites (token_hash, admin_id, expires) VALUES (?,?,?)",
                               (token_hash(token), admin_id, time.time() + ttl_s))

    def consume_admin_invite(self, token: str) -> int | None:
        h = token_hash(token)
        with self._lock, self._conn:
            row = self._conn.execute("SELECT admin_id, expires FROM admin_invites WHERE token_hash = ?", (h,)).fetchone()
            self._conn.execute("DELETE FROM admin_invites WHERE token_hash = ?", (h,))
        return int(row["admin_id"]) if row and row["expires"] >= time.time() else None

    # ---- per-user quotas ----------------------------------------------------
    def take_quota(self, user_id: int, day: str, kind: str, limit: int) -> bool:
        """Atomically consume one unit; False if the daily limit is already reached."""
        with self._lock, self._conn:
            row = self._conn.execute("SELECT count FROM quotas WHERE user_id=? AND day=? AND kind=?",
                                     (user_id, day, kind)).fetchone()
            if row and row["count"] >= limit:
                return False
            self._conn.execute(
                "INSERT INTO quotas (user_id, day, kind, count) VALUES (?,?,?,1)"
                " ON CONFLICT(user_id, day, kind) DO UPDATE SET count = count + 1", (user_id, day, kind))
            return True

    # ---- notifications & job locks ---------------------------------------
    def log_notification(self, user_id: int | None, day: str, status: str, detail: str = "") -> None:
        self._write("INSERT INTO notifications (user_id, day, status, detail, ts) VALUES (?,?,?,?,?)",
                    (user_id, day, status, detail[:500], _now_iso()))

    def notified_today(self, user_id: int, day: str) -> bool:
        return self._one("SELECT 1 AS x FROM notifications WHERE user_id = ? AND day = ? AND status = 'sent'",
                         (user_id, day)) is not None

    def recent_notifications(self, limit: int = 50) -> list[dict]:
        return self._all(
            "SELECT n.ts, n.day, n.status, n.detail, u.name FROM notifications n"
            " LEFT JOIN users u ON u.id = n.user_id ORDER BY n.id DESC LIMIT ?", (limit,))

    def claim_job(self, kind: str, day: str) -> bool:
        """Insert-or-fail lock so a daily job runs once even across restarts or extra workers."""
        try:
            self._write("INSERT INTO job_runs (kind, day, started) VALUES (?,?,?)", (kind, day, _now_iso()))
            return True
        except sqlite3.IntegrityError:
            return False

    def finish_job(self, kind: str, day: str, summary: dict) -> None:
        self._write("UPDATE job_runs SET finished = ?, summary = ? WHERE kind = ? AND day = ?",
                    (_now_iso(), json.dumps(summary), kind, day))

    def release_job(self, kind: str, day: str) -> None:
        self._write("DELETE FROM job_runs WHERE kind = ? AND day = ?", (kind, day))

    def recent_jobs(self, limit: int = 14) -> list[dict]:
        return self._all("SELECT * FROM job_runs ORDER BY started DESC LIMIT ?", (limit,))
