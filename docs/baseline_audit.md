# Baseline audit — Phase A

Status: **Phase A deliverable, no source code changed.** Prepared 5 December 2026 against the
repository itself, not only the handover PDF.

## 1. Repository state

| Item | Value |
|---|---|
| Repository | `shreyas-sketch/strategy-recommendor` |
| Documented baseline (PDF) | `main` @ `adf3763` (merge of PR #1, research module) |
| Audited branch / HEAD | `claude/tender-ride-28dmyb` @ `19b25d5` = `adf3763` + the documentation PDF only |
| `git status` at audit start | clean (no local user changes) |
| Application source size | 6,042 lines of Python under `app/` |
| CI configuration | **none** (no `.github/workflows`, no other CI files) |
| Migrations directory | **none** — schemas are created by `CREATE TABLE IF NOT EXISTS` in `app/store.py` and `app/research/db.py` |
| Production data / secrets in repo | none (`data/*` and `.env` are git-ignored) |

## 2. Baseline test run (executed, not copied from the PDF)

```
$ python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
$ .venv/bin/python -m pytest -q
119 passed, 1 warning in 19.30s
```

* Python 3.13.18 (Linux container).
* The one warning is a third-party `DeprecationWarning` from `opentelemetry._logs`, imported
  by FastAPI telemetry; not from project code.
* Matches the PDF's "119 passed". No external network calls are made by the suite. Real
  connectors (Groww, Twelve Data, yfinance, Anthropic, AiSensy, Google OAuth) were **not**
  exercised; their tests use fakes.

## 3. Exact dependency versions (installed and resolved)

anthropic 1.13.0 · fastapi 0.143.0 · uvicorn 0.54.0 · pandas 3.0.6 · numpy 2.5.4 ·
PyYAML 6.0.3 · pydantic 2.14.1 · requests 2.34.2 · yfinance 1.7.0 · python-dotenv 1.2.4 ·
python-multipart 0.0.32 · tzdata 2026.5 · openpyxl 3.1.5 · (dev) pytest 9.1.1, httpx 0.28.1.

These are top-level pins only. **There is no lockfile** for transitive dependencies, so a
rebuild can change transitive versions. Recorded as gap G-OPS-1.

## 4. Inventory

### 4.1 Strategy catalogs (exact source files)

* `config/strategies/*.yaml`: 10 shipped Engine A strategies plus `_TEMPLATE.yaml`. Every
  shipped file carries `source.format: tt-strategy/v2`, `original_name`, `sha256` and
  `imported: 2026-10-12`. Details are in `strategy_registry_audit.md`.
* `config/strategies/examples/`: 5 examples (`bb_mean_reversion`, `ema_trend_follow`,
  `long_strangle`, `orb_breakout`, `short_straddle`).
* `config/research_strategies.yaml`: 5 Engine B research seeds.
* `tests/fixtures/tradetron/`: 10 Tradetron JSON exports (`atm_roll`, `banknifty_3m_st_sl`,
  `bnf_supertrend`, `bnf_supertrend_5m_sell_itm`, `kc_banknifty_buying`, `kc_nifty_buying`,
  `kc_nifty_selling`, `kc_trend_ride`, `nifty_3m_st`, `nifty_supertrend_5m_sell_sl`).
  Each fixture's sha256 equals the `source.sha256` in exactly one shipped YAML (10/10;
  `kc_trend_ride.json` is the NIFTY BANK option-selling KC export). These fixtures are test
  inputs. They are **not** confirmed as the current approved production exports (open
  question OQ-1).

### 4.2 API surface (from route decorators, not the PDF)

* 50 routes in `app/main.py`.
* 19 routes in `app/research/routes.py` (all under `/api/admin/research/`).

The full mapping is in `requirements_traceability.md` §B.

### 4.3 Storage

* `app.db` (`app/store.py`): usage, rec_cache, users, login_codes, admins, admin_sessions,
  admin_invites, invites, sessions, quotas, notifications, job_runs.
* `research/research.db` (`app/research/db.py`): imports, market_bars, strategies,
  strategy_days, recommendations, kv.
