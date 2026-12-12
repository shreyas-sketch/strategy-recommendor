# Strategy selector — design, operation and readiness

The selector (`app/selector/`) picks the strategy with the strongest *validated, risk-adjusted* historical
suitability for the current market regime and horizon, or returns **NO_TRADE**. It is deterministic. An
LLM may only explain a decision, and its text is validated before use. The selector never places,
switches or closes trades.

## How a decision is made

1. **Candidates** (`registry.py`): the 10 Engine A strategies and the 5 research strategies, each as its
   own candidate. Engine A ↔ research links count only when an `approved` row exists in
   `strategy_mapping_reviews`. Evidence is never counted twice.
2. **Hard eligibility** (`core._check`). A candidate fails, and the decision records the reason code, when:
   - it depends on an external runtime signal with no verified source (KC strategies);
   - it has no P&L history;
   - market data is missing or stale for its index;
   - the regime is unknown;
   - it is expiry-restricted and the calendar is unavailable (fail closed), or it does not trade
     that session;
   - its history is too short, overall or in the current regime;
   - it exceeds an approved policy limit;
   - intraday only: its entry window is unknown or closed, or it is already running.
3. **Evidence** (`evidence.py`). Outcomes are aligned to the horizon: 1d is per session, 1w is 5
   sessions and 1m is 21 sessions (pending OQ-7):
   - windows don't overlap and end before the target session;
   - an incomplete window is excluded, never zero-filled;
   - each outcome is labelled with the regime known *before* it started.
4. **Score.** The regime mean is shrunk toward the overall mean. The conservative bound is the
   block-bootstrap 10th percentile, minus a CVaR-95 tail penalty. The top score must be greater
   than 0, or the result is NO_TRADE.
5. **Publication gates** never change the ranking. They are:
   - risk policy not approved;
   - compliance review (OQ-12);
   - horizon definition (OQ-7);
   - intraday operation (OQ-8);
   - selected strategy not verified (OQ-1).
6. **Audit.** Every decision stores its input digest, configuration, policy version, engine version,
   ranking, exclusions and `decision_hash`. The same inputs give the same hash.

Units: net P&L per ₹1,00,000 of margin. Net = Tradetron charges where the file has them, otherwise
the configured cost per active day.

## Operating it

| Setting / route | Effect |
|---|---|
| `SELECTOR_MODE=off` (default) | Nothing runs automatically |
| `SELECTOR_MODE=shadow` | After the daily prepare job, decisions for 1d/1w/1m are stored. Nothing is published |
| `SELECTOR_MODE=live` | Not authorised; behaves as shadow and says so |
| `GET /api/admin/selector/status` | Candidates, verification, active policy, missing limits |
| `GET /api/admin/selector/decisions[/{id}]` | Stored decisions |
| `POST /api/admin/selector/run` (master) | Run now (`{"assessment": "premarket"\|"intraday", "save": true}`) |
| `POST /api/admin/selector/calibrate` (master) | Store a *proposed* policy from historical statistics |
| `POST /api/admin/selector/policy` (master) | Approve explicit limits; every required limit must be set (audited) |
| `python -m app.migrations research <db> [--dry-run]` | Apply or preview research.db migrations (a backup is taken first) |

## Readiness (each axis is independent)

| Item | Software | Definition verified | Data | Validated | Risk policy | Compliance | Production |
|---|---|---|---|---|---|---|---|
| Selector core 1d (premarket) | testing | — | needs approved P&L (OQ-5) | not yet | not approved (OQ-6) | not recorded (OQ-12) | disabled |
| Selector 1w / 1m | testing | — | as above | not yet | not approved | not recorded | disabled (OQ-7) |
| Intraday reassessment | development (assessment only) | entry windows not captured (OQ-1) | intraday data unverified (OQ-11) | not yet | — | — | disabled (OQ-8) |
| KC strategies (4) | interface ready | blocked (OQ-2) | no signal history | — | — | — | blocked |
| Research strategies (5) | registered | pending (OQ-1) | per imported P&L | — | — | — | shadow only |
| Engine A strategies (10) | registered | pending (OQ-1) | no linked P&L | — | — | — | shadow only |
| ATM Roll 8147425 underlying | done (R002) | NIFTY 50 confirmed | — | — | — | — | metadata live |
| Day-before-expiry fix | done | approved (OQ-10) | Groww calendar + admin holidays | regression-tested | — | — | live in legacy engine |
| NO_TRADE | done | approved (OQ-9) | — | tested | — | — | in-app only; WhatsApp template missing |
| Risk calibration | testing | — | needs approved P&L | — | proposals only | — | — |
| LLM explanation | validator + deterministic fallback | — | — | tested | — | — | not wired to Claude yet |

Passing tests show that the software behaves as specified. They are **not** evidence of trading
performance. The tests use synthetic P&L only.

## Not built yet

These depend on owner input or are scheduled next:

* Comparing against Engine A/B baselines on real, out-of-sample data. This needs approved P&L.
* A participant/admin UI for selector decisions. The admin JSON routes exist.
* A Claude explanation call. The validator exists; the call will reuse the existing budget controls.
* The NO_TRADE WhatsApp template (OQ-9).
* Intraday scheduling and alerts (OQ-8).
* Entry-window capture from approved exports (OQ-1).
* Running the container as non-root. Railway volumes are typically root-owned, so a non-root `USER`
  needs a deployment check first (for example `RAILWAY_RUN_UID`). The Dockerfile is unchanged.
