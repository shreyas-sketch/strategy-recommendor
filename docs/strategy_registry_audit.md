# Strategy registry audit

The repository holds **15 catalog records**: 10 Engine A YAMLs and 5 Engine B research seeds.
That does not establish 15 independent executable strategies. The 5 `examples/` files are
test-only and are excluded from the count.

Legend for verification status: **pending** = present in repo, not owner-approved;
**verified** = owner-approved export plus deployment details; **blocked** = required input
missing.

All entries are currently **pending**. Nothing is verified, because no owner-approved
production export or deployment record has been supplied.

## A. Engine A — `config/strategies/*.yaml` (read directly from files)

All ten have `horizons: [1d, 1w]` and `instruments: [options]`. All have
`source.format: tt-strategy/v2` and `imported: 2026-10-12`. `squeeze: any` throughout.

| id | category | underlyings | active_days | trend | strength | volatility | profile | fixture |
|---|---|---|---|---|---|---|---|---|
| atm_roll_aggressive_diversified_kapoor | volatility_selling | NIFTY50, SENSEX | expiry_and_day_before | sideways | weak, moderate | low, normal | R | atm_roll.json |
| banknifty_3_min_st_intraday_sl | trend | BANKNIFTY | any | up, down | moderate, strong | normal, high | T | banknifty_3m_st_sl.json |
| banknifty_supertrend_intraday_5_min | trend | BANKNIFTY | any | up, down | moderate, strong | normal, high | T | bnf_supertrend_5m_sell_itm.json |
| bnf_15_min_super_trend_intraday_instant | trend | BANKNIFTY | any | up, down | moderate, strong | normal, high | T | bnf_supertrend.json |
| kc_trend_ride_nifty_50_option_buying | trend | NIFTY50 | any | up, down | moderate, strong | normal, high | T | kc_nifty_buying.json |
| kc_trend_ride_nifty_50_option_selling | trend | NIFTY50 | any | up, down | moderate, strong | low, normal | S | kc_nifty_selling.json |
| kc_trend_ride_nifty_bank_option_buying | trend | BANKNIFTY | any | up, down | moderate, strong | normal, high | T | kc_banknifty_buying.json |
| kc_trend_ride_nifty_bank_option_selling | trend | BANKNIFTY | any | up, down | moderate, strong | low, normal | S | kc_trend_ride.json |
| nifty_3_min_st_intraday | trend | NIFTY50 | any | up, down | moderate, strong | normal, high | T | nifty_3m_st.json |
| nifty_supertrend_intraday_5_min_selling | trend | NIFTY50 | any | up, down | moderate, strong | normal, high | T | nifty_supertrend_5m_sell_sl.json |

Fixture mapping verified: the sha256 of each fixture equals the `source.sha256` recorded in
its YAML (all 10 match). This proves the YAMLs were generated from these exact files. It does
not prove these files are the current production deployments (OQ-1).

Observations from the generated `description`/`logic` text. These are recorded as **clues
only**, not rules:

* Several "T"-profile strategies are described as **in-the-money option selling**, not buying:
  `banknifty_3_min_st_intraday_sl`, `banknifty_supertrend_intraday_5_min`,
  `nifty_3_min_st_intraday` and `nifty_supertrend_intraday_5_min_selling`. Their risk profile
  is therefore a short-option profile, despite sharing the trend profile with option buyers.
* `nifty_3_min_st_intraday` text says "there is no fixed stop-loss".
* `kc_*_option_selling` text says "no fixed stop-loss: the exit is the Renko Supertrend flip".
* Intraday square-off times quoted in text are 15:14 or 15:15 IST, depending on the strategy.

None of the following are captured as structured, typed fields today: entry, exit, strike
formula, expiry rule, lots, stop-loss/target units, re-entry or time exits. The YAML schema
(`app/config.py:86`) has no fields for them. They exist only inside the original Tradetron
JSON. **Status: blocked for any execution-level use; usable for selection hints only.**

### KC strategies

* The four KC YAMLs describe "Renko 9 EMA + Supertrend(10,3)". The summarised box size is 10
  points for NIFTY 50 and 30 points for NIFTY BANK (commit `b592227`).
* Their Tradetron signals come from `get_runtime('strategy_id','run_counter', <key>)` variables
  set **outside** the export (`app/tradetron.py:385-390`).
* Not in the repository:
  * the producer of those runtime keys;
  * brick construction or source price;
  * EMA semantics;
  * signal timestamps or history;
  * repaint controls.
* **Status: blocked.** Do not reconstruct Renko from OHLC.

## B. Engine B — `config/research_strategies.yaml`

| id | name | underlying | margin (INR) | cost / active day (INR) | tradetron_id | link to Engine A |
|---|---|---|---|---|---|---|
| index_intraday_basket | Index Intraday Basket | SENSEX | 500,000 | 299 | 7830005 | none |
| nifty_st_adx_i | Nifty St adx i | NIFTY50 | 225,000 | 121 | 8346791 | none |
| banknifty_1_2_intraday | BankNifty 1.2 intraday | BANKNIFTY | 200,000 | 138 | 8648201 | none |
| breakout_buy_options_v1_nifty | Breakout Buy Options V1 Nifty | NIFTY50 | 50,000 | 141.5 | 7721997 | none |
| atm_roll_aggressive_diversified | ATM Roll Aggressive Diversified | NIFTY50 (owner-confirmed; was SENSEX, corrected by migration R002) | 600,000 | 78.7 | 8147425 | `config_strategy_id: atm_roll_aggressive_diversified_kapoor` |

Notes carried in the file and relevant to verification:

* `index_intraday_basket` is "Tagged Positional / LongVol on Tradetron despite the name".
  Category and holding period are unverified.
* `breakout_buy_options_v1_nifty`: "Costs take ~47% of gross P&L".
* `atm_roll_aggressive_diversified`: the owner confirmed deployment 8147425 trades **NIFTY 50**
  (OQ-3). The underlying was corrected, with an audit entry. The version, effective date and P&L
  attribution remain unverified, so the Engine A link stays `pending`.
* Margins and costs are historical configured values with stated date windows (May 2025 to
  Oct 2026). They are not live broker margins and not maximum loss.

## C. Examples (`config/strategies/examples/`)

`bb_mean_reversion`, `ema_trend_follow`, `long_strangle`, `orb_breakout`, `short_straddle`:
**test-only, must never be enabled by default**. Phase B will add a test that the production
registry loader excludes them.

## D. Mapping status (to be stored per record in Phase B)

| Engine B id | Engine A id | status | evidence | reviewer | date |
|---|---|---|---|---|---|
| atm_roll_aggressive_diversified | atm_roll_aggressive_diversified_kapoor | **pending** (version and SENSEX-vs-both unverified) | `config_strategy_id` in seed file | — | — |
| all other 4 | — | **independent** (owner decision OQ-4) | separate candidates in the unified selector | owner | 2026-12-05 |

No other mapping is to be created by name similarity. For example, `nifty_st_adx_i` is *not*
assumed to equal `nifty_3_min_st_intraday`.
