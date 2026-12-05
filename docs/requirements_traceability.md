# Requirements traceability

Each row maps a requirement source to its status. The sources are master-prompt (MP) sections,
PDF sections, repository artefacts, routes, tables and tests.

**Status values:**
- **preserve**: keep as is, with a regression test.
- **upgrade**: change behind a flag, with a new test.
- **new**: build.
- **blocked**: needs owner input (see `open_questions.md`).
- **deprecate**: keep working, mark legacy.

"Acceptance" names the test that will prove the row. Tests marked *(exists)* are in today's
suite. The others are planned and are **not yet written**.

## A. Master prompt sections

| Req | Source | Status | Acceptance |
|---|---|---|---|
| Baseline audit, re-run tests | MP §1, §13 | **done** (this PR) | `docs/baseline_audit.md` §2: 119 passed |
| Shared daily pick, 05:35 prepare / 06:00 send | MP §2; PDF §7; `app/daily.py`, `app/jobs.py` | preserve | test_notify, test_service *(exists)* |
| Shadow mode for new engine | MP §2, ADR-004 | new | selector shadow persists, publishes nothing |
| Canonical registry, versions, deployments, aliases | MP §3 | new | registry import keeps 15 records, aliases resolve legacy ids |
| Preserve `config.Strategy` fields | MP §3.3; `app/config.py:86` | preserve | test_strategy_admin, test_seed *(exists)* |
| Examples never enabled by default | MP §3.1 | preserve + test | new: production loader excludes `examples/` |
| tt-strategy/v2 importer, 2 MB, sha256, review-before-save | MP §3.3; `app/tradetron.py` | preserve | test_tradetron *(exists)* |
| Full condition AST + unsupported-node reporting | MP §3.3 | upgrade / blocked by OQ-1 | golden AST tests per fixture |
| KC signal capture | MP §3.1 | **blocked** OQ-2 | KC deployment reason `pending_verification` |
| Injected Clock, Calendar | MP §4–5; ADR-007 | new | clock-injection unit tests |
| DataRouter: first *quality-passing* result, error chain | MP §5; `app/data/` | upgrade | test_providers *(exists)* + quality-fail fallback test |
| OHLC validation, gaps, unknown volume | MP §5; D-3 | upgrade | malformed OHLC, NaN volume tests |
| Day-before-expiry by previous trading session | MP §5; D-1 | upgrade (flag) / OQ-10 | Friday→Monday-expiry and holiday tests |
| Research fetch IST clock fix | MP §5; D-2 | upgrade | fetch at 23:00 IST / 02:00 IST includes the correct session |
| Legacy indicator and regime parity | MP §6; PDF pp.11,18,20,32 | preserve + golden tests | new golden numeric tests for `indicators`, `classify`, `rule_scores` |
| Missing indicator ≠ 0 / 50 | D-4 | upgrade (new pipeline only) | `classify` with None returns unknown in new path |
| Engine B five engines, EngineConfig | MP §7.1; PDF pp.33–34; `app/research/engine.py` | preserve | test_research *(exists)* + seed-fixed golden scores |
| Deterministic selector, reason-coded eligibility | MP §7.2 | new | every candidate exactly once; NO_TRADE when none eligible |
| Risk module | MP §7.2 | new / thresholds blocked by OQ-6 | unknown risk input blocks publication |
| Immutable decision schema | MP §7.2, §10 | new | same input + seed gives an identical decision hash |
| Selection replay, look-ahead tests | MP §8 | upgrade (`backtest.py`) | future-row mutation leaves earlier decisions identical |
| Execution simulator | MP §8 | **blocked** (needs option data and rules) | — |
| Constrained explainer | MP §9 | new | invalid ID or numeric change is rejected; fallback is deterministic |
| Legacy Claude recommender and budget | MP §9; `app/llm/recommender.py` | preserve (comparator) | test_service *(exists)* |
| Migrations framework | MP §10; ADR-005; D-8 | new | dry run on a copied DB; old rows preserved |
| API v2 typed contracts | MP §10 | new | contract tests |
| Frontend: participant / admin / research | MP §11 | upgrade | e2e (Playwright) planned |
| Security controls listed | MP §12; `app/auth.py`, `app/main.py` | preserve | test_security, test_accounts, test_code_login *(exist)* |
| Non-root Docker, lockfile, CI | MP §12–13; D-6 | new | CI green on PR |
| Compliance review | MP §12 | **blocked** OQ-12 | — |

