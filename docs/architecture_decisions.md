# Architecture decisions (ADRs)

Status values: **accepted** (decided, no owner input needed), **proposed** (needs owner or
review sign-off), **deferred**.

## ADR-001 — Incremental upgrade, not a rewrite (accepted)
The repository is a working application: 119 tests pass, and it has auth, admin, research,
notifications and deployment. The changes go in as small PRs on top of it. Existing routes,
schemas, file formats and the Claude recommender stay compatible.

## ADR-002 — Keep the stack (accepted)
FastAPI, Pydantic v2, pandas/numpy, YAML, SQLite in WAL mode, one Uvicorn worker, and the
existing static HTML/JS. There are no microservices, vector DB, agent framework or deep
learning. Reason: about 100 users, and the single-process design (scheduler, rate limiter,
OTP state) is already correct for one worker.

## ADR-003 — Deterministic selector is authoritative; LLM only explains (accepted)
The new `app/selector/` computes eligibility, evidence, risk, ranking and NO_TRADE without
any network call or wall-clock read. Claude receives immutable decision facts and may only
produce explanation text, which is validated against those facts. If Claude fails, the
selector falls back to a deterministic explanation; it never generates a new pick. The legacy
Claude recommender is retained as a labelled comparator and fit/watchlist mode.

## ADR-004 — Feature flag and shadow first (accepted)
`SELECTOR_MODE = off | shadow | live`, with default `off`.

* `shadow` persists decisions next to the legacy pick and publishes nothing.
* `live` requires the owner approvals in `open_questions.md` (OQ-5, OQ-6, OQ-12) **and** an
  approved publication record.

## ADR-005 — Explicit, reversible migrations (proposed)
Introduce a minimal migration runner: numbered SQL files, a `schema_version` table, dry-run
against a copied DB, and a backup before apply. Use it for new tables only; existing tables
stay untouched. No destructive DDL. (Alembic was rejected for now: it would add a dependency
and the project has no ORM.)

## ADR-006 — Canonical registry alongside YAML (proposed)
The new tables are:

* `strategy_definitions`
* `strategy_versions` (immutable, with source sha256 and per-field provenance)
* `deployments` (version + underlying + Tradetron id + lot/margin + effective dates)
* `aliases`
* `mapping_reviews`

The existing YAML files remain the editable source for Engine A hints and are imported as
version 1 with status `pending`. The legacy lookup by `id` keeps working.

## ADR-007 — Injected Clock and Calendar (accepted)
All new code takes a `Clock` (IST-aware) and an `ExchangeCalendar` (sessions, holidays,
per-index expiries). Unknown or stale calendar data makes restricted strategies ineligible
(fail closed). This is the mechanism for fixing D-1 and D-2.

## ADR-008 — Unknown is not zero (accepted)
New pipelines carry explicit `None`/unknown for volume, indicators, P&L and costs. Legacy
behaviour (D-3, D-4) is preserved only in parity mode, so regressions remain measurable.

## ADR-009 — Scale-out (deferred)
PostgreSQL plus a job queue is adopted only if a measured need appears (multiple workers,
or a job duration that blocks the event loop despite bounded threads). Until then: one
replica and one worker.

## ADR-010 — Selector modes and publication gates (accepted)
Implemented in `app/selector/`. `SELECTOR_MODE` defaults to `off`. `live` is not authorised and
runs as shadow. Hard eligibility failures and publication gates are kept separate, so shadow
rankings stay informative while nothing unverified is published. See `docs/selector.md`.

## ADR-011 — Horizon outcomes (accepted, definitions pending OQ-7)
Weekly and monthly outcomes are sums over 5 and 21 consecutive exchange sessions, in
non-overlapping windows ending before the target. A window with a missing session is dropped. The
window lengths are configuration (`SelectorConfig.window_sessions`), so a calendar-week definition
can replace them once approved.

## ADR-012 — Container user (deferred)
The image still runs as root. A non-root `USER` can make a root-owned Railway volume unwritable
and so break production writes. This change waits for a deployment check (OQ-13).
