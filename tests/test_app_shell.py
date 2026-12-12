"""Administrator bootstrap from environment secrets, and the shared /api/app/* endpoints behind the main shell."""

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

ADMIN_PW = "a-long-initial-secret-42"


def make_app(env, web, monkeypatch, **envvars):
    for k in ("MASTER_ADMIN_EMAIL", "MASTER_ADMIN_PASSWORD", "ADMIN_INITIAL_PASSWORD", "MASTER_ADMIN_PHONE",
              "MASTER_ADMIN_PASSWORD_RESET"):
        monkeypatch.delenv(k, raising=False)
    for k, v in envvars.items():
        monkeypatch.setenv(k, v)
    return create_app(env.settings, env.service, jobs=web.jobs, start_scheduler=False)


def client(app):
    return TestClient(app, headers={"X-Requested-With": "fetch"}, follow_redirects=False)


def admin_rows(env):
    return env.service.store.list_admins()


def test_admin_created_from_env_once_and_signs_in_by_email_or_phone(env, web, monkeypatch):
    envs = dict(MASTER_ADMIN_EMAIL="Admin@Example.org", MASTER_ADMIN_PHONE="9000000999",
                ADMIN_INITIAL_PASSWORD=ADMIN_PW)
    app = make_app(env, web, monkeypatch, **envs)
    make_app(env, web, monkeypatch, **envs)            # restart: no duplicate
    rows = [a for a in admin_rows(env) if a["email"] == "admin@example.org"]
    assert len(rows) == 1 and rows[0]["role"] == "master"
    stored = env.service.store.get_admin_by_email("admin@example.org")
    assert stored["password_hash"].startswith("scrypt$") and ADMIN_PW not in stored["password_hash"]
    assert stored["phone"] == "919000000999"
    for ident in ("admin@example.org", "9000000999"):
        c = client(app)
        assert c.post("/api/admin/auth/login", json={"email": ident, "password": ADMIN_PW}).status_code == 200
        me = c.get("/api/app/me").json()
        assert me["kind"] == "admin" and me["is_admin"] and me["phone"].endswith("999") and "9000000" not in me["phone"]
    assert client(app).post("/api/admin/auth/login", json={"email": "9000000999", "password": "wrong-password-1"}).status_code == 401


def test_initial_password_does_not_overwrite_a_changed_one(env, web, monkeypatch):
    envs = dict(MASTER_ADMIN_EMAIL="admin@example.org", ADMIN_INITIAL_PASSWORD=ADMIN_PW)
    c = client(make_app(env, web, monkeypatch, **envs))
    c.post("/api/admin/auth/login", json={"email": "admin@example.org", "password": ADMIN_PW})
    assert c.post("/api/admin/me/password", json={"current_password": ADMIN_PW,
                                                  "new_password": "changed-password-77"}).status_code == 200
    app = make_app(env, web, monkeypatch, **envs)
    assert client(app).post("/api/admin/auth/login", json={"email": "admin@example.org",
                                                           "password": ADMIN_PW}).status_code == 401


def test_existing_master_is_kept_and_new_admin_added_without_duplicates(env, web, monkeypatch):
    make_app(env, web, monkeypatch, MASTER_ADMIN_EMAIL="first@example.org", MASTER_ADMIN_PASSWORD=ADMIN_PW)
    make_app(env, web, monkeypatch, MASTER_ADMIN_EMAIL="admin@example.org", ADMIN_INITIAL_PASSWORD=ADMIN_PW)
    make_app(env, web, monkeypatch, MASTER_ADMIN_EMAIL="admin@example.org", ADMIN_INITIAL_PASSWORD=ADMIN_PW)
    emails = sorted(a["email"] for a in admin_rows(env))
    assert emails == ["admin@example.org", "first@example.org"]


def test_short_initial_password_refused(env, web, monkeypatch):
    with pytest.raises(RuntimeError, match="ADMIN_INITIAL_PASSWORD"):
        make_app(env, web, monkeypatch, MASTER_ADMIN_EMAIL="a@example.org", ADMIN_INITIAL_PASSWORD="short")


def test_app_endpoints_need_sign_in(web):
    c = web.client()
    for path in ("/api/app/me", "/api/app/today", "/api/app/regime", "/api/app/performance",
                 "/api/app/market/NIFTY50/candles", "/api/options"):
        assert c.get(path).status_code == 401, path


def test_participant_sees_no_admin_rights_and_gated_panels(env, web):
    p = web.participant()
    me = p.get("/api/app/me").json()
    assert me["kind"] == "user" and me["is_admin"] is False and me["admin_role"] is None
    assert me["can_see_regime"] is False and me["can_see_performance"] is False
    assert p.get("/api/app/regime").status_code == 404
    assert p.get("/api/app/performance").status_code == 404
    # the participant session never opens admin routes
    for path in ("/api/admin/users", "/api/admin/users/stats", "/api/admin/me", "/api/admin/regime/today"):
        assert p.get(path).status_code == 401, path
    env.settings.update_admin({"performance_for_participants": True})
    r = p.get("/api/app/performance")
    assert r.status_code == 200 and r.json()["strategies"] == [] and "No strategy P&L" in r.json()["message"]


def test_performance_comes_only_from_imported_pnl(web):
    a = web.admin()
    assert a.get("/api/app/performance").json()["strategies"] == []
    csv = b"Date,P&L\n2026-01-12,1000\n2026-01-13,-400\n2026-01-14,250\n2026-01-15,0\n"
    r = a.post("/api/admin/research/import", files={"file": ("p.csv", csv, "text/csv")},
               data={"kind": "strategy_pnl", "target": "nifty_st_adx_i"})
    assert r.status_code == 200, r.text
    rows = a.get("/api/app/performance").json()["strategies"]
    s = next(x for x in rows if x["id"] == "nifty_st_adx_i")
    assert s["stats"]["days"] == 4 and s["stats"]["win_days"] == 2 and s["stats"]["loss_days"] == 1
    assert [d for d, _ in s["equity"]] == ["2026-01-12", "2026-01-13", "2026-01-14", "2026-01-15"]
    assert all(x["stats"] is None for x in rows if x["id"] != "nifty_st_adx_i")   # missing stays missing
    one = a.get("/api/app/performance/nifty_st_adx_i").json()
    assert one["by_month"][0]["month"] == "2026-01"
    assert a.get("/api/app/performance/nope").status_code == 404


def test_candles_are_real_provider_data(env, web):
    p = web.participant()
    r = p.get("/api/app/market/NIFTY50/candles?days=30").json()
    assert r["source"] == "fake" and 0 < len(r["candles"]) <= 30
    day, o, h, lo, c = r["candles"][-1]
    assert lo <= min(o, c) <= max(o, c) <= h
    assert p.get("/api/app/market/NOPE/candles").status_code == 404


def test_admin_stats_include_registrations_by_day(web):
    web.participant("Asha Rao", "9000000601")
    stats = web.admin().get("/api/admin/users/stats").json()
    assert sum(r["n"] for r in stats["registrations_by_day"]) >= 1
