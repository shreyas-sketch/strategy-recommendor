"""Self-registration with WhatsApp phone verification, password reset, profile, theme, and the
admin console's user management.

Roles come from which table an account lives in: `users` are participants ("User" role), `admins`
are the Admin role (master or sub-admin). No endpoint writes a role, so a user cannot promote
themselves; every admin route is guarded on the server by `require_admin` / `require_master`.

WhatsApp codes go through AiSensy (the provider the app already uses) with the login-code template.
Codes are 6 digits, stored as keyed hashes, expire after 5 minutes, work once, lock after 5 wrong
tries, and are rate-limited per phone and per IP. If no provider is configured, the endpoints answer
503 with a clear message (or, outside production only, OTP_DEV_LOG=1 writes codes to the server log).
"""

from __future__ import annotations

import logging
import os
import re
from types import SimpleNamespace

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from . import auth, oauth
from .config import IS_PRODUCTION
from .notify import send_login_code
from .store import THEMES, USER_STATUSES

log = logging.getLogger("app.accounts")

OTP_TTL_S = 300
OTP_MAX_ATTEMPTS = 5
TICKET_TTL_S = 15 * 60
NAME_RE = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ .'\-])*$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PhoneBody(_Strict):
    phone: str


class PhoneCode(_Strict):
    phone: str
    code: str


class Registration(_Strict):
    first_name: str
    last_name: str
    email: str
    phone: str
    password: str
    confirm_password: str
    ticket: str


class ForgotBody(_Strict):
    identifier: str


class ResetBody(_Strict):
    identifier: str
    code: str
    new_password: str
    confirm_password: str


class ProfilePatch(_Strict):
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None


class ThemeBody(_Strict):
    theme: str


class AdminUserPatch(_Strict):
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    phone: str | None = None
    status: str | None = None


# ---- validation -------------------------------------------------------------
def clean_name(raw: str | None, field: str) -> str:
    name = re.sub(r"\s+", " ", raw or "").strip()
    if not name:
        raise ValueError(f"{field} is required")
    if len(name) > 50:
        raise ValueError(f"{field} must be 50 characters or fewer")
    if not NAME_RE.match(name):
        raise ValueError(f"{field} can only contain letters, spaces, apostrophes, dots and hyphens")
    return name


def check_new_password(password: str, confirm: str | None = None, *, email: str | None = None,
                       phone: str | None = None) -> None:
    auth.validate_password(password)
    if not (re.search(r"[^\W\d_]", password) and re.search(r"\d", password)):
        raise ValueError("Use at least one letter and one number in your password")
    if confirm is not None and password != confirm:
        raise ValueError("Passwords do not match")
    digits = re.sub(r"\D", "", password)
    if (email and password.lower() == email.lower()) or (phone and digits and len(digits) >= 8
                                                         and phone.endswith(digits)):
        raise ValueError("Choose a password that is not your email or phone number")


def find_user(store, identifier: str) -> dict | None:
    ident = (identifier or "").strip()
    if "@" in ident:
        try:
            return store.get_user_by_email(oauth.normalize_email(ident))
        except ValueError:
            return None
    try:
        return store.get_user_by_phone(auth.normalize_phone(ident))
    except ValueError:
        return None


STATUS_MESSAGES = {
    "pending": "Your account is waiting for an admin to approve it. You'll be able to sign in once it's approved.",
    "inactive": "This account has been deactivated. Contact the admin to reactivate it.",
    "suspended": "This account is suspended. Contact the admin.",
}


