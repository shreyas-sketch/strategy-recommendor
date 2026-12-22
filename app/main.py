"""FastAPI app: participant API (session auth), admin API (token auth), scheduler and web UI."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import hmac
import io
import logging
import os
import re
from types import SimpleNamespace

from fastapi import BackgroundTasks, Body, Depends, FastAPI, File, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from . import accounts, auth, oauth, viewer
from .config import IS_PRODUCTION, ROOT, AdminSettings, Horizon, Settings, Strategy
from .data.base import ProviderError
from .notify import AISensyClient, DailyJobs, scheduler_loop, send_login_code
from .daily import DailyAdvisor
from .suitability import PerformanceSource, redact_stats
from .expiries import ExpiryCalendar
from .tradetron import TradetronError, analyse as analyse_tradetron, load_export
from .research import routes as research_routes
from .research.service import ResearchService
from .regime import routes as regime_routes
from .regime.service import RegimeService
from .selector import routes as selector_routes
from .selector.service import SelectorService
from .service import BudgetExceeded, QuotaExceeded, RecommendationService, today_ist
from .store import Store

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")
SYMBOL_RE = re.compile(r"^[A-Za-z0-9&_\-]{1,24}$")
STATIC = ROOT / "static"
MAX_BODY = 2_000_000
MAX_RESEARCH_BODY = 500_000_000   # admin-only research uploads/restores; each route enforces its own cap

SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                "base-uri 'none'; form-action 'self'"),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class RecommendRequest(BaseModel):
    instrument: str
    horizon: Horizon
    force_refresh: bool = False


class LoginRequest(BaseModel):
    identifier: str | None = None     # email or mobile number
    phone: str | None = None          # older clients
    email: str | None = None
    password: str


class InviteAccept(BaseModel):
    token: str
    password: str


class PasswordChange(BaseModel):
    current_password: str = ""
    new_password: str
    confirm_password: str | None = None


class NotifyPref(BaseModel):
    opt_in: bool


class NewParticipant(BaseModel):
    name: str
    phone: str | None = None
    email: str | None = None


class ParticipantPatch(BaseModel):
    active: bool | None = None
    name: str | None = None
    phone: str | None = None
    email: str | None = None


class CodeRequest(BaseModel):
    phone: str


class CodeVerify(BaseModel):
    phone: str
    code: str


class AdminLogin(BaseModel):
    email: str = ""     # email, or the admin's registered mobile number
    password: str


class NewAdmin(BaseModel):
    email: str
    name: str = ""


ADMIN_COOKIE = "sr_admin"
ADMIN_SESSION_TTL_S = 12 * 3600
ADMIN_MIN_PASSWORD = 12


def check_production_config() -> None:
    """Refuse to start in production with settings that would expose data."""
    if not IS_PRODUCTION:
        return
    token = _admin_token()
    if not token and not _env("MASTER_ADMIN_EMAIL", "ADMIN_EMAIL"):
        raise RuntimeError("No admin login configured. In Railway Variables set MASTER_ADMIN_EMAIL (+ ADMIN_INITIAL_PASSWORD) "
                           "for the master admin account, and/or ADMIN_TOKEN (a random string of 24+ characters).")
    if token and len(token) < 24:
        raise RuntimeError(f"ADMIN_TOKEN is only {len(token)} characters; it must be at least 24. Generate one with: "
                           "python3 -c \"import secrets; print(secrets.token_urlsafe(32))\"")
    if os.environ.get("COOKIE_SECURE") == "0":
        raise RuntimeError("COOKIE_SECURE=0 is not allowed in production")
    if os.environ.get("OTP_DEV_LOG") == "1":
        raise RuntimeError("OTP_DEV_LOG=1 writes verification codes to the log and is not allowed in production")
    if not (os.environ.get("SR_DATA_DIR") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")):
        log.warning("No volume attached: participants, admins and settings will be LOST on every redeploy. "
                    "Attach a Railway volume (e.g. mounted at /data).")


def create_app(settings: Settings | None = None, service: RecommendationService | None = None,
               jobs: DailyJobs | None = None, start_scheduler: bool | None = None,
               research: ResearchService | None = None) -> FastAPI:
    check_production_config()
    settings = settings or Settings()
    service = service or RecommendationService(settings, Store(settings.data_dir / "app.db"))
    store = service.store
    bootstrap_master_admin(store)
    if service.calendar is None and os.environ.get("EXPIRY_CALENDAR", "1") != "0":
        service.calendar = ExpiryCalendar(settings)
    research = research or ResearchService(settings, router=service.router)
    advisor = jobs.advisor if jobs else DailyAdvisor(service)
    # Suitability scores use each strategy's real imported P&L (Admin → Strategy research).
    service.performance = advisor.service.performance = PerformanceSource(research)
    jobs = jobs or DailyJobs(advisor, AISensyClient())
    selector = SelectorService(settings, research, calendar=service.calendar)
    jobs.after_prepare.append(selector.run_if_enabled)     # SELECTOR_MODE=shadow only; never publishes
    if start_scheduler is None:
        start_scheduler = os.environ.get("SCHEDULER_ENABLED", "1") != "0"

    login_limiter = auth.RateLimiter(10, 15 * 60)     # failed logins per IP / per phone
    admin_limiter = auth.RateLimiter(20, 15 * 60)     # failed admin-token attempts per IP

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(scheduler_loop(jobs)) if start_scheduler else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Strategy Recommender", lifespan=lifespan,
                  docs_url=None if IS_PRODUCTION else "/docs", redoc_url=None,
                  openapi_url=None if IS_PRODUCTION else "/openapi.json")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        large = request.url.path in research_routes.LARGE_BODY_PATHS
        if int(request.headers.get("content-length") or 0) > (MAX_RESEARCH_BODY if large else MAX_BODY):
            return JSONResponse({"detail": "Request too large"}, status_code=413)
        # Large uploads are parsed before route dependencies run, so check the admin here first.
        if large and int(request.headers.get("content-length") or 0) > MAX_BODY and admin_principal(request) is None:
            return JSONResponse({"detail": "Admin sign-in required"}, status_code=401)
        # CSRF: state-changing API calls must come from our own JS (custom header => no cross-site form posts,
        # and a cross-site fetch would need a CORS preflight that this app never grants).
        if (request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/")
                and request.headers.get("x-requested-with") != "fetch"):
            return JSONResponse({"detail": "Missing X-Requested-With header"}, status_code=403)
        response = await call_next(request)
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if auth.cookie_secure():
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    # ---- auth dependencies ------------------------------------------------
    def admin_principal(request: Request) -> dict | None:
        """The signed-in admin (session cookie), or the master-level ADMIN_TOKEN header; None otherwise."""
        token = request.cookies.get(ADMIN_COOKIE)
        if token:
            row = store.admin_session(token)
            if row:
                return {"id": row["id"], "email": row["email"], "name": row["name"], "role": row["role"], "via": "session"}
        if _is_admin(request.headers.get("x-admin-token", "")):
            return {"id": None, "email": "ADMIN_TOKEN", "name": "Admin token", "role": "master", "via": "token"}
        return None

    def require_admin(request: Request) -> dict:
        principal = admin_principal(request)
        if principal:
            return principal
        if request.headers.get("x-admin-token") and not admin_limiter.hit(client_ip(request)):
            raise HTTPException(429, "Too many attempts. Try again later.")
        raise HTTPException(401, "Admin sign-in required")

    def require_master(principal: dict = Depends(require_admin)) -> dict:
        if principal["role"] != "master":
            raise HTTPException(403, "Only the master admin can do this")
        return principal

    def set_admin_session(response: Response, admin_id: int) -> None:
        token = auth.new_token()
        store.create_admin_session(admin_id, token, ADMIN_SESSION_TTL_S)
        store.update_admin(admin_id, last_login=today_ist())
        response.set_cookie(ADMIN_COOKIE, token, max_age=ADMIN_SESSION_TTL_S, httponly=True,
                            secure=auth.cookie_secure(), samesite="lax", path="/")

    def current_user(request: Request) -> dict:
        token = request.cookies.get(auth.SESSION_COOKIE)
        user = store.session_user(token) if token else None
        if not user:
            raise HTTPException(401, "Please sign in")
        return user

    def set_session(response: Response, user_id: int) -> None:
        token = auth.new_token()
        store.create_session(user_id, token, auth.SESSION_TTL_S)
        response.set_cookie(auth.SESSION_COOKIE, token, max_age=auth.SESSION_TTL_S, httponly=True,
                            secure=auth.cookie_secure(), samesite="lax", path="/")

    def public_base(request: Request) -> str:
        if os.environ.get("PUBLIC_BASE_URL"):
            return os.environ["PUBLIC_BASE_URL"].rstrip("/")
        if os.environ.get("RAILWAY_PUBLIC_DOMAIN"):
            return f"https://{os.environ['RAILWAY_PUBLIC_DOMAIN']}"
        return str(request.base_url).rstrip("/")

    def issue_invite(request: Request, user_id: int) -> str:
        token = auth.new_token()
        store.create_invite(user_id, token, auth.INVITE_TTL_S)
        # Token in the URL fragment: never sent to the server in requests, logs or Referer headers.
        return f"{public_base(request)}/invite#{token}"

    # ---- health ---------------------------------------------------------
    @app.get("/healthz", include_in_schema=False)
    def healthz():
        store.month_spend()  # touches the DB
        return {"ok": True}

    ctx = SimpleNamespace(store=store, settings=settings, jobs=jobs, advisor=advisor, current_user=current_user,
                          require_admin=require_admin, require_master=require_master, set_session=set_session,
                          client_ip=client_ip, issue_invite=issue_invite, today_ist=today_ist,
                          me_payload=lambda u: me_payload(u), user_today=lambda: shared_today())
    accounts.register(app, ctx)

    # ---- participant auth -------------------------------------------------
    @app.post("/api/auth/login")
    def login(req: LoginRequest, request: Request, response: Response):
        ip = client_ip(request)
        ident = (req.identifier or req.email or req.phone or "").strip()
        if "@" in ident:
            key = "email:" + ident.lower()
        else:
            try:
                key = "phone:" + auth.normalize_phone(ident)
            except ValueError:
                key = "invalid"
        if not login_limiter.hit(f"ip:{ip}") or not login_limiter.hit(key):
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        user = accounts.find_user(store, ident)
        ok = auth.verify_password(req.password, user["password_hash"] if user else None)
        if not (ok and user):
            raise HTTPException(401, "Wrong email/mobile number or password")
        if user["status"] != "active":
            # The password was right, so saying why is safe and saves a support call.
            raise HTTPException(403, accounts.STATUS_MESSAGES.get(user["status"], "This account can't sign in."))
        login_limiter.reset(key)
        store.update_user(user["id"], last_login=today_ist())
        set_session(response, user["id"])
        return {"ok": True}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        token = request.cookies.get(auth.SESSION_COOKIE)
        if token:
            store.delete_session(token)
        response.delete_cookie(auth.SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/auth/accept-invite")
    def accept_invite(req: InviteAccept, request: Request, response: Response):
        if not login_limiter.hit(f"invite:{client_ip(request)}"):
            raise HTTPException(429, "Too many attempts. Try again later.")
        try:
            auth.validate_password(req.password)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        user_id = store.consume_invite(req.token)
        if not user_id:
            raise HTTPException(400, "This invite link is invalid or has expired. Ask the admin for a new one.")
        store.update_user(user_id, password_hash=auth.hash_password(req.password))
        store.delete_user_sessions(user_id)
        set_session(response, user_id)
        return {"ok": True}

    # ---- participant: WhatsApp login code (AiSensy) -------------------------
    code_limiter = auth.RateLimiter(3, 15 * 60)       # codes sent per phone
    code_ip_limiter = auth.RateLimiter(10, 15 * 60)   # code requests per IP
    CODE_TTL_S, CODE_MAX_ATTEMPTS = 300, 5

    def code_login_enabled() -> bool:
        return jobs.aisensy.configured and bool(settings.admin.aisensy_otp_campaign)

    def _code_hash(user_id: int, code: str) -> str:
        return auth.code_digest(f"{user_id}:{code}")

    @app.post("/api/auth/code/request")
    def request_code(req: CodeRequest, request: Request):
        if not code_login_enabled():
            raise HTTPException(503, "WhatsApp code login is not available yet — use another sign-in option")
        try:
            phone = auth.normalize_phone(req.phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not code_ip_limiter.hit(client_ip(request)) or not code_limiter.hit(phone):
            raise HTTPException(429, "Too many codes requested. Wait 15 minutes and try again.")
        user = store.get_user_by_phone(phone)
        # Same answer whether or not the number is registered, so the form can't be used to probe numbers.
        if user and user["active"]:
            code = f"{auth.secrets.randbelow(1_000_000):06d}"
            store.put_login_code(user["id"], _code_hash(user["id"], code), CODE_TTL_S)
            ok, detail = send_login_code(jobs.aisensy, settings.admin.aisensy_otp_campaign, phone, user["name"], code)
            store.log_notification(user["id"], today_ist(), "code-sent" if ok else "code-failed", detail)
            if not ok:
                log.warning("login code send failed for %s: %s", auth.mask_phone(phone), detail)
        return {"ok": True, "message": "If this number is registered, a 6-digit code is on its way on WhatsApp. "
                                       "It expires in 5 minutes."}

    @app.post("/api/auth/code/verify")
    def verify_code(req: CodeVerify, request: Request, response: Response):
        if not login_limiter.hit(f"ip:{client_ip(request)}"):
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        try:
            phone = auth.normalize_phone(req.phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        code = re.sub(r"\D", "", req.code or "")
        user = store.get_user_by_phone(phone)
        if not (user and user["active"] and len(code) == 6
                and store.check_login_code(user["id"], _code_hash(user["id"], code), CODE_MAX_ATTEMPTS)):
            raise HTTPException(401, "That code is wrong or has expired. Request a new one.")
        store.update_user(user["id"], last_login=today_ist(), phone_verified=1)
        set_session(response, user["id"])
        return {"ok": True}

    # ---- participant: self ------------------------------------------------
    def me_payload(user: dict) -> dict:
        return {"id": user["id"], "role": "user", "name": user["name"],
                "first_name": user["first_name"], "last_name": user["last_name"],
                "phone": auth.mask_phone(user["phone"]) if user["phone"] else None,
                "phone_verified": bool(user["phone_verified"]),
                "email": user["email"], "status": user["status"], "theme": user["theme"],
                "has_password": bool(user["password_hash"]),
                "created": user["created"], "last_login": user["last_login"],
                "notify_opt_in": bool(user["notify_opt_in"]),
                "notifications_live": settings.admin.notify_enabled, "notify_time": settings.admin.notify_time}

    @app.get("/api/me")
    def me(user: dict = Depends(current_user)):
        return me_payload(user)

    @app.put("/api/me/notifications")
    def set_notifications(pref: NotifyPref, user: dict = Depends(current_user)):
        store.update_user(user["id"], notify_opt_in=int(pref.opt_in))
        return {"notify_opt_in": pref.opt_in}

    @app.post("/api/me/password")
    def change_password(req: PasswordChange, response: Response, user: dict = Depends(current_user)):
        # Accounts that only ever used Google or WhatsApp codes have no password yet and may set one.
        if user["password_hash"] and not auth.verify_password(req.current_password, user["password_hash"]):
            raise HTTPException(401, "Current password is wrong")
        try:
            accounts.check_new_password(req.new_password, req.confirm_password, email=user["email"], phone=user["phone"])
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        store.update_user(user["id"], password_hash=auth.hash_password(req.new_password))
        store.delete_user_sessions(user["id"])   # sign out other devices
        set_session(response, user["id"])
        return {"ok": True}

    @app.get("/api/me/today")
    def my_today(user: dict = Depends(current_user)):
        out = shared_today()
        return out if settings.admin.performance_for_participants else redact_stats(out)

    def shared_today():
        # Market data only: every participant gets the same pick for the session.
        try:
            return advisor.today()
        except BudgetExceeded as exc:
            raise HTTPException(402, str(exc))
        except ProviderError:
            raise HTTPException(502, "Market data is unavailable right now. Please try again shortly.")
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    # ---- app shell (participants and admins) --------------------------------
    regime_service = RegimeService(settings, research, calendar=service.calendar)
    current_viewer = viewer.register(
        app, settings=settings, store=store, service=service, research=research,
        regime=regime_service, current_user=current_user,
        admin_principal=admin_principal, shared_today=shared_today)["current_viewer"]

    # ---- participant: market tool ---------------------------------------
    @app.get("/api/options")
    def options(v: dict = Depends(current_viewer)):
        # Only offer instruments some strategy actually trades; free-typed symbols only make sense
        # when there are generic strategies (no fixed underlying).
        strategies = list(settings.strategies.values())
        generic = [st for st in strategies if not st.underlyings]
        instruments = []
        for i in settings.instruments:
            trading = [st for st in strategies if i["key"] in st.underlyings] + generic
            if trading:
                instruments.append({"key": i["key"], "label": i["label"],
                                    "strategies": [{"name": st.name, "horizons": st.horizons,
                                                    "active_days": st.active_days} for st in trading]})
        return {
            "instruments": instruments,
            "any_symbol": bool(generic),
            "horizons": [{"key": "1d", "label": "1 Day"}, {"key": "1w", "label": "1 Week"},
                         {"key": "1m", "label": "1 Month"}],
            "strategies": [{"id": s.id, "name": s.name, "category": s.category, "horizons": s.horizons}
                           for s in settings.strategies.values()],
        }

    @app.post("/api/recommend")
    def recommend(req: RecommendRequest, request: Request, x_admin_token: str = Header(default="")):
        is_admin = admin_principal(request) is not None
        user = None if is_admin else current_user(request)
        if not SYMBOL_RE.match(req.instrument):
            raise HTTPException(422, "instrument must be a plain symbol like NIFTY50 or RELIANCE")
        try:
            # Bypassing the cache costs money, so only the admin may force a fresh analysis.
            return service.recommend(req.instrument, req.horizon, force_refresh=req.force_refresh and is_admin,
                                     quota_user=None if is_admin else user["id"])
        except BudgetExceeded as exc:
            raise HTTPException(402, str(exc))
        except QuotaExceeded as exc:
            raise HTTPException(429, str(exc))
        except ProviderError:
            raise HTTPException(502, "Market data is unavailable for that instrument right now.")
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    # ---- admin accounts & sign-in -----------------------------------------
    @app.post("/api/admin/auth/login")
    def admin_login(req: AdminLogin, request: Request, response: Response):
        ip = client_ip(request)
        email = (req.email or "").strip().lower()
        if not admin_limiter.hit(f"ip:{ip}") or not admin_limiter.hit(f"email:{email}"):
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        row = store.get_admin_by_email(email)
        if row is None and "@" not in email:
            try:
                row = store.get_admin_by_phone(auth.normalize_phone(email))
            except ValueError:
                row = None
        ok = auth.verify_password(req.password, row["password_hash"] if row else None)
        if not (ok and row and row["active"]):
            raise HTTPException(401, "Wrong email or password")
        admin_limiter.reset(f"email:{email}")
        set_admin_session(response, row["id"])
        return {"ok": True}

    @app.post("/api/admin/auth/logout")
    def admin_logout(request: Request, response: Response):
        token = request.cookies.get(ADMIN_COOKIE)
        if token:
            store.delete_admin_session(token)
        response.delete_cookie(ADMIN_COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/admin/auth/accept-invite")
    def admin_accept_invite(req: InviteAccept, request: Request, response: Response):
        if not admin_limiter.hit(f"invite:{client_ip(request)}"):
            raise HTTPException(429, "Too many attempts. Try again later.")
        if len(req.password) < ADMIN_MIN_PASSWORD:
            raise HTTPException(422, f"Admin passwords must be at least {ADMIN_MIN_PASSWORD} characters")
        admin_id = store.consume_admin_invite(req.token)
        if not admin_id:
            raise HTTPException(400, "This invite link is invalid or has expired. Ask the master admin for a new one.")
        store.update_admin(admin_id, password_hash=auth.hash_password(req.password))
        store.delete_admin_sessions(admin_id)
        set_admin_session(response, admin_id)
        return {"ok": True}

    @app.get("/api/admin/me")
    def admin_me(principal: dict = Depends(require_admin)):
        row = store.get_admin(principal["id"]) if principal["id"] is not None else None
        return {**principal, "theme": row["theme"] if row else "system"}

    @app.post("/api/admin/me/password")
    def admin_change_password(req: PasswordChange, response: Response, principal: dict = Depends(require_admin)):
        if principal["via"] != "session":
            raise HTTPException(409, "Sign in with your admin account (not the admin token) to change a password")
        row = store.get_admin(principal["id"])
        if row["password_hash"] and not auth.verify_password(req.current_password, row["password_hash"]):
            raise HTTPException(401, "Current password is wrong")
        if len(req.new_password) < ADMIN_MIN_PASSWORD:
            raise HTTPException(422, f"Admin passwords must be at least {ADMIN_MIN_PASSWORD} characters")
        store.update_admin(row["id"], password_hash=auth.hash_password(req.new_password))
        store.delete_admin_sessions(row["id"])
        set_admin_session(response, row["id"])
        return {"ok": True}

    def issue_admin_invite(request: Request, admin_id: int) -> str:
        token = auth.new_token()
        store.create_admin_invite(admin_id, token, auth.INVITE_TTL_S)
        return f"{public_base(request)}/admin/invite#{token}"

    @app.get("/api/admin/admins", dependencies=[Depends(require_master)])
    def list_admins():
        return {"admins": store.list_admins(), "google": oauth.configured()}

    @app.post("/api/admin/admins", dependencies=[Depends(require_master)], status_code=201)
    def add_admin(a: NewAdmin, request: Request):
        try:
            email = oauth.normalize_email(a.email)
            admin_id = store.create_admin(email, "admin", name=a.name.strip()[:80])
        except ValueError as exc:
            raise HTTPException(409 if "exists" in str(exc) else 422, str(exc))
        return {"id": admin_id, "email": email, "invite_url": issue_admin_invite(request, admin_id)}

    def _sub_admin(admin_id: int) -> dict:
        row = store.get_admin(admin_id)
        if not row:
            raise HTTPException(404, "Unknown admin")
        if row["role"] == "master":
            raise HTTPException(409, "The master admin cannot be changed here")
        return row

    @app.post("/api/admin/admins/{admin_id}/invite", dependencies=[Depends(require_master)])
    def reinvite_admin(admin_id: int, request: Request):
        _sub_admin(admin_id)
        store.update_admin(admin_id, password_hash=None)
        store.delete_admin_sessions(admin_id)
        return {"invite_url": issue_admin_invite(request, admin_id)}

    @app.patch("/api/admin/admins/{admin_id}", dependencies=[Depends(require_master)])
    def patch_admin(admin_id: int, active: bool = Body(..., embed=True)):
        _sub_admin(admin_id)
        store.update_admin(admin_id, active=int(active))
        if not active:
            store.delete_admin_sessions(admin_id)
        return {"ok": True}

    @app.delete("/api/admin/admins/{admin_id}", dependencies=[Depends(require_master)])
    def delete_admin(admin_id: int):
        _sub_admin(admin_id)
        store.delete_admin(admin_id)
        return {"deleted": admin_id}

    # ---- Google sign-in (pre-approved emails only) -----------------------
    google_limiter = auth.RateLimiter(30, 15 * 60)

    @app.get("/api/auth/config")
    def auth_config():
        return {"google": oauth.configured(), "whatsapp_code": code_login_enabled(),
                "registration": settings.admin.registration_open, "whatsapp_verification": ctx.otp.provider is not None}

    @app.get("/auth/google/start", include_in_schema=False)
    def google_start(request: Request, role: str = "participant"):
        role = "admin" if role == "admin" else "participant"
        back = "/admin" if role == "admin" else "/login"
        if not oauth.configured():
            return RedirectResponse(f"{back}?error=google_not_configured", status_code=303)
        url, cookie = oauth.start(f"{public_base(request)}/auth/google/callback", role)
        resp = RedirectResponse(url, status_code=303)
        resp.set_cookie(oauth.STATE_COOKIE, cookie, max_age=oauth.STATE_TTL_S, httponly=True,
                        secure=auth.cookie_secure(), samesite="lax", path="/auth/google")
        return resp

    @app.get("/auth/google/callback", include_in_schema=False)
    def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
        cookie = request.cookies.get(oauth.STATE_COOKIE)
        role = "participant"
        try:
            if not google_limiter.hit(client_ip(request)):
                raise oauth.OAuthError("too many sign-in attempts — try again later")
            if error:
                raise oauth.OAuthError("sign-in was cancelled")
            email, _name, role = oauth.finish(code, state, cookie, f"{public_base(request)}/auth/google/callback")
        except oauth.OAuthError as exc:
            log.info("google sign-in refused: %s", exc)
            target = "/admin" if (cookie and '"role":"admin"' in _peek(cookie)) else "/login"
            resp = RedirectResponse(f"{target}?error=google_failed", status_code=303)
            resp.delete_cookie(oauth.STATE_COOKIE, path="/auth/google")
            return resp
        if role == "admin":
            row = store.get_admin_by_email(email)
            if row and row["active"]:
                resp = RedirectResponse("/admin", status_code=303)
                set_admin_session(resp, row["id"])
            else:
                resp = RedirectResponse("/admin?error=not_admin", status_code=303)
        else:
            user = store.get_user_by_email(email)
            if user and user["active"]:
                resp = RedirectResponse("/", status_code=303)
                store.update_user(user["id"], last_login=today_ist())
                set_session(resp, user["id"])
            else:
                resp = RedirectResponse("/login?error=not_registered", status_code=303)
        resp.delete_cookie(oauth.STATE_COOKIE, path="/auth/google")
        return resp

    # ---- admin: settings & usage ----------------------------------------
    @app.get("/api/admin/settings", dependencies=[Depends(require_admin)])
    def get_settings():
        return {
            "settings": settings.admin.model_dump(),
            "models": [m.model_dump() for m in settings.models.values()],
            "engine_now": _safe_engine(service),
            "providers": list(service.router.providers),
            "strategies_loaded": len(settings.strategies),
        }

    @app.put("/api/admin/settings", dependencies=[Depends(require_master)])
    def put_settings(changes: dict = Body(...)):
        changes = {k: v for k, v in changes.items() if k in AdminSettings.model_fields}
        try:
            new = settings.update_admin(changes)
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, str(exc))
        if {"active_model", "effort", "portfolio_benchmark"} & changes.keys():
            store.cache_clear()
        return {"settings": new.model_dump()}

    @app.get("/api/admin/usage", dependencies=[Depends(require_admin)])
    def usage():
        summary = store.usage_summary()
        summary["budget_usd"] = settings.admin.monthly_budget_usd
        return summary

    # ---- admin: strategies ------------------------------------------------
    @app.get("/api/admin/strategies", dependencies=[Depends(require_admin)])
    def list_strategies():
        return {"strategies": [st.model_dump() for st in settings.strategies.values()]}

    @app.post("/api/admin/strategies", dependencies=[Depends(require_admin)], status_code=201)
    def create_strategy(strategy: Strategy):
        try:
            saved = settings.save_strategy(strategy)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        store.cache_clear()
        return {"strategy": saved.model_dump()}

    @app.put("/api/admin/strategies/{strategy_id}", dependencies=[Depends(require_admin)])
    def update_strategy(strategy_id: str, strategy: Strategy):
        try:
            saved = settings.save_strategy(strategy, original_id=strategy_id)
        except KeyError:
            raise HTTPException(404, f"Unknown strategy {strategy_id!r}")
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        store.cache_clear()
        return {"strategy": saved.model_dump()}

    @app.delete("/api/admin/strategies/{strategy_id}", dependencies=[Depends(require_admin)])
    def delete_strategy(strategy_id: str):
        try:
            settings.delete_strategy(strategy_id)
        except KeyError:
            raise HTTPException(404, f"Unknown strategy {strategy_id!r}")
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        store.cache_clear()
        return {"deleted": strategy_id}

    @app.post("/api/admin/strategies/import", dependencies=[Depends(require_admin)])
    async def import_strategy(file: UploadFile = File(...)):
        """Turn a Tradetron export into a draft for the admin to review; nothing is saved here."""
        raw = await file.read(2_000_001)
        try:
            data, sha = load_export(raw)
            result = analyse_tradetron(data)
        except TradetronError as exc:
            raise HTTPException(422, str(exc))
        imports = settings.data_dir / "imports"
        imports.mkdir(exist_ok=True)
        (imports / f"{sha}.json").write_bytes(raw)          # keep the original for audit / re-translation
        draft = result["draft"]
        draft["source"] = {"format": data.get("_format"), "original_name": data.get("name"), "sha256": sha,
                           "imported": today_ist()}
        existing = next((st for st in settings.strategies.values()
                         if (st.source or {}).get("original_name") == data.get("name") or st.id == draft["id"]), None)
        warnings = result["warnings"]
        if existing:
            kept = ("description", "ideal_conditions", "avoid_conditions", "risk_notes", "horizons", "category")
            draft = {**draft, **{k: getattr(existing, k) for k in kept}, "id": existing.id}
            draft["ideal_conditions"] = existing.ideal_conditions.model_dump()
            warnings = [w for w in warnings if not w.startswith("Ideal market conditions")]
            warnings.insert(0, f"Updates the existing strategy '{existing.name}': the logic and underlyings "
                               "come from this file; your reviewed conditions are kept.")
        try:
            Strategy(**draft)
        except ValidationError as exc:
            raise HTTPException(422, f"Imported strategy is invalid: {exc}")
        return {"draft": draft, "warnings": warnings, "existing_id": existing.id if existing else None,
                "file": file.filename}

    @app.post("/api/admin/strategies/reload", dependencies=[Depends(require_admin)])
    def reload_strategies():
        try:
            loaded = settings.reload_strategies()
        except (ValueError, ValidationError, OSError) as exc:
            raise HTTPException(422, f"Strategy files invalid: {exc}")
        store.cache_clear()
        return {"loaded": sorted(loaded)}

    # ---- admin: participants ----------------------------------------------
    @app.get("/api/admin/participants", dependencies=[Depends(require_admin)])
    def list_participants():
        return {"participants": store.list_users()}

    def _create_participant(request: Request, name: str, phone: str | None, email: str | None) -> dict:
        name = re.sub(r"\s+", " ", name or "").strip()[:80]
        if not name:
            raise ValueError("Name is required")
        phone = auth.normalize_phone(phone) if (phone or "").strip() else None
        email = oauth.normalize_email(email) if (email or "").strip() else None
        if not (phone or email):
            raise ValueError("Give a WhatsApp number, a Google email, or both")
        user_id = store.create_user(name, phone, email)
        # Phone users get a password invite link; email users just "Sign in with Google".
        return {"id": user_id, "name": name, "phone": phone, "email": email,
                "invite_url": issue_invite(request, user_id) if phone else None}

    @app.post("/api/admin/participants", status_code=201)
    def add_participant(p: NewParticipant, request: Request, principal: dict = Depends(require_admin)):
        try:
            created = _create_participant(request, p.name, p.phone, p.email)
            store.audit(principal, "user.create", created["id"], {})
            return created
        except ValueError as exc:
            raise HTTPException(409 if "exists" in str(exc) else 422, str(exc))

    @app.post("/api/admin/participants/import", dependencies=[Depends(require_admin)])
    def import_participants(request: Request, csv_text: str = Body(..., embed=True)):
        created, errors = [], []
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        fields = {f.strip().lower() for f in (reader.fieldnames or [])}
        if "name" not in fields or not ({"phone", "email"} & fields):
            raise HTTPException(422, "CSV needs a header row with 'name' and 'phone' and/or 'email' columns")
        for line, row in enumerate(reader, start=2):
            if line > 1001:
                errors.append({"line": line, "error": "Stopped: max 1000 participants per import"})
                break
            row = {k.strip().lower(): (v or "") for k, v in row.items() if k}
            try:
                created.append(_create_participant(request, row.get("name", ""), row.get("phone"), row.get("email")))
            except ValueError as exc:
                errors.append({"line": line, "error": str(exc)})
        return {"created": created, "errors": errors}

    @app.post("/api/admin/participants/{user_id}/invite")
    def reinvite(user_id: int, request: Request, principal: dict = Depends(require_admin)):
        user = store.get_user(user_id)
        if not user:
            raise HTTPException(404, "Unknown participant")
        if not user["phone"]:
            raise HTTPException(409, "This participant signs in with Google. Add a phone number to give them a password login.")
        store.update_user(user_id, password_hash=None)
        store.delete_user_sessions(user_id)
        store.audit(principal, "user.reinvite", user_id, {})
        return {"invite_url": issue_invite(request, user_id)}

    @app.patch("/api/admin/participants/{user_id}")
    def patch_participant(user_id: int, patch: ParticipantPatch, principal: dict = Depends(require_admin)):
        if not store.get_user(user_id):
            raise HTTPException(404, "Unknown participant")
        fields = {}
        if patch.active is not None:
            fields["active"] = int(patch.active)
            if not patch.active:
                store.delete_user_sessions(user_id)
        if patch.name:
            fields["name"] = patch.name.strip()[:80]
        try:
            if patch.email is not None:
                fields["email"] = oauth.normalize_email(patch.email) if patch.email.strip() else None
            if patch.phone is not None:
                fields["phone"] = auth.normalize_phone(patch.phone) if patch.phone.strip() else None
            current = store.get_user(user_id)
            if not ((fields.get("email", current["email"])) or (fields.get("phone", current["phone"]))):
                raise ValueError("A participant needs a phone number or an email")
            if "phone" in fields and fields["phone"] != current["phone"]:
                fields["phone_verified"] = 0
            store.update_user(user_id, **fields)
        except ValueError as exc:
            raise HTTPException(409 if "already" in str(exc) else 422, str(exc))
        store.audit(principal, "user.update", user_id, accounts._redact({k: v for k, v in fields.items()}))
        return {"ok": True}

    @app.delete("/api/admin/participants/{user_id}")
    def delete_participant(user_id: int, principal: dict = Depends(require_master)):
        if not store.get_user(user_id):
            raise HTTPException(404, "Unknown participant")
        store.delete_user(user_id)   # cascades to sessions, quotas, logs
        store.audit(principal, "user.delete", user_id, {})
        return {"deleted": user_id}

    # ---- admin: expiry calendar --------------------------------------------
    @app.get("/api/admin/expiries", dependencies=[Depends(require_admin)])
    def expiries():
        if service.calendar is None:
            return {"groww_configured": False, "underlyings": [], "disabled": True}
        return service.calendar.status()

    @app.post("/api/admin/expiries/refresh", dependencies=[Depends(require_admin)])
    def refresh_expiries():
        if service.calendar is None:
            raise HTTPException(409, "Expiry calendar is disabled")
        result = service.calendar.refresh()
        store.cache_clear()
        return result

    # ---- admin: notifications --------------------------------------------
    @app.get("/api/admin/notifications", dependencies=[Depends(require_admin)])
    def notifications():
        a = settings.admin
        return {"aisensy_configured": jobs.aisensy.configured, "enabled": a.notify_enabled,
                "notify_time": a.notify_time, "prepare_lead_minutes": a.prepare_lead_minutes,
                "weekdays_only": a.notify_weekdays_only, "holidays": a.market_holidays,
                "campaign": a.aisensy_campaign, "otp_campaign": a.aisensy_otp_campaign,
                "opted_in": len(store.opted_in_users()),
                "recent": store.recent_notifications(), "jobs": store.recent_jobs()}

    @app.post("/api/admin/notifications/test-code", dependencies=[Depends(require_master)])
    def test_login_code(phone: str = Body(..., embed=True)):
        try:
            phone = auth.normalize_phone(phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if not settings.admin.aisensy_otp_campaign:
            raise HTTPException(409, "Set the login-code campaign name first")
        ok, detail = send_login_code(jobs.aisensy, settings.admin.aisensy_otp_campaign, phone, "Admin test", "123456")
        store.log_notification(None, today_ist(), "test-code-sent" if ok else "test-code-failed", detail)
        return {"ok": ok, "detail": detail}

    @app.post("/api/admin/notifications/test", dependencies=[Depends(require_master)])
    def notification_test(phone: str = Body(..., embed=True)):
        try:
            phone = auth.normalize_phone(phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        ok, detail = jobs.send_test(phone)
        return {"ok": ok, "detail": detail}

    @app.post("/api/admin/jobs/{kind}/run", dependencies=[Depends(require_master)], status_code=202)
    def run_job(kind: str, background: BackgroundTasks):
        if kind not in ("prepare", "send"):
            raise HTTPException(404, "Unknown job")
        background.add_task(jobs.run, kind)   # send skips anyone already notified today
        return {"started": kind}

    research_routes.register(app, research, require_admin, require_master)
    selector_routes.register(app, selector, require_admin, require_master)
    regime_routes.register(app, regime_service, current_user, require_admin)

    # ---- web UI ---------------------------------------------------------
    pages = {"/": "index.html", "/login": "login.html", "/register": "register.html", "/forgot": "forgot.html",
             "/invite": "invite.html", "/admin": "admin.html",
             "/admin/invite": "invite.html", "/admin/research": "research.html"}
    for route, page in pages.items():
        app.add_api_route(route, _page(page), include_in_schema=False)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def _page(name: str):
    def handler():
        return FileResponse(STATIC / name)
    return handler


def _env(*names: str) -> str:
    for n in names:
        v = os.environ.get(n, "").strip()
        if v:
            return v
    return ""


def bootstrap_master_admin(store: Store) -> None:
    """Create the administrator from environment variables on start-up. Nothing is hard-coded.

    MASTER_ADMIN_EMAIL (or ADMIN_EMAIL)              the administrator's email
    MASTER_ADMIN_PHONE (or ADMIN_PHONE)              optional mobile number; also accepted at sign-in
    ADMIN_INITIAL_PASSWORD (or MASTER_ADMIN_PASSWORD) the initial password, 12+ characters

    The account is created only when no admin with that email exists, so restarts never create
    duplicates. If a different master admin already exists it is kept and this one is added as a
    second master. The password is only applied when the account has none yet, or once with
    MASTER_ADMIN_PASSWORD_RESET=1 (to recover a forgotten password; remove it afterwards).
    """
    email = oauth.normalize_email(_env("MASTER_ADMIN_EMAIL", "ADMIN_EMAIL")) if _env("MASTER_ADMIN_EMAIL", "ADMIN_EMAIL") else ""
    password = _env("ADMIN_INITIAL_PASSWORD", "MASTER_ADMIN_PASSWORD")
    raw_phone = _env("MASTER_ADMIN_PHONE", "ADMIN_PHONE")
    if password and len(password) < ADMIN_MIN_PASSWORD:
        raise RuntimeError(f"ADMIN_INITIAL_PASSWORD must be at least {ADMIN_MIN_PASSWORD} characters")
    phone = None
    if raw_phone:
        try:
            phone = auth.normalize_phone(raw_phone)
        except ValueError:
            raise RuntimeError("MASTER_ADMIN_PHONE is not a valid mobile number")
    row = store.get_admin_by_email(email) if email else store.master_admin()
    if row is None:
        if not email:
            return
        if phone and store.get_admin_by_phone(phone):
            phone = None   # never let two admins share a sign-in number
            log.warning("MASTER_ADMIN_PHONE already belongs to another admin; it was not attached")
        admin_id = store.create_admin(email, "master", name="Administrator",
                                      password_hash=auth.hash_password(password) if password else None)
        if phone:
            store.update_admin(admin_id, phone=phone)
        log.info("administrator account created from environment variables")
        return
    if phone and not row["phone"]:
        other = store.get_admin_by_phone(phone)
        if other is None or other["id"] == row["id"]:
            store.update_admin(row["id"], phone=phone)
    if password and (not row["password_hash"] or os.environ.get("MASTER_ADMIN_PASSWORD_RESET") == "1"):
        store.update_admin(row["id"], password_hash=auth.hash_password(password))
        store.delete_admin_sessions(row["id"])
        log.info("administrator password set from ADMIN_INITIAL_PASSWORD")


def _peek(cookie: str) -> str:
    """Decode (without trusting) the state cookie body, only to pick the error page."""
    import base64
    try:
        body = cookie.split(".", 1)[0]
        return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode()
    except (ValueError, UnicodeDecodeError):
        return ""


def _admin_token() -> str:
    # Strip whitespace/newlines that sneak in when pasting into a dashboard.
    return os.environ.get("ADMIN_TOKEN", "").strip()


def _is_admin(token: str) -> bool:
    expected = _admin_token()
    token = (token or "").strip()
    return bool(expected) and bool(token) and hmac.compare_digest(token.encode(), expected.encode())


def _safe_engine(service: RecommendationService) -> dict:
    try:
        return service.resolve_engine()
    except BudgetExceeded as exc:
        return {"engine": "blocked", "model": None, "budget_exceeded": True,
                "month_spend_usd": round(service.store.month_spend(), 4), "note": str(exc)}


app = create_app() if os.environ.get("SR_NO_AUTOAPP") != "1" else None
