"""Self-registration with WhatsApp verification, password reset, profile/theme, admin user management, RBAC."""

import sqlite3

import pytest

from app.store import Store

PW = "trade-safe-2026"


def last_code(web) -> str:
    return web.aisensy.sent[-1]["params"][0]


def register(web, phone="9000000501", email="neha@example.com", first="Neha", last="Shah", c=None):
    c = c or web.client()
    assert c.post("/api/auth/register/start", json={"phone": phone}).status_code == 200
    r = c.post("/api/auth/register/verify", json={"phone": phone, "code": last_code(web)})
    assert r.status_code == 200, r.text
    r = c.post("/api/auth/register", json={"first_name": first, "last_name": last, "email": email, "phone": phone,
                                           "password": PW, "confirm_password": PW, "ticket": r.json()["ticket"]})
    return c, r


def test_self_registration_flow(env, web):
    c, r = register(web)
    assert r.status_code == 201 and r.json()["status"] == "active"
    me = c.get("/api/me").json()
    assert me["first_name"] == "Neha" and me["last_name"] == "Shah" and me["phone_verified"] is True
    assert me["role"] == "user" and "password_hash" not in me and PW not in str(me)
    row = env.service.store.get_user(me["id"])
    assert row["password_hash"].startswith("scrypt$") and PW not in row["password_hash"]
    # signs in with email or phone
    for ident in ("NEHA@example.com", "+91 90000 00501"):
        assert web.client().post("/api/auth/login", json={"identifier": ident, "password": PW}).status_code == 200


def test_registration_needs_a_verified_phone(web):
    c = web.client()
    body = {"first_name": "A", "last_name": "B", "email": "x@example.com", "phone": "9000000502",
            "password": PW, "confirm_password": PW, "ticket": "made-up"}
    assert c.post("/api/auth/register", json=body).status_code == 400
    c.post("/api/auth/register/start", json={"phone": "9000000502"})
    assert c.post("/api/auth/register/verify", json={"phone": "9000000502", "code": "000000"}).status_code == 401
    # a ticket for one number cannot register another
    c.post("/api/auth/register/start", json={"phone": "9000000503"})
    t = c.post("/api/auth/register/verify", json={"phone": "9000000503", "code": last_code(web)}).json()["ticket"]
    assert c.post("/api/auth/register", json={**body, "ticket": t}).status_code == 400
    assert c.post("/api/auth/register", json={**body, "phone": "9000000503", "ticket": t}).status_code == 201
    assert c.post("/api/auth/register", json={**body, "email": "y@example.com", "phone": "9000000503",
                                              "ticket": t}).status_code == 409


@pytest.mark.parametrize("change,msg", [
    ({"first_name": "R2D2"}, "letters"), ({"email": "nope"}, "email"), ({"phone": "123"}, "mobile"),
    ({"password": "short1", "confirm_password": "short1"}, "at least"),
    ({"password": "onlyletters", "confirm_password": "onlyletters"}, "letter and one number"),
    ({"confirm_password": "different-1"}, "do not match"),
])
def test_registration_validation(web, change, msg):
    body = {"first_name": "Ravi", "last_name": "Kumar", "email": "ravi@example.com", "phone": "9000000504",
            "password": PW, "confirm_password": PW, "ticket": "t", **change}
    r = web.client().post("/api/auth/register", json=body)
    assert r.status_code == 422 and msg in r.text


def test_registration_rejects_unknown_fields(web):
    r = web.client().post("/api/auth/register", json={"first_name": "A", "last_name": "B", "email": "a@b.co",
                                                      "phone": "9000000505", "password": PW, "confirm_password": PW,
                                                      "ticket": "t", "role": "admin"})
    assert r.status_code == 422


def test_known_number_gets_same_answer_and_no_code(web):
    web.participant("Asha Rao", "9000000506")
    sent = len(web.aisensy.sent)
    r = web.client().post("/api/auth/register/start", json={"phone": "9000000506"})
    assert r.status_code == 200 and len(web.aisensy.sent) == sent


