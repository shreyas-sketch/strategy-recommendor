# Accounts, sign-up and the admin console

## Roles

| Role | Where the account lives | Signs in at | Can do |
|---|---|---|---|
| **User** | `users` table | `/login` | Today's pick, market check, own profile, phone, password, theme, WhatsApp opt-in |
| **Admin** (sub-admin) | `admins` table, role `admin` | `/admin` | Admin console: users, strategies, expiry calendar, audit log, research |
| **Master admin** | `admins` table, role `master` | `/admin` | Everything, plus deleting users, AI model and budget, WhatsApp settings, admins, sign-up rules |

The role comes from which table an account is in. No endpoint writes a role, so a user cannot promote themselves. Every `/api/admin/*` route checks the admin session on the server; hiding menu items in the browser is only cosmetic. Users and admins use separate cookies (`sr_session` and `sr_admin`).

The administrator comes from environment variables at start-up. Nothing about it is in the repository or the frontend:

| Variable | Meaning |
|---|---|
| `MASTER_ADMIN_EMAIL` (or `ADMIN_EMAIL`) | The administrator's email. |
| `MASTER_ADMIN_PHONE` (or `ADMIN_PHONE`) | Optional mobile number. The admin can sign in with it instead of the email. |
| `ADMIN_INITIAL_PASSWORD` (or `MASTER_ADMIN_PASSWORD`) | Initial password, 12+ characters. Stored only as a scrypt hash. |

- **No duplicates.** The account is created only when no admin with that email exists, so restarts never create a second one. If a different master admin already exists, it is kept and this email is added as another master.
- **Password applied once.** The initial password is applied only when the account has no password yet. A password changed in the app is never overwritten on restart. To recover a forgotten one, set `MASTER_ADMIN_PASSWORD_RESET=1` for one deploy, then remove it.
- **Sub-admins.** After start-up, the master adds them from **Admins**.

Admins can also sign in on the main `/login` page. If the user sign-in fails, the page tries the admin sign-in with the same email or phone and password. Admins then use the same app shell as members, with an **Admin Console** link that members never see. The admin rights still come only from the server-side admin session.

## Self-registration

1. **Details.** The user enters first name, last name, email and WhatsApp number.
2. **Phone code.** `POST /api/auth/register/start` sends a 6-digit code on WhatsApp.
3. **Verify.** `POST /api/auth/register/verify` checks the code and returns a single-use verification ticket. The ticket is valid for 15 minutes and is stored hashed.
4. **Create account.** `POST /api/auth/register` takes the password, its confirmation and the ticket, then creates the account with `phone_verified = 1`.

The account is `active` and the user is signed in straight away. If **Settings → New accounts wait for admin approval** is on, the account is `pending` instead until an admin approves it.

Sign-up can be closed with **Settings → Anyone can create an account**.

A number that is already registered gets the same "code sent" answer but no message, so the form can't be used to find out who is a member.

### Validation (on the server; the browser mirrors it)

- **Names:** 1–50 characters; letters, spaces, apostrophes, dots and hyphens only.
- **Email:** must be valid and unique; stored in lower case.
- **Phone:** digits with country code; a 10-digit number gets `91` added. Must be unique.
- **Password:**
  - 8–128 characters, with at least one letter and one number;
  - the confirmation must match;
  - cannot be the user's email or phone number.
- **Unknown fields** (for example `role`) are rejected with HTTP 422.

## WhatsApp codes (OTP)

Codes are sent through **AiSensy**, the provider the app already uses for daily messages. They use the login-code template configured on **WhatsApp → Login-code campaign**, where `{{1}}` is the code.

| Rule | Value |
|---|---|
| Length | 6 digits, from a cryptographic random source |
| Storage | Keyed HMAC, never plain text |
| Expiry | 5 minutes |
| Use | Single use |
| Wrong attempts | Locked after 5 |
| Sending limit | 3 codes per phone and purpose per 15 minutes; 10 code requests per IP per 15 minutes |
| Checking limit | 20 checks per IP per 15 minutes |
| Resend | Allowed after a 30-second countdown in the UI |

### Required configuration

| Setting | Where | Notes |
|---|---|---|
| `AISENSY_API_KEY` | Environment variable (Railway → Variables) | Secret. Never put it in the repo. |
| Login-code campaign name | Admin console → WhatsApp | An AiSensy API campaign built on an approved WhatsApp *authentication* template. |

If either setting is missing, the sign-up and forgot-password endpoints answer `503`, the pages explain that verification isn't set up yet, and the dashboard shows "WhatsApp verification codes: Not configured".