## B. Routes (from decorators)

All routes are **preserve**. Each is either covered by an existing test module or listed for
a contract test.

| Group | Routes | Auth (from code) | Tests |
|---|---|---|---|
| Health | `GET /healthz` | public | test_api |
| Participant auth | `POST /api/auth/login`, `logout`, `accept-invite`, `code/request`, `code/verify`; `GET /api/auth/config`; `GET /auth/google/start`, `/auth/google/callback` | public / session | test_accounts, test_code_login, test_security |
| Participant | `GET /api/me`, `PUT /api/me/notifications`, `POST /api/me/password`, `GET /api/me/today`, `GET /api/options`, `POST /api/recommend` | participant session | test_api, test_service |
| Admin auth | `POST /api/admin/auth/login`, `logout`, `accept-invite`; `GET /api/admin/me`; `POST /api/admin/me/password` | admin | test_accounts |
| Admin accounts | `GET/POST /api/admin/admins`, `POST …/{id}/invite`, `PATCH/DELETE …/{id}` | master | test_accounts |
| Settings and usage | `GET /api/admin/settings` (admin), `PUT` (master), `GET /api/admin/usage` | admin / master | test_api |
| Strategies | `GET/POST /api/admin/strategies`, `PUT/DELETE …/{id}`, `POST …/import`, `POST …/reload` | admin | test_strategy_admin, test_tradetron |
| Participants | `GET/POST /api/admin/participants`, `POST …/import`, `POST …/{id}/invite`, `PATCH/DELETE …/{id}` | admin | test_accounts |
| Expiries | `GET /api/admin/expiries`, `POST …/refresh` | admin | test_expiries |
| Notifications | `GET /api/admin/notifications` (admin); `POST …/test-code`, `…/test` (master) | admin / master | test_notify |
| Jobs | `POST /api/admin/jobs/{kind}/run` | master | test_notify |
| Research (19) | `status`, `imports`, `import`*, `fetch-daily`*, `strategies` CRUD, `market`, `performance`, `relationships`, `recommendation`, `recommendation/run`, `history`, `backtest`, `settings` (GET admin / PUT master), `backup` (master), `restore` (master) | admin unless noted | test_research |

\* `import` and `fetch-daily` declare admin through a parameter dependency rather than
`dependencies=`. The behaviour is equivalent, but bodies up to 2 MB are parsed before the
check (D-5). The PDF's "Public" label for `import` is a documentation error.

## C. Tables

| DB | Tables | Status |
|---|---|---|
| app.db | usage, rec_cache, users, login_codes, admins, admin_sessions, admin_invites, invites, sessions, quotas, notifications, job_runs | preserve, with no destructive change |
| research.db | imports, market_bars, strategies, strategy_days, recommendations, kv | preserve. New tables are additive: registry, calendar, revisions, feature_snapshots, decision_runs, candidate_scores, outcomes, publications, audit, outbox |

## D. Connectors

| Connector | Code | Status | Verified live? |
|---|---|---|---|
| Groww (token or API-key + TOTP) | `app/data/` | preserve + quality gate | **No**: needs credentials (OQ-11) |
| Twelve Data | `app/data/` | preserve + coverage validation | **No** |
| yfinance (unofficial) | `app/data/` | preserve, labelled unofficial, freshness-gated | **No** |
| Anthropic | `app/llm/recommender.py` | preserve; new explainer | **No** |
| AiSensy WhatsApp | `app/notify.py` | preserve; idempotent outbox | **No** |
| Google OAuth | `app/oauth.py` | preserve | **No** |
| Tradetron JSON, TradingView CSV/XLSX, broker P&L | `app/tradetron.py`, `app/research/ingest.py` | preserve | Fixture tests only |

## E. Existing test modules (all preserve)

test_accounts, test_api, test_code_login, test_expiries, test_groww_auth, test_notify,
test_providers, test_regime, test_research, test_security, test_seed, test_service,
test_strategy_admin, test_tradetron: **119 tests, all passing** at baseline.