def test_otp_rate_limit_and_lockout(web):
    c = web.client()
    codes = [c.post("/api/auth/register/start", json={"phone": "9000000507"}).status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429
    real = last_code(web)
    for _ in range(5):
        c.post("/api/auth/register/verify", json={"phone": "9000000507", "code": "999999" if real != "999999" else "111111"})
    assert c.post("/api/auth/register/verify", json={"phone": "9000000507", "code": real}).status_code == 401


def test_otp_expires(env, web, monkeypatch):
    c = web.client()
    c.post("/api/auth/register/start", json={"phone": "9000000508"})
    code = last_code(web)
    import time as _t
    real = _t.time
    monkeypatch.setattr("app.store.time.time", lambda: real() + 301)
    assert c.post("/api/auth/register/verify", json={"phone": "9000000508", "code": code}).status_code == 401


def test_registration_closed_and_approval(env, web):
    env.settings.update_admin({"registration_open": False})
    assert web.client().post("/api/auth/register/start", json={"phone": "9000000509"}).status_code == 403
    env.settings.update_admin({"registration_open": True, "registration_requires_approval": True})
    c, r = register(web, phone="9000000510", email="p@example.com")
    assert r.json()["status"] == "pending" and c.get("/api/me").status_code == 401
    r = web.client().post("/api/auth/login", json={"identifier": "p@example.com", "password": PW})
    assert r.status_code == 403 and "approve" in r.text
    uid = env.service.store.get_user_by_email("p@example.com")["id"]
    assert web.admin().patch(f"/api/admin/users/{uid}", json={"status": "active"}).status_code == 200
    assert web.client().post("/api/auth/login", json={"identifier": "p@example.com", "password": PW}).status_code == 200


def test_no_provider_means_503(env, web):
    web.aisensy.configured = False
    r = web.client().post("/api/auth/register/start", json={"phone": "9000000511"})
    assert r.status_code == 503 and "AiSensy" in r.text
    assert web.client().get("/api/auth/config").json()["whatsapp_verification"] is False


def test_forgot_and_reset_password(env, web):
    a = web.participant("Asha Rao", "9000000512", "old-password-1")
    c = web.client()
    assert c.post("/api/auth/password/forgot", json={"identifier": "9000000512"}).status_code == 200
    code = last_code(web)
    bad = c.post("/api/auth/password/reset", json={"identifier": "9000000512", "code": code,
                                                   "new_password": "x1", "confirm_password": "x1"})
    assert bad.status_code == 422          # wrong password shape; the code is still single-use though
    c.post("/api/auth/password/forgot", json={"identifier": "9000000512"})
    r = c.post("/api/auth/password/reset", json={"identifier": "9000000512", "code": last_code(web),
                                                 "new_password": "new-password-2", "confirm_password": "new-password-2"})
    assert r.status_code == 200 and r.json()["signed_in"]
    assert a.get("/api/me").status_code == 401           # old sessions ended
    assert web.client().post("/api/auth/login", json={"phone": "9000000512", "password": "old-password-1"}).status_code == 401
    assert web.client().post("/api/auth/login", json={"phone": "9000000512", "password": "new-password-2"}).status_code == 200
    # unknown accounts: same answer, nothing sent
    sent = len(web.aisensy.sent)
    assert c.post("/api/auth/password/forgot", json={"identifier": "ghost@example.com"}).status_code == 200
    assert len(web.aisensy.sent) == sent


def test_profile_theme_and_phone_change(env, web):
    a = web.participant("Asha Rao", "9000000513")
    r = a.patch("/api/me", json={"first_name": "Asha", "last_name": "Rao-Iyer", "email": "asha@example.com"})
    assert r.status_code == 200 and r.json()["name"] == "Asha Rao-Iyer"
    assert a.patch("/api/me", json={"role": "admin"}).status_code == 422
    assert a.put("/api/me/theme", json={"theme": "dark"}).json()["theme"] == "dark"
    assert a.get("/api/me").json()["theme"] == "dark"
    assert a.put("/api/me/theme", json={"theme": "neon"}).status_code == 422
    assert a.post("/api/me/phone/start", json={"phone": "9000000514"}).status_code == 200
    r = a.post("/api/me/phone/verify", json={"phone": "9000000514", "code": last_code(web)})
    assert r.status_code == 200 and r.json()["phone_verified"]
    assert env.service.store.get_user(a.user_id)["phone"] == "919000000514"
    web.participant("Other", "9000000515")
    assert a.post("/api/me/phone/start", json={"phone": "9000000515"}).status_code == 409


def test_users_cannot_reach_admin_console(web):
    a = web.participant()
    for method, path in [("get", "/api/admin/users"), ("get", "/api/admin/users/stats"), ("get", "/api/admin/audit"),
                         ("patch", "/api/admin/users/1"), ("delete", "/api/admin/users/1"),
                         ("get", "/api/admin/today"), ("get", "/api/admin/participants")]:
        kw = {"json": {}} if method == "patch" else {}
        assert getattr(a, method)(path, **kw).status_code == 401, path


def test_admin_user_management(env, web):
    admin = web.admin()
    c, _ = register(web, phone="9000000516", email="m@example.com", first="Meera", last="Nair")
    web.participant("Zed Old", "9000000517")
    stats = admin.get("/api/admin/users/stats").json()
    assert stats["total"] == 2 and stats["active"] == 2 and stats["phone_verified"] == 1 and stats["phone_unverified"] == 1
    page = admin.get("/api/admin/users", params={"q": "meera"}).json()
    assert page["total"] == 1 and "password_hash" not in page["users"][0] and page["users"][0]["has_password"] == 1
    assert admin.get("/api/admin/users", params={"q": "0000517"}).json()["total"] == 1
    assert admin.get("/api/admin/users", params={"q": "m@example"}).json()["total"] == 1
    assert admin.get("/api/admin/users", params={"verified": "0"}).json()["total"] == 1
    assert admin.get("/api/admin/users", params={"per_page": 1, "page": 2}).json()["page"] == 2
    uid = page["users"][0]["id"]
    # suspend -> session ends, login refused with a reason
    assert admin.patch(f"/api/admin/users/{uid}", json={"status": "suspended"}).status_code == 200
    assert c.get("/api/me").status_code == 401
    r = web.client().post("/api/auth/login", json={"identifier": "m@example.com", "password": PW})
    assert r.status_code == 403 and "suspended" in r.text
    assert admin.get("/api/admin/users", params={"status": "suspended"}).json()["total"] == 1
    # edit info; changing the phone clears verification
    r = admin.patch(f"/api/admin/users/{uid}", json={"last_name": "Menon", "phone": "9000000518", "status": "active"})
    u = r.json()["user"]
    assert u["name"] == "Meera Menon" and u["phone_verified"] == 0 and u["status"] == "active"
    assert admin.patch(f"/api/admin/users/{uid}", json={"status": "banana"}).status_code == 422
    # reset link: password never exposed, old password still works until the link is used
    r = admin.post(f"/api/admin/users/{uid}/password-reset").json()
    assert "/invite#" in r["reset_url"] and PW not in str(r)
    assert web.client().post("/api/auth/login", json={"identifier": "m@example.com", "password": PW}).status_code == 200
    detail = admin.get(f"/api/admin/users/{uid}").json()
    actions = [e["action"] for e in detail["audit"]]
    assert "user.password_reset_link" in actions and "user.status.suspended" in actions
    assert "9000000518" not in str(detail["audit"])        # phones are masked in the audit log
    assert admin.delete(f"/api/admin/users/{uid}").status_code == 200
    assert admin.get(f"/api/admin/users/{uid}").status_code == 404
    assert any(e["action"] == "user.delete" for e in admin.get("/api/admin/audit").json()["entries"])


def test_sub_admin_cannot_delete_users(env, web, monkeypatch):
    from tests.test_accounts import client, login_master, make_app
    app = make_app(env, web, monkeypatch, MASTER_ADMIN_EMAIL="boss@example.com", MASTER_ADMIN_PASSWORD="master-password-123")
    m = login_master(app)
    token = m.post("/api/admin/admins", json={"email": "help@example.com"}).json()["invite_url"].split("#")[1]
    sub = client(app)
    sub.post("/api/admin/auth/accept-invite", json={"token": token, "password": "helper-password-1"})
    uid = env.service.store.create_user("Del Me", "919000000519")
    assert sub.patch(f"/api/admin/users/{uid}", json={"status": "inactive"}).status_code == 200
    assert sub.delete(f"/api/admin/users/{uid}").status_code == 403
    assert sub.delete(f"/api/admin/participants/{uid}").status_code == 403
    assert sub.put("/api/admin/me/theme", json={"theme": "light"}).status_code == 200
    assert sub.get("/api/admin/me").json()["theme"] == "light"
    assert m.delete(f"/api/admin/users/{uid}").status_code == 200


def test_admin_sees_the_shared_pick(web):
    assert web.admin().get("/api/admin/today").status_code == 200


def test_existing_database_is_upgraded_in_place(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, phone TEXT UNIQUE, email TEXT UNIQUE,
            password_hash TEXT, active INTEGER NOT NULL DEFAULT 1, notify_opt_in INTEGER NOT NULL DEFAULT 0,
            created TEXT NOT NULL, last_login TEXT);
        INSERT INTO users (name, phone, active, created) VALUES ('Asha Rao Iyer', '919000000001', 1, '2025-01-01');
        INSERT INTO users (name, phone, active, created) VALUES ('Bilal', '919000000002', 0, '2025-01-02');
    """)
    conn.commit()
    conn.close()
    store = Store(db)
    a, b = store.get_user(1), store.get_user(2)
    assert (a["first_name"], a["last_name"], a["status"]) == ("Asha", "Rao Iyer", "active")
    assert (b["first_name"], b["last_name"], b["status"], b["phone_verified"]) == ("Bilal", "", "inactive", 0)
    Store(db)                       # running again changes nothing
    assert store.get_user(1)["first_name"] == "Asha"


def test_pages_and_assets_are_served(web):
    c = web.client()
    for path in ("/login", "/register", "/forgot", "/invite", "/admin", "/static/theme.js", "/static/admin-console.js",
                 "/static/register.js", "/static/forgot.js", "/static/favicon.svg"):
        assert c.get(path).status_code == 200, path
    assert "script-src 'self'" in c.get("/register").headers["content-security-policy"]
