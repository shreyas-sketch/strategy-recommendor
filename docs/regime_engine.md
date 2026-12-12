# Market-regime engine (two-session analysis)

**Package:** `app/regime/`
**Admin UI:** Strategy research → Market regime
**Participant panel:** the "My pick" tab, shown only when an admin switches it on

The engine works in this order:

**Previous two completed sessions → classify each → two-day pattern → weekday, expiry and event
factors → probability of a trending session → strategies proven in that regime → ranked
recommendations**

## 1. Session classification (`sessions.py`)

The engine never uses a live, incomplete session.

* The previous two sessions come from the exchange calendar: weekdays minus the admin holiday list.
  The engine never subtracts calendar days.
* If either session is missing from the data, the result is `INSUFFICIENT_DATA`, with the missing
  date. This includes a session that has not closed yet.
* Muhurat and partial sessions are excluded upstream by `daily_candles`.
* Bars where high or low contradict open or close are rejected as `INVALID`.

| Measure | Definition |
|---|---|
| Body ratio | \|close − open\| / (high − low) |
| Close location | (close − low) / (high − low) |
| Body / ATR, range / ATR | against ATR(14) of *earlier* sessions only |
| Gap | open − previous close |

**TRENDING** needs all three:

* body ratio ≥ 0.5;
* close location ≥ 0.7 for bullish, or ≤ 0.3 for bearish;
* body ≥ 0.5 × prior ATR. This check is skipped, and the skip is stated, when there is not yet
  enough history for an ATR.

Everything else is **CONSOLIDATING**, with a subtype:

* `VOLATILE_DIRECTIONLESS`: range ≥ 1.2 × ATR but no sustained direction (scenario C);
* `QUIET_RANGE`: range ≤ 0.8 × ATR;
* `NORMAL_RANGE`: in between.

All thresholds can be changed in the admin setting `regime_config`. The backtest's sensitivity
table shows how alternatives perform.

## 2. Probability model (`model.py`)

The model is refit before every forecast, using only sessions before the target.

* **Base rate:** p0 = (trending + 1) / (sessions + 2).
* **Factors:**
  * two-day pattern (one of 5 patterns);
  * weekday (this captures Friday);
  * expiry session;
  * high-impact event;
  * previous session's range bucket.
* **Factor rate:** for each factor, take past sessions that had the same value as the target. Their
  trending rate is shrunk toward p0 with 20 pseudo-observations. The factor's log-odds effect is
  then added to the base rate.
* **Minimum cases:** a factor with fewer than 10 past cases is not applied, and the reason is shown.
* **No assumed effects:**
  * "two consolidations → breakout", "two trends → slowdown", "Fridays trend less" and "expiry
    days move more" are **not assumed**;
  * their sign and size come from the data, and if the data says the opposite, so does the forecast;
  * tests check this in both directions.
* **Confidence:** this depends on the two-day pattern effect being statistically meaningful.
  * **HIGH:** |p − 0.5| ≥ 0.15, at least 40 past cases of the pattern, and the pattern rate at
    least 3 standard errors from the base rate.
  * **MEDIUM:** 0.07, 20 cases and 2 standard errors.
  * **LOW:** anything weaker. The result is then `INSUFFICIENT_CONFIDENCE`, and there are no
    primary recommendations.
* **Events:** an admin-entered high-impact event on the target session stops a two-day pattern from
  pulling the forecast toward consolidation. If past events are too few to quantify the effect,
  confidence is capped at LOW. The engine never invents events: with no event list, the event factor
  is "unknown".
* **Expiry:** expiry dates come from the Groww expiry calendar; weekdays are not hard-coded. Sessions
  outside the fetched years count as "unknown", not "not expiry".
* **Direction bias** is descriptive, not a probability:
  * two same-direction trends → that direction;
  * opposite trends → neutral;
  * a trend followed by consolidation that held the trend's side of the range → the trend's
    direction;
  * otherwise, only a material two-day net move relative to ATR sets a direction.

Combining factors this way assumes they are independent, which is an approximation. That is why
every forecast shows its out-of-sample calibration status, taken from the last backtest.

## 3. Strategy selection (`strategies.py`)

* **Labelling:** each strategy-day of imported Tradetron P&L is labelled with the session's *realised*
  regime on the strategy's own index. Only days before the target are used.
* **Proven in a regime:** a strategy is proven in a regime when that regime has:
  * at least 15 days of its P&L;
  * a positive bootstrap lower-bound mean;
  * a higher mean than in the other regime;
  * a profit factor above 1. No losing days at all also counts as passing.
* **Never mixed:** a strategy is proven in at most one regime, so trending and consolidating lists
  never mix.
* **Score**, in ₹ per lakh of margin:
  * start from the lower bound of the regime mean;
  * add a shrunk recent-performance adjustment;
  * add a shrunk expiry-session adjustment, but only when the target is an expiry session and at
    least 10 expiry days exist;
  * subtract a CVaR tail penalty.
  * The weights are in `regime_config.weights`.
* **Strategies without P&L:**
  * Today these are the 10 recommender strategies and any research strategy with no import.
  * They are listed as *not evaluated*.
  * Their author-declared "ideal conditions" are shown, labelled as not evidence.
  * Names and categories are never used.

## 4. Validation (`backtest.py`)

The backtest has two separate sections:

* **Walk-forward (out of sample):**
  * accuracy on the sessions where the model acted, against the majority baseline;
  * Brier skill against the base rate;
  * the share of sessions acted on;
  * trending and consolidation precision and recall;
  * the false-breakout rate after two consolidating sessions;
  * results by confidence, pattern, weekday, expiry and event;
  * a reliability (calibration) table;
  * optional threshold sensitivity.
* **In-sample (descriptive):** transition frequencies by pattern, Friday against other weekdays,
  expiry against other sessions, and event against other sessions. These are clearly labelled as
  not a test.

**Synthetic checks** (`tests/test_regime_engine.py`):

* on a market built with a regime pattern, the model has positive skill;
* on a random market, it acts on only 0–5% of sessions and has no skill.

**Real-data validation has not been run here.** This environment has no Indian market history:
Yahoo is blocked, and its licence is unresolved (OQ-11). Import daily NIFTY 50, BANKNIFTY and SENSEX
history (TradingView CSV or Groww fetch) and press **Run backtest**. Until the backtest shows
positive Brier skill on real data, the panel says the probabilities are not yet validated.

## 5. API and settings

| Item | Purpose |
|---|---|
| `GET /api/admin/regime/today?symbol=NIFTY50` | Full analysis for admins, including the config |
| `POST /api/admin/regime/backtest` `{"symbol", "sensitivity"}` | Walk-forward validation; stores a summary for the status note |
| `GET /api/regime/today?symbol=` | Participant view; 404 unless `regime_panel_for_participants` is on |
| `market_events` | List of `{date, name, impact: high\|medium, source}`. Only `high` enters the model |
| `market_events_since` | Date from which the event list is complete; earlier sessions count as "unknown" |
| `regime_config` | Threshold and weight overrides; validated when saved |
| `regime_panel_for_participants` | Default **off** (see OQ-12 on participant-facing output) |

The response follows the structure in the specification: `market_analysis`, `market_prediction`,
`market_factors` and `strategy_recommendations`. It adds:

* `by_underlying`;
* `other_strategies` and `not_evaluated`;
* `validation` and `disclaimer`.

The existing daily pick, the Claude recommender and the shadow selector are unchanged.