* File state under `SR_DATA_DIR`: admin_settings.json, strategies/*.yaml, .seeded.json,
  .shipped_history.json, expiries.json, imports/&lt;sha256&gt;.json and
  research/raw/&lt;sha256&gt;.&lt;ext&gt;.

### 4.4 Deployment

* `Dockerfile`: python:3.13-slim, one Uvicorn worker, `--proxy-headers`, and
  `--forwarded-allow-ips='*'`. It runs **as root**: there is no `USER` directive.
* `railway.json` exists. Health check is `/healthz`.

## 5. Verified discrepancies and defects

Each item is reproduced from source with a file reference. Severity: **P0** blocks safe
publication of new-engine decisions; **P1** is a correctness or safety defect to fix during
the upgrade; **P2** is hygiene or documentation.

| ID | Sev | Finding | Evidence |
|---|---|---|---|
| D-1 | P0 | **Day-before-expiry uses calendar days.** If the next expiry is Monday, Friday is not flagged as "day before". A holiday between sessions also breaks it. This affects `expiry_and_day_before` (ATM Roll). | `app/expiries.py:113` `(nxt - today).days == 1` |
| D-2 | P1 | **Research fetch uses the naive server clock.** On Railway (UTC) the "completed sessions only" filter compares against the UTC date. From 15:30 IST until 05:30 IST the next day, today's completed IST session is excluded. Before 05:30 IST, yesterday's session is treated as "today". | `app/research/service.py:238` `end = datetime.now()`; filter at line 250 |
| D-3 | P1 | **Unknown volume becomes zero.** Missing volume is silently zero-filled. Engine A's relative-volume feature and Engine B's relative-volume feature then treat "unknown" as "no volume". | `app/data/base.py:46` `df["volume"].fillna(0)` |
| D-4 | P1 | **Missing regime inputs become values.** In `classify`, a missing ADX becomes 0, efficiency ratio becomes 0 and Choppiness becomes 50. A missing reading produces a definite "weak" classification instead of "unknown". | `app/analysis/regime.py:118-120` |
| D-5 | P2 | **PDF p.41 lists research import as "Public".** In code, `/import` takes `Depends(require_admin)` as a parameter dependency. The `guard` middleware also rejects bodies over 2 MB without an admin principal *before* parsing. Bodies up to 2 MB are parsed before the dependency rejects with 401. The documentation is wrong; a small residual pre-auth parse remains. | `app/research/routes.py:35-37`, `app/main.py:170-174` |
| D-6 | P1 | **No lockfile, no CI, Docker runs as root, `--forwarded-allow-ips='*'`.** Client IP (used by rate limiting) is trustworthy only behind Railway's edge. | `Dockerfile`, repo root |
| D-7 | P1 | **Mapping across catalogs is one link only.** Only `atm_roll_aggressive_diversified` → `atm_roll_aggressive_diversified_kapoor` exists (`config_strategy_id`). Its seed `underlying` is `SENSEX`, but its `notes` say "NIFTY 50 and SENSEX" and the Engine A YAML lists both. The deployment identity is ambiguous. | `config/research_strategies.yaml` |
| D-8 | P1 | **No schema migrations framework.** Schema evolution is implicit, so there is no versioned up/down path or dry run. | `app/store.py`, `app/research/db.py` |
| D-9 | P2 | **Strategy-name clues in YAML text are generated summaries.** The `logic` and `description` were produced by the tt-strategy/v2 translator, not reviewed rule ASTs. The 10 YAMLs encode **selection hints only** (`ideal_conditions`), not executable rules. | YAML `source` blocks; `app/tradetron.py` |
| D-10 | P2 | **KC signals depend on external runtime variables** (`get_runtime(...)`). The importer warns about them, but their producer, values and history are not in the repo. | `app/tradetron.py:126, 328-390` |

Lost work: an earlier session's commit `b66a92a` (India VIX, global cues, news, rule engine
v2) was never pushed and **does not exist** in this repository. It is not part of the baseline.

## 6. What Phase A deliberately does not do

* It does not modify `app/`, `config/`, `static/` or `tests/`.
* It does not run migrations, touch production data, or call live providers.
* It does not resolve owner decisions. Those are in `open_questions.md`, and every affected
  behaviour stays disabled until they are answered.

## 7. Proposed next steps (Phase B onward)

Small, reviewable PRs behind a feature flag (`SELECTOR_MODE=off|shadow|live`, default `off`):

1. **CI + lockfile + non-root image.** No behaviour change.
2. **Legacy parity tests.** Add golden numeric tests for indicators, `classify`,
   `rule_scores` and the 5 research engines. These freeze current behaviour *before* any fix.
3. **Fixes D-1 … D-4**, each with a failing test first. D-1 and D-2 change the outputs of
   existing behaviour, so each is gated by a flag and noted in the changelog.
4. **Migrations framework**, plus additive tables for the canonical registry
   (definitions/versions/deployments/aliases/mapping reviews). Legacy YAML lookup is preserved.
5. **New selector** (`app/selector/`) in shadow mode only. It persists immutable decisions,
   publishes nothing, and does not depend on Claude.
