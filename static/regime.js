// Renders the market-regime analysis from /api/regime/today or /api/admin/regime/today.
// All values are computed on the server and escaped here. Uses the page's global esc().

const RG_LABEL = { TRENDING: "Trending", CONSOLIDATING: "Consolidating", INSUFFICIENT_CONFIDENCE: "Not enough confidence",
  INSUFFICIENT_DATA: "Not enough data", MISSING: "Missing", INVALID: "Invalid data" };
const rgNum = (x, d = 0) => (x === null || x === undefined ? "—" : Number(x).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));
const rgPct = (x, d = 0) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(d)}%`);
const rgDay = (d) => (d ? new Date(d + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : "—");

function rgSession(label, s) {
  if (!s) return "";
  const cls = s.classification === "TRENDING" ? `${RG_LABEL.TRENDING} (${(s.subtype || "").toLowerCase()})`
    : s.classification === "CONSOLIDATING" ? `${RG_LABEL.CONSOLIDATING}${s.subtype ? ` (${s.subtype.toLowerCase().replace(/_/g, " ")})` : ""}`
    : RG_LABEL[s.classification] || s.classification;
  return `<tr><td>${esc(label)}<div class="muted small">${esc(rgDay(s.date))}</div></td><td><b>${esc(cls)}</b></td>
    <td class="num">${rgNum(s.open)}</td><td class="num">${rgNum(s.high)}</td><td class="num">${rgNum(s.low)}</td><td class="num">${rgNum(s.close)}</td>
    <td class="num">${rgPct(s.body_ratio)}</td><td class="num">${rgPct(s.close_location)}</td><td class="num">${rgNum(s.range_atr, 2)}</td></tr>
    <tr><td></td><td colspan="8" class="muted small">${esc(s.reason || "")}</td></tr>`;
}

function regimeHTML(p, { admin = false } = {}) {
  const mp = p.market_prediction || {}, ma = p.market_analysis || {}, mf = p.market_factors || {}, sr = p.strategy_recommendations || {};
  const regime = mp.expected_regime;
  const kind = regime === "TRENDING" ? "trend" : regime === "CONSOLIDATING" ? "range" : "unsure";
  const probs = mp.trending_probability === null || mp.trending_probability === undefined ? ""
    : `<div class="rg-bar" role="img" aria-label="Trending ${esc(mp.trending_probability)}%, consolidating ${esc(mp.consolidating_probability)}%">
         <i style="width:${Math.max(0, Math.min(100, Number(mp.trending_probability)))}%"></i></div>
       <div class="row small" style="justify-content:space-between"><span>Trending <b>${esc(mp.trending_probability)}%</b></span>
         <span>Consolidating <b>${esc(mp.consolidating_probability)}%</b></span></div>`;
  const events = (mf.events || []).map((e) => `${esc(e.name)} (${esc(e.impact)}; source: ${esc(e.source)})`).join("; ");
  const factorRows = (mp.factors || []).map((f) => `<tr><td>${esc(f.label)}</td><td>${esc(f.value ?? "unknown")}</td>
      <td class="num">${rgNum(f.cases)}</td><td class="num">${rgPct(f.trending_rate)}</td>
      <td class="num">${f.applied ? `${Number(f.effect_pct_points).toFixed(1)} pts` : "—"}</td>
      <td class="small muted">${f.applied ? "applied" : esc(f.note || "")}</td></tr>`).join("");
  const strat = (sr.strategies || []).map((s) => `<div class="strat"><div class="head"><b>${esc(s.rank)}. ${esc(s.name)}</b>
      <span class="muted small">${esc(s.underlying)}</span></div><div class="small">${esc(s.why)}</div></div>`).join("");
  const others = (p.other_strategies || []).map((s) => `<li><b>${esc(s.name)}</b> (${esc(s.underlying)}): ${esc(s.reason)}</li>`).join("");
  const notEval = (p.not_evaluated || []).map((s) => `<li><b>${esc(s.name)}</b>: ${esc(s.reason)}</li>`).join("");
  const v = p.validation || {};
  return `
  <section class="card rg ${kind}">
    <div class="muted small">Market regime · ${esc(p.symbol)} · for ${esc(rgDay(p.target_day))}</div>
    <div class="name">${esc(RG_LABEL[regime] || regime)}</div>
    ${probs}
    <div class="small" style="margin-top:6px">Direction bias <b>${esc(mp.direction_bias || "—")}</b> · confidence <b>${esc(mp.confidence || "—")}</b>
      ${mp.direction_reason ? `<span class="muted">(${esc(mp.direction_reason)})</span>` : ""}</div>
    <p class="small" style="margin-bottom:0">${esc(mp.reason || "")}</p>
  </section>
  <section class="card">
    <h2>Previous two sessions</h2>
    <p class="small" style="margin-top:0">Pattern: <b>${esc((ma.pattern_description || ma.two_day_pattern || "—"))}</b></p>
    <div class="table-scroll"><table><tr><th></th><th>Classification</th><th class="num">Open</th><th class="num">High</th><th class="num">Low</th>
      <th class="num">Close</th><th class="num">Body / range</th><th class="num">Close in range</th><th class="num">Range / ATR</th></tr>
      ${rgSession("Day before previous", ma.day_before_previous)}${rgSession("Previous session", ma.previous_session)}</table></div>
    <p class="small muted">Expiry session: <b>${mf.expiry_day === true ? "yes" : mf.expiry_day === false ? "no" : "unknown"}</b>
      · ${esc((mf.weekday || "").toLowerCase())} · scheduled events: <b>${esc(mf.news_impact || "—")}</b>${events ? ` — ${events}` : ""}</p>
  </section>
  <section class="card">
    <h2>Recommended strategies${sr.eligible_regime ? ` for a ${esc(sr.eligible_regime.toLowerCase())} session` : ""}</h2>
    <p class="small" style="margin-top:0">${esc(sr.note || "")}</p>
    ${strat || `<p class="muted">None today.</p>`}
    ${others ? `<details><summary class="small">Other strategies and why they are not listed</summary><ul class="small">${others}</ul></details>` : ""}
    ${notEval ? `<details><summary class="small">Not evaluated (no historical P&amp;L)</summary><ul class="small">${notEval}</ul></details>` : ""}
  </section>
  <section class="card">
    <h2>How this was worked out</h2>
    <p class="small" style="margin-top:0">Base rate: ${esc(mp.base_rate ?? "—")}% of ${esc(mp.history_sessions ?? "—")} past sessions trended.
      Each factor below shifts that rate by how past sessions with the same value behaved (shrunk toward the base rate).</p>
    <div class="table-scroll"><table><tr><th>Factor</th><th>Today</th><th class="num">Past cases</th><th class="num">Trended</th><th class="num">Effect</th><th></th></tr>${factorRows}</table></div>
    <p class="small muted">${esc(v.note || "")}</p>
    <p class="small muted">${esc(p.disclaimer || "")}</p>
  </section>`;
}

function backtestHTML(b) {
  const wf = b.walk_forward || {};
  if (wf.status !== "ok") return `<p class="muted">${esc(wf.note || "Not enough data to backtest.")}</p>`;
  const f = (x, d = 3) => (x === null || x === undefined ? "—" : Number(x).toFixed(d));
  const row = (k, s) => `<tr><td>${esc(k)}</td><td class="num">${rgNum(s.n)}</td><td class="num">${rgPct(s.actual_trending_rate)}</td>
    <td class="num">${rgPct(s.coverage)}</td><td class="num">${rgPct(s.accuracy_acted)}</td><td class="num">${rgPct(s.accuracy_majority_baseline)}</td>
    <td class="num">${f(s.brier_skill)}</td></tr>`;
  const head = `<tr><th></th><th class="num">Sessions</th><th class="num">Trended</th><th class="num">Acted on</th><th class="num">Accuracy (acted)</th><th class="num">Majority baseline</th><th class="num">Brier skill</th></tr>`;
  const group = (title, obj) => Object.keys(obj || {}).length ? `<h3>${esc(title)}</h3><div class="table-scroll"><table>${head}${Object.entries(obj).map(([k, s]) => row(k, s)).join("")}</table></div>` : "";
  const ins = b.in_sample || {};
  const insRows = (obj) => Object.entries(obj || {}).map(([k, s]) => `<tr><td>${esc(k)}</td><td class="num">${rgNum(s.sessions)}</td><td class="num">${rgPct(s.trending_rate)}</td><td class="num">${rgNum(s.mean_range_atr, 2)}</td></tr>`).join("");
  const insHead = `<tr><th></th><th class="num">Sessions</th><th class="num">Trended</th><th class="num">Range / ATR</th></tr>`;
  const fb = wf.false_breakout || {};
  const rel = (wf.reliability || []).map((r) => `<tr><td>${rgPct(r.from)}–${rgPct(r.to)}</td><td class="num">${rgNum(r.n)}</td><td class="num">${rgPct(r.mean_forecast)}</td><td class="num">${rgPct(r.observed_rate)}</td></tr>`).join("");
  const sens = (b.sensitivity || []).map((r) => `<tr><td>${esc(r.setting)} = ${esc(r.value)}</td><td class="num">${rgNum(r.predictions)}</td><td class="num">${rgPct(r.actual_trending_rate)}</td><td class="num">${rgPct(r.coverage)}</td><td class="num">${rgPct(r.accuracy_acted)}</td><td class="num">${f(r.brier_skill)}</td></tr>`).join("");
  return `
    <p class="small">${esc(wf.note)} ${rgNum(wf.predictions)} forecasts, ${esc(wf.first_day)} → ${esc(wf.last_day)}.
      Brier skill above 0 means better than always forecasting the base rate.</p>
    <div class="table-scroll"><table>${head}${row("All", wf)}</table></div>
    <p class="small">After two consolidating sessions the model forecast a trend ${rgNum(fb.forecast_trend_after_two_consolidations)} times;
      ${rgNum(fb.turned_out_consolidating)} stayed consolidating (false-breakout rate ${rgPct(fb.false_breakout_rate)}).</p>
    ${group("By confidence", wf.by_confidence)}${group("By two-day pattern", wf.by_pattern)}${group("By weekday", wf.by_weekday)}
    ${group("Expiry vs other sessions", wf.by_expiry)}${group("Event vs other sessions", wf.by_event)}
    <h3>Calibration (forecast vs what happened)</h3>
    <div class="table-scroll"><table><tr><th>Forecast band</th><th class="num">Sessions</th><th class="num">Mean forecast</th><th class="num">Observed</th></tr>${rel}</table></div>
    ${sens ? `<h3>Threshold sensitivity</h3><div class="table-scroll"><table><tr><th>Setting</th><th class="num">Forecasts</th><th class="num">Trended</th><th class="num">Acted on</th><th class="num">Accuracy</th><th class="num">Brier skill</th></tr>${sens}</table></div>` : ""}
    <h3>In-sample descriptive frequencies (not a test)</h3>
    <div class="table-scroll"><table>${insHead}${insRows(ins.by_pattern)}${insRows(ins.friday_vs_other)}${insRows(ins.by_expiry)}${insRows(ins.by_event)}</table></div>`;
}
