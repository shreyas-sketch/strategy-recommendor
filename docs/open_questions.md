# Open questions — owner confirmation register

Each item blocks only the functionality listed against it. Until it is answered, that
functionality stays **disabled**. The independent modules continue.

| ID | Question | Blocks | Safe default until answered |
|---|---|---|---|
| OQ-1 | Are `tests/fixtures/tradetron/*.json` the approved production exports for the 10 Engine A strategies? If not, please supply them. | Verified registry; AST capture; any rule-level explanation | All 10 stay `pending`; selection hints only |
| OQ-2 | KC runtime signals: please supply the producer spec, brick construction, source price, EMA definition, Supertrend parameters, signal timestamps and history, repaint handling, and the runtime key mapping. | KC eligibility in the new selector; any KC signal feature | KC deployments `blocked` in new engine |
| OQ-3 | ATM Roll deployment 8147425: does it trade NIFTY 50, SENSEX, or both? Which strategy version is it, and from what effective date? Can its P&L be split per index? | Joining Engine B evidence to Engine A strategy | Mapping `pending`; evidence shown as research only |
| OQ-4 | Is there any approved mapping for `index_intraday_basket`, `nifty_st_adx_i`, `banknifty_1_2_intraday` or `breakout_buy_options_v1_nifty` to an Engine A strategy, or are they research-only? | Cross-catalog evidence | Research-only, unmapped |
| OQ-5 | Historical P&L: which files are approved, and are they net or gross? How should missing/inactive days and corrections be treated? What is the margin history? | New evidence engine publication | Shadow mode only |
| OQ-6 | Risk policy: risk capital, maximum margin utilisation, drawdown and CVaR thresholds, minimum evidence days per regime, data freshness limits. | Any non-shadow publication | Publication disabled |
| OQ-7 | Meaning of the `1w` horizon: what outcome does it predict, and how do expiry-only strategies count within a week? | Evidence-backed weekly picks | Weekly stays legacy fit-only and labelled as such |
| OQ-8 | Pre-open vs intraday: is only the 05:35/06:00 IST pre-open decision required? | Intraday mode | Not built |
| OQ-9 | Abstention policy: is NO_TRADE acceptable on any day with insufficient evidence? Is there an approved WhatsApp NO_TRADE template? | NO_TRADE delivery | Skip send and log the reason |
| OQ-10 | Fix D-1 (calendar-day "day before expiry") changes which days ATM Roll is shown as active. Approve changing legacy behaviour, or keep it only in the new engine? | D-1 fix in legacy path | Fix behind a flag, legacy unchanged |
| OQ-11 | Provider entitlements: Groww API plan, Twelve Data plan and symbols for NIFTY/BANKNIFTY/SENSEX, and the licence for yfinance use. | Live data verification | Fakes in tests; existing behaviour in prod |
| OQ-12 | Compliance: has the distribution of recommendations to about 100 participants had qualified legal review (e.g. SEBI research-analyst / algo rules)? | Public production publication | Nothing new published |
| OQ-13 | Is production deployed from `main` @ `adf3763`, or does production carry unmerged changes? | Migration of production data | No production migration run |