class OtpSender:
    """WhatsApp delivery of 6-digit codes. AiSensy in production; a log line in local development."""

    def __init__(self, jobs, settings):
        self.jobs, self.settings = jobs, settings

    @property
    def provider(self) -> str | None:
        if self.jobs.aisensy.configured and self.settings.admin.aisensy_otp_campaign:
            return "aisensy"
        if os.environ.get("OTP_DEV_LOG") == "1" and not IS_PRODUCTION:
            return "dev-log"
        return None

    def send(self, phone: str, name: str, code: str) -> tuple[bool, str]:
        if self.provider == "aisensy":
            return send_login_code(self.jobs.aisensy, self.settings.admin.aisensy_otp_campaign, phone, name, code)
        if self.provider == "dev-log":
            log.warning("OTP_DEV_LOG: code for %s is %s (development only)", auth.mask_phone(phone), code)
            return True, "dev-log"
        return False, "no WhatsApp provider configured"


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    """ctx: store, settings, jobs, advisor, current_user, require_admin, require_master, set_session,
    client_ip, issue_invite, login_limiter, today_ist."""
    store, settings = ctx.store, ctx.settings
    otp = OtpSender(ctx.jobs, settings)
    ctx.otp = otp
    send_limiter = auth.RateLimiter(3, 15 * 60)        # codes sent per phone and purpose
    send_ip_limiter = auth.RateLimiter(10, 15 * 60)    # code requests per IP
    verify_limiter = auth.RateLimiter(20, 15 * 60)     # code checks per IP (per-code lock is 5 tries)
    register_limiter = auth.RateLimiter(10, 60 * 60)   # account creations per IP

    def _digest(purpose: str, phone: str, code: str) -> str:
        return auth.code_digest(f"{purpose}:{phone}:{code}")

    def _phone(raw: str) -> str:
        try:
            return auth.normalize_phone(raw)
        except ValueError as exc:
            raise HTTPException(422, str(exc))

    def _need_provider() -> None:
        if not otp.provider:
            raise HTTPException(503, "WhatsApp verification isn't set up yet. Ask the admin to configure the "
                                     "AiSensy API key and the login-code campaign.")

    def _send_code(request: Request, purpose: str, phone: str, name: str, user_id: int | None = None) -> None:
        if not send_ip_limiter.hit(ctx.client_ip(request)) or not send_limiter.hit(f"{purpose}:{phone}"):
            raise HTTPException(429, "Too many codes requested. Wait 15 minutes and try again.")
        code = f"{auth.secrets.randbelow(1_000_000):06d}"
        store.put_phone_otp(purpose, phone, _digest(purpose, phone, code), OTP_TTL_S)
        ok, detail = otp.send(phone, name, code)
        store.log_notification(user_id, ctx.today_ist(), f"{purpose.split(':')[0]}-code-{'sent' if ok else 'failed'}", detail)
        if not ok:
            log.warning("verification code send failed for %s: %s", auth.mask_phone(phone), detail)

    def _check_code(request: Request, purpose: str, phone: str, code: str) -> bool:
        if not verify_limiter.hit(ctx.client_ip(request)):
            raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
        code = re.sub(r"\D", "", code or "")
        return len(code) == 6 and store.check_phone_otp(purpose, phone, _digest(purpose, phone, code), OTP_MAX_ATTEMPTS)

    # ---- registration ------------------------------------------------------
    def _registration_allowed() -> None:
        if not settings.admin.registration_open:
            raise HTTPException(403, "New sign-ups are closed right now. Ask the admin for an invite.")

    @app.post("/api/auth/register/start")
    def register_start(body: PhoneBody, request: Request):
        _registration_allowed()
        _need_provider()
        phone = _phone(body.phone)
        # Already-registered numbers get no code, but the same answer, so the form can't probe who is a member.
        if not store.get_user_by_phone(phone):
            _send_code(request, "register", phone, "there")
        elif not send_ip_limiter.hit(ctx.client_ip(request)):
            raise HTTPException(429, "Too many codes requested. Wait 15 minutes and try again.")
        return {"ok": True, "expires_in": OTP_TTL_S,
                "message": "We've sent a 6-digit code on WhatsApp. It expires in 5 minutes. "
                           "Already have an account with this number? Sign in or reset your password instead."}

    @app.post("/api/auth/register/verify")
    def register_verify(body: PhoneCode, request: Request):
        _registration_allowed()
        phone = _phone(body.phone)
        if not _check_code(request, "register", phone, body.code):
            raise HTTPException(401, "That code is wrong or has expired. Request a new one.")
        ticket = auth.new_token()
        store.put_phone_ticket("register", phone, ticket, TICKET_TTL_S)
        return {"ok": True, "ticket": ticket, "phone": auth.mask_phone(phone)}

    @app.post("/api/auth/register", status_code=201)
    def register_account(body: Registration, request: Request, response: Response):
        _registration_allowed()
        if not register_limiter.hit(ctx.client_ip(request)):
            raise HTTPException(429, "Too many sign-ups from this network. Try again later.")
        try:
            first = clean_name(body.first_name, "First name")
            last = clean_name(body.last_name, "Last name")
            email = oauth.normalize_email(body.email)
            phone = auth.normalize_phone(body.phone)
            check_new_password(body.password, body.confirm_password, email=email, phone=phone)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        if store.get_user_by_email(email) or store.get_user_by_phone(phone):
            raise HTTPException(409, "An account with this email or phone number already exists. "
                                     "Sign in, or use “Forgot password”.")
        if not store.consume_phone_ticket("register", phone, body.ticket):
            raise HTTPException(400, "Phone verification has expired. Verify your WhatsApp number again.")
        status = "pending" if settings.admin.registration_requires_approval else "active"
        try:
            user_id = store.create_user(f"{first} {last}", phone, email, first_name=first, last_name=last,
                                        password_hash=auth.hash_password(body.password), phone_verified=True,
                                        status=status, registered_via="self")
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        if status == "active":
            store.update_user(user_id, last_login=ctx.today_ist())
            ctx.set_session(response, user_id)
        return {"ok": True, "status": status, "message": STATUS_MESSAGES.get(status, "Welcome!")}

    # ---- forgot / reset password (WhatsApp code to the account's phone) -------
    @app.post("/api/auth/password/forgot")
    def forgot_password(body: ForgotBody, request: Request):
        _need_provider()
        user = find_user(store, body.identifier)
        if user and user["phone"] and user["status"] not in ("suspended",):
            _send_code(request, "reset", user["phone"], user["first_name"] or user["name"], user["id"])
        elif not send_ip_limiter.hit(ctx.client_ip(request)):
            raise HTTPException(429, "Too many codes requested. Wait 15 minutes and try again.")
        return {"ok": True, "message": "If an account matches, a 6-digit reset code is on its way to its WhatsApp "
                                       "number. It expires in 5 minutes. No phone on your account? Ask the admin "
                                       "for a reset link."}

    @app.post("/api/auth/password/reset")
    def reset_password(body: ResetBody, request: Request, response: Response):
        user = find_user(store, body.identifier)
        phone = user["phone"] if user else "none"
        ok = bool(user and user["phone"]) and _check_code(request, "reset", phone, body.code)
        if not ok:
            raise HTTPException(401, "That code is wrong or has expired. Request a new one.")
        try:
            check_new_password(body.new_password, body.confirm_password, email=user["email"], phone=user["phone"])
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        store.update_user(user["id"], password_hash=auth.hash_password(body.new_password), phone_verified=1)
        store.delete_user_sessions(user["id"])           # sign out everywhere
        if user["status"] == "active":
            ctx.set_session(response, user["id"])
            return {"ok": True, "signed_in": True}
        return {"ok": True, "signed_in": False, "message": STATUS_MESSAGES.get(user["status"], "")}

    # ---- the signed-in user ---------------------------------------------------
    @app.patch("/api/me")
    def update_profile(body: ProfilePatch, user: dict = Depends(ctx.current_user)):
        fields = {}
        try:
            if body.first_name is not None:
                fields["first_name"] = clean_name(body.first_name, "First name")
            if body.last_name is not None:
                fields["last_name"] = clean_name(body.last_name, "Last name")
            if body.email is not None:
                email = oauth.normalize_email(body.email) if body.email.strip() else None
                if email is None and not user["phone"]:
                    raise ValueError("Your account needs an email or a phone number")
                fields["email"] = email
            store.update_user(user["id"], **fields)
        except ValueError as exc:
            raise HTTPException(409 if "already" in str(exc) else 422, str(exc))
        return ctx.me_payload(store.get_user(user["id"]))

    @app.put("/api/me/theme")
    def set_theme(body: ThemeBody, user: dict = Depends(ctx.current_user)):
        if body.theme not in THEMES:
            raise HTTPException(422, "Theme must be light, dark or system")
        store.update_user(user["id"], theme=body.theme)
        return {"theme": body.theme}

    @app.post("/api/me/phone/start")
    def phone_start(body: PhoneBody, request: Request, user: dict = Depends(ctx.current_user)):
        _need_provider()
        phone = _phone(body.phone)
        other = store.get_user_by_phone(phone)
        if other and other["id"] != user["id"]:
            raise HTTPException(409, "That number is already used by another account")
        _send_code(request, f"verify:{user['id']}", phone, user["first_name"] or user["name"], user["id"])
        return {"ok": True, "message": "A 6-digit code is on its way on WhatsApp. It expires in 5 minutes."}

    @app.post("/api/me/phone/verify")
    def phone_verify(body: PhoneCode, request: Request, user: dict = Depends(ctx.current_user)):
        phone = _phone(body.phone)
        if not _check_code(request, f"verify:{user['id']}", phone, body.code):
            raise HTTPException(401, "That code is wrong or has expired. Request a new one.")
        try:
            store.update_user(user["id"], phone=phone, phone_verified=1)
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        return ctx.me_payload(store.get_user(user["id"]))

    # ---- admin console: users ---------------------------------------------------
    @app.put("/api/admin/me/theme")
    def admin_theme(body: ThemeBody, principal: dict = Depends(ctx.require_admin)):
        if body.theme not in THEMES:
            raise HTTPException(422, "Theme must be light, dark or system")
        if principal["id"] is not None:
            store.update_admin(principal["id"], theme=body.theme)
        return {"theme": body.theme}

    @app.get("/api/admin/users/stats", dependencies=[Depends(ctx.require_admin)])
    def user_stats():
        stats = store.user_stats()
        stats["registration"] = {"open": settings.admin.registration_open,
                                 "requires_approval": settings.admin.registration_requires_approval,
                                 "otp_provider": otp.provider}
        return stats

    @app.get("/api/admin/users", dependencies=[Depends(ctx.require_admin)])
    def list_users(q: str = "", status: str = "", verified: str = "", page: int = 1, per_page: int = 25,
                   sort: str = "newest"):
        return store.search_users(q[:100], status, verified, page, per_page, sort)

    def _user_or_404(user_id: int) -> dict:
        row = store.user_public(user_id)
        if not row:
            raise HTTPException(404, "Unknown user")
        return row

    @app.get("/api/admin/users/{user_id}", dependencies=[Depends(ctx.require_admin)])
    def get_user(user_id: int):
        return {"user": _user_or_404(user_id), "audit": store.audit_log(50, target_user_id=user_id)}

    @app.patch("/api/admin/users/{user_id}")
    def patch_user(user_id: int, body: AdminUserPatch, principal: dict = Depends(ctx.require_admin)):
        before = _user_or_404(user_id)
        fields: dict = {}
        try:
            if body.first_name is not None:
                fields["first_name"] = clean_name(body.first_name, "First name")
            if body.last_name is not None:
                fields["last_name"] = clean_name(body.last_name, "Last name")
            if body.email is not None:
                fields["email"] = oauth.normalize_email(body.email) if body.email.strip() else None
            if body.phone is not None:
                fields["phone"] = auth.normalize_phone(body.phone) if body.phone.strip() else None
                if fields["phone"] != before["phone"]:
                    fields["phone_verified"] = 0      # a number typed in by an admin is not verified
            if body.status is not None:
                if body.status not in USER_STATUSES:
                    raise ValueError("Status must be one of: " + ", ".join(USER_STATUSES))
                fields["status"] = body.status
            if not (fields.get("email", before["email"]) or fields.get("phone", before["phone"])):
                raise ValueError("A user needs an email or a phone number")
            store.update_user(user_id, **fields)
        except ValueError as exc:
            raise HTTPException(409 if "already" in str(exc) else 422, str(exc))
        if fields.get("status", "active") != "active":
            store.delete_user_sessions(user_id)       # deactivation/suspension takes effect immediately
        changes = {k: {"from": before.get(k), "to": v} for k, v in fields.items() if before.get(k) != v}
        if changes:
            action = f"user.status.{fields['status']}" if set(changes) == {"status"} else "user.update"
            store.audit(principal, action, user_id, _redact(changes))
        return {"user": store.user_public(user_id)}

    @app.post("/api/admin/users/{user_id}/password-reset")
    def admin_password_reset(user_id: int, request: Request, principal: dict = Depends(ctx.require_admin)):
        """A single-use link the admin passes on. The current password keeps working until the link is used;
        nobody — admins included — can ever see a password."""
        _user_or_404(user_id)
        url = ctx.issue_invite(request, user_id)
        store.audit(principal, "user.password_reset_link", user_id, {})
        return {"reset_url": url, "expires_in_days": auth.INVITE_TTL_S // 86400}

    @app.delete("/api/admin/users/{user_id}")
    def delete_user(user_id: int, principal: dict = Depends(ctx.require_master)):
        before = _user_or_404(user_id)
        store.delete_user(user_id)
        store.audit(principal, "user.delete", user_id, _redact({"email": before["email"], "phone": before["phone"],
                                                                 "name": before["name"]}))
        return {"deleted": user_id}

    @app.get("/api/admin/audit", dependencies=[Depends(ctx.require_admin)])
    def audit_log(limit: int = 100):
        return {"entries": store.audit_log(max(1, min(limit, 500)))}

    @app.get("/api/admin/today", dependencies=[Depends(ctx.require_admin)])
    def admin_today():
        """The same shared daily pick participants see, for admins using the strategy selector."""
        return ctx.user_today()


def _redact(changes: dict) -> dict:
    """Audit entries keep masked phone numbers only."""
    def mask(v):
        return auth.mask_phone(v) if isinstance(v, str) and v.isdigit() and len(v) >= 10 else v
    out = {}
    for k, v in changes.items():
        if k == "phone":
            out[k] = {kk: mask(vv) for kk, vv in v.items()} if isinstance(v, dict) else mask(v)
        else:
            out[k] = v
    return out
