# Open questions — owner confirmation register

The owner answered these on 5 December 2026 in the "Owner Confirmation Register — Official
Development Response" (ODR). Each item blocks only the functionality listed against it.
Unblocked work continues. Blocked functionality stays **disabled** and is shown as such.

| ID | Status | Owner decision (ODR) | Still needed | Blocks until supplied | Safe default in code |
|---|---|---|---|---|---|
| OQ-1 | **Unresolved** | — | Confirm whether `tests/fixtures/tradetron/*.json` are the approved production exports, or supply them | Verified strategy definitions; rule-level explanations | All strategies `pending_verification`; selection hints only |
| OQ-2 | **Partial** | KC logic and signals exist; all 4 KC strategies stay in scope; Renko must not be replaced or approximated | The producer spec (bricks, source price, EMA, Supertrend), runtime-key mapping, timestamped signal history, latency and repaint behaviour | KC evidence-based eligibility | `app/selector/signals.py` interface; KC `blocked: external_signal_unavailable` |
| OQ-3 | **Partial** | Deployment 8147425 trades **NIFTY 50** | Strategy version and effective date; whether all P&L is NIFTY 50; whether the Engine A definition matches the deployment | Cross-catalog evidence mapping | Underlying corrected by audited migration R002; mapping stays `pending` |
| OQ-4 | **Confirmed** | The 4 research strategies are independent candidates, not mapped to Engine A | Their definitions (OQ-1) for rule-level use | — | Registered as independent `research` candidates |
| OQ-5 | **Partial** | Tradetron exports are the P&L source | The actual files, date range, gross vs net, costs, margin history, correction policy | Non-shadow publication | Ingestion exists (sha256, conflicts, raw files kept); synthetic data in tests only |
| OQ-6 | **Partial** | Thresholds are derived statistically from history | Capital per participant, total capital, maximum margin use, daily-loss / drawdown / CVaR limits, minimum evidence, data-freshness limits, exposure | Non-shadow publication | `RiskPolicy` fields all unset (unset blocks publication); calibration only *proposes* values |
| OQ-7 | **Partial** | Daily, weekly and monthly horizons are required. The horizon is the evaluation period, not the holding period | Calendar vs rolling windows, fixed vs daily reselection, expiry-only strategies, minimum evidence per horizon | Weekly/monthly publication | All three computed, using non-overlapping windows; weekly/monthly marked `publication_disabled` |
| OQ-8 | **Partial** | Both pre-market and intraday are required | Reassessment frequency and timeframe, alert rules, handling of existing positions, switching authority | Intraday publication and alerts | Intraday mode is assessment-only; no switching or execution |
| OQ-9 | **Partial** | NO_TRADE is approved | The AiSensy NO_TRADE template | WhatsApp NO_TRADE delivery | NO_TRADE shown in the app; WhatsApp send skipped and the reason logged |
| OQ-10 | **Confirmed** | Day-before-expiry is the previous exchange trading session, in legacy and new engines | — | — | Fixed in `app/expiries.py` with regression tests |
| OQ-11 | **Unresolved** | — | Provider plans, symbols, limits, licences | Live data verification; new integrations | Mocks in tests; existing production behaviour unchanged |
| OQ-12 | **Unresolved** | — | Qualified regulatory (SEBI) review | New participant-facing publication | `SELECTOR_MODE` defaults to `off`; `live` requires an approval record |
| OQ-13 | **Unresolved** | — | The commit production actually runs | Production migrations | Migrations have dry-run and backup and are additive only; no production run |

## Decisions deliberately not taken by the code

* Capital, margin-use and loss limits are not invented (OQ-6).
* The KC signal logic is not reconstructed from OHLC (OQ-2).
* Research strategies are not mapped to Engine A by name (OQ-4).
* Historical ATM Roll records are not reclassified beyond deployment 8147425's metadata (OQ-3).