For local development only, `OTP_DEV_LOG=1` writes codes to the server log instead of sending them. The app refuses to start in production with that set.

## Signing in and passwords

**Sign-in**
- Users sign in with an email or mobile number plus password at `POST /api/auth/login`. WhatsApp code sign-in and Google sign-in still work as before.
- Failed sign-ins are limited to 10 per IP and 10 per account per 15 minutes.
- A `pending`, `inactive` or `suspended` account gets a clear reason (HTTP 403), but only after the correct password.

**Forgot password**
- `POST /api/auth/password/forgot` sends a reset code to the account's WhatsApp number.
- `POST /api/auth/password/reset` sets the new password and signs the account out everywhere.

**Admin-initiated reset**
- In a user's details panel, **Create password-reset link** issues a single-use link valid for 7 days, and the admin passes it on.
- The user's current password keeps working until the link is used.
- Nobody, admins included, can ever view a password.

**Storage**
- Passwords are hashed with scrypt (N=2¹⁴, r=8, p=1, 16-byte salt), a memory-hard key-derivation function that OWASP accepts alongside Argon2id. Existing hashes stay valid.
- Sessions and links are stored as SHA-256 hashes of random tokens.
- Cookies are `HttpOnly`, `SameSite=Lax` and `Secure` in production.
- State-changing API calls need the `X-Requested-With: fetch` header, which blocks cross-site form posts.
- Every page is served with a strict Content-Security-Policy.

## The user panel

The **Account** tab covers:
- profile (first name, last name, email);
- WhatsApp number: add, change or verify it with a code;
- password;
- theme;
- the daily WhatsApp message.

The theme can be light, dark or system. It is saved in the browser and on the account (`PUT /api/me/theme`), so it comes back after signing in on another device.

## Admin console

| View | What it shows |
|---|---|
| **Dashboard** | Total, active, inactive/suspended, pending, phone-verified and unverified users; recent sign-ups; platform status. Clicking a tile opens Users with that filter. |
| **Users** | Search by name, email, phone or ID. Filter by status and phone verification; sort; paginate (10/25/50/100). Columns: ID, first name, last name, email, phone, phone status, registered, status, actions. |
| **User details** | Edit name, email, phone and status. Create a password-reset link. Activate, deactivate or suspend. Delete (master only). The user's audit history. |
| **Strategy selector** | The shared daily pick, plus an on-demand fresh market check. |
| **Audit log** | Every admin change to a user: who, when, what (old → new). Phone numbers are masked. |

Everything that was on the old single admin page (strategies, expiry calendar, WhatsApp, AI and spend, admins) is now a view in the sidebar, working the same way.

## Database changes

These changes are applied automatically by `Store._migrate_accounts()`. It is additive only: it adds columns and back-fills them, and drops nothing.

**`users` table, new columns**
- `first_name` and `last_name`, filled by splitting the existing `name`;
- `phone_verified`;
- `status` (`active`, `pending`, `inactive` or `suspended`), filled from `active`;
- `theme`;
- `updated`;
- `registered_via`.

`active` is kept in sync with `status`, so existing session and notification queries are unchanged.

**`admins` table, new column**
- `theme`.

**New tables**
- `phone_otps`: pending codes and verification tickets;
- `admin_audit`: the audit log.


## The app shell (`/`)

The sidebar has Home, Strategy Selector, Market Analysis, Strategy Performance, User Panel, Admin Console (admins only), Settings and Logout, plus a Dark Mode switch. The dark theme is the default until someone picks one; the choice is then saved to the account.

Every figure comes from the backend:

| Endpoint | Source |
|---|---|
| `GET /api/app/me` | The signed-in member or admin, and what they may see. |
| `GET /api/app/today` | The shared daily strategy pick, the same one the selector produces. |
| `GET /api/app/regime` | The regime engine: trending vs consolidating, previous two sessions, expiry and events. |
| `GET /api/app/performance[/{id}]` | Statistics computed from imported strategy P&L: win rate, profit factor, drawdown, equity curve, months, weekdays, regimes. |
| `GET /api/app/market/{instrument}/candles` | Daily OHLC from the configured market-data provider, falling back to imported research bars. |

- **Admin-approved panels.** Members see the regime probabilities and historical strategy performance only when an admin turns them on under **Settings → What members see in the app**. Both are off by default. Until then members see a "not enabled" message instead of numbers, and admins always see both.
- **Missing data stays missing.** A strategy with no imported P&L shows "—" and "No backtest data yet". The app never shows estimates in place of missing data.
- **No order placement.** Nothing in the app places orders.
