// AI Strategy Selector app shell: Home, Strategy Selector, Market Analysis, Strategy Performance,
// User Panel, Settings. Every number shown comes from the backend (/api/app/*). When a source has
// no data the page says so; nothing is filled in with placeholder values. No orders are placed here.

const VIEWS = { home: "Home", selector: "Strategy Selector", market: "Market Analysis",
  performance: "Strategy Performance", profile: "User Panel", settings: "Settings" };
const REGIME_NAME = { TRENDING: "Trending", CONSOLIDATING: "Consolidating", INSUFFICIENT_CONFIDENCE: "Not enough confidence",
  INSUFFICIENT_DATA: "Not enough data", MISSING: "Missing", INVALID: "Invalid data" };
const CATEGORY = { trend: "Trend following", mean_reversion: "Mean reversion", breakout: "Breakout",
  volatility_selling: "Premium selling", volatility_buying: "Volatility buying", other: "Other" };
const n0 = (x) => Charts.num(x, 0), n1 = (x) => Charts.num(x, 1), n2 = (x) => Charts.num(x, 2);
const pct = (x, d = 0) => (x === null || x === undefined ? "—" : `${(x * 100).toFixed(d)}%`);
const rupee = (x) => (x === null || x === undefined ? "—" : `${x < 0 ? "−" : ""}₹${Charts.num(Math.abs(x), 0)}`);
const fmtDate = (iso) => { if (!iso) return "—"; const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  return isNaN(d) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); };
const shortDay = (d, long) => { const x = new Date(d + "T00:00:00"); return isNaN(x) ? d
  : x.toLocaleDateString(undefined, long ? { weekday: "short", day: "numeric", month: "short", year: "numeric" } : { day: "numeric", month: "short" }); };
const SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
const ICON = {
  up: `${SV}<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>`,
  range: `${SV}<path d="M3 8h18M3 16h18"/><path d="M6 12c2-3 4 3 6 0s4 3 6 0"/></svg>`,
  info: `${SV}<circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v5h1"/></svg>`,
  lock: `${SV}<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`,
  spark: `${SV}<path d="M12 2l2.2 5.3L20 9.5l-5.8 2.2L12 17l-2.2-5.3L4 9.5l5.8-2.2z"/></svg>`,
};

let me = null, today = null, todayErr = null, perf = null, marketOpts = null, horizon = "1d";
const regimeCache = {}, candleCache = {};
let homeInst = null, maSymbol = null;

const emptyState = (title, body, icon = ICON.info) =>
  `<div class="empty-state"><span class="es-icon">${icon}</span><b>${esc(title)}</b><p>${esc(body)}</p></div>`;

// ---- data -----------------------------------------------------------------------------------
async function getToday() {
  if (today || todayErr) return today;
  try { today = await api("/api/app/today"); } catch (err) { todayErr = err; }
  return today;
}
async function getRegime(symbol) {
  if (!me.can_see_regime) return null;
  const key = symbol || "_";
  if (!(key in regimeCache)) {
    regimeCache[key] = api(`/api/app/regime${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`, { noRedirect: true })
      .catch((err) => ({ _error: err.message }));
  }
  return regimeCache[key];
}
async function getPerf() {
  if (!me.can_see_performance) return null;
  if (!perf) perf = api("/api/app/performance", { noRedirect: true }).catch((err) => ({ _error: err.message, strategies: [] }));
  return perf;
}
async function getCandles(key, days = 90) {
  const k = `${key}:${days}`;
  if (!candleCache[k]) candleCache[k] = api(`/api/app/market/${encodeURIComponent(key)}/candles?days=${days}`, { noRedirect: true })
    .catch((err) => ({ candles: [], message: err.message }));
  return candleCache[k];
}
const hasProbs = (r) => r && !r._error && r.market_prediction && r.market_prediction.trending_probability !== null
  && r.market_prediction.trending_probability !== undefined;

// ---- routing ----------------------------------------------------------------------------------
function route() {
  const [view, arg] = (location.hash.replace(/^#\/?/, "") || "home").split("/");
  show(VIEWS[view] ? view : "home", arg ? decodeURIComponent(arg) : null);
}
function go(view, arg) { location.hash = arg ? `#${view}/${encodeURIComponent(arg)}` : `#${view}`; }

function show(view, arg) {
  document.querySelectorAll("#nav .nav-item[data-view]").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  Object.keys(VIEWS).forEach((v) => $(`view-${v}`).classList.toggle("hidden", v !== view));
  $("view-title").textContent = VIEWS[view];
  document.title = `${VIEWS[view]} · AI Strategy Selector`;
  $("shell").classList.remove("nav-open");
  hide($("error"));
  window.scrollTo({ top: 0 });
  ({ home: renderHome, selector: renderSelector, market: renderMarket, performance: () => renderPerformance(arg),
     profile: () => {}, settings: () => {} })[view]();
}

// ---- me ---------------------------------------------------------------------------------------
function renderMe(m) {
  me = m;
  const isUser = m.kind === "user";
  $("who").textContent = m.first_name || m.name;
  $("avatar").textContent = $("avatar-lg").textContent = initials(m.name);
  $("nav-admin").classList.toggle("hidden", !m.is_admin);
  $("p-name").textContent = m.name;
  $("p-email").textContent = m.email || (m.phone ? `+${m.phone}` : "");
  const status = m.status ? `<span class="badge ${esc(m.status)}">${esc(m.status.charAt(0).toUpperCase() + m.status.slice(1))}</span>` : "";
  $("p-badges").innerHTML = (m.is_admin ? `<span class="badge info">Administrator</span>` : `<span class="badge">Member</span>`) + status +
    (isUser && m.phone ? (m.phone_verified ? '<span class="badge good">WhatsApp verified</span>' : '<span class="badge warn">WhatsApp not verified</span>') : "");
  const stat = (k, v, d, cls = "") => `<div class="kpi ${cls}"><div class="k">${esc(k)}</div><div class="v sm">${esc(v)}</div>${d ? `<div class="d">${esc(d)}</div>` : ""}</div>`;
  $("p-stats").innerHTML = stat("Member since", fmtDate(m.created), "", "info") + stat("Last sign-in", fmtDate(m.last_login)) +
    (isUser ? stat("WhatsApp", m.phone ? (m.phone_verified ? "Verified" : "Not verified") : "No number", m.phone ? `+${m.phone}` : "", m.phone_verified ? "good" : "warn")
      + stat("Daily message", m.notify_opt_in ? "On" : "Off", m.notifications_live ? `${m.notify_time} IST on trading days` : "Not switched on by the admin yet")
      : stat("Role", m.admin_role === "master" ? "Master admin" : "Admin", m.phone ? `+${m.phone}` : "", "good"));
  // participant-only forms
  $("profile-form").classList.toggle("hidden", !isUser);
  $("phone-block").classList.toggle("hidden", !isUser);
  $("admin-profile-note").classList.toggle("hidden", isUser);
  $("s-notify").classList.toggle("hidden", !isUser);
  if (isUser) {
    $("pf-first").value = m.first_name || ""; $("pf-last").value = m.last_name || ""; $("pf-email").value = m.email || "";
    $("ph-current").textContent = m.phone ? `+${m.phone}` : "No number yet";
    $("ph-badge").innerHTML = m.phone ? (m.phone_verified ? '<span class="badge good">verified</span>' : '<span class="badge warn">not verified</span>') : "";
    $("ph-open").textContent = !m.phone ? "Add number" : m.phone_verified ? "Change number" : "Verify or change";
    $("opt-in").checked = m.notify_opt_in; $("opt-in").disabled = !m.phone;
    $("opt-in-label").textContent = m.phone ? `Send me today's strategy on WhatsApp at ${m.notify_time} IST` : "Add a WhatsApp number in the User Panel first.";
    $("opt-in-note").textContent = m.notifications_live ? "Messages go out on trading days. You can turn this off anytime."
      : "Daily messages aren't switched on by the admin yet; your choice is saved for when they are.";
  }
  $("pw-cur-wrap").classList.toggle("hidden", isUser && !m.has_password);
  $("pw-hint").textContent = isUser ? "Changing your password signs you out on other devices." : "Admin passwords need at least 12 characters.";
  srTheme.adopt(m.theme);
  markTheme();
}
async function loadMe() { renderMe(await api("/api/app/me")); }

// ---- home -------------------------------------------------------------------------------------
async function renderHome() {
  const t = await getToday();
  if (!t) {
    $("home-pick-body").innerHTML = emptyState("Today's pick is unavailable", todayErr ? todayErr.message : "Please try again shortly.");
    $("home-market-body").innerHTML = emptyState("Market data unavailable", "We could not load today's market read.");
    $("home-cards").innerHTML = "";
  } else {
    if (t.meta?.day) $("today-chip").textContent = `For ${shortDay(t.meta.day, true)}`;
    $("home-market-day").textContent = t.meta?.day ? `for ${shortDay(t.meta.day, true)}` : "";
    renderHomePick(t);
    homeMarket(t);
    homeCards(t);
  }
  homeChart(t);
}

function regimeBlock(r, compact) {
  const mp = r.market_prediction, reg = mp.expected_regime, kind = reg === "TRENDING" ? "trend" : reg === "CONSOLIDATING" ? "range" : "unsure";
  return `<div class="rings">
      <div class="ring-box">${Charts.ring(mp.trending_probability, { label: "Trending", color: "var(--s1)" })}</div>
      <div class="ring-box">${Charts.ring(mp.consolidating_probability, { label: "Consolidating", color: "var(--s2)" })}</div>
      <div class="regime-tile ${kind}">
        <div class="muted small">Expected regime · ${esc(r.symbol)}</div>
        <div class="rt-name">${kind === "trend" ? ICON.up : kind === "range" ? ICON.range : ICON.info}${esc(REGIME_NAME[reg] || reg)}</div>
        <div class="chips"><span class="badge ${{ HIGH: "good", MEDIUM: "info", LOW: "warn" }[mp.confidence] || "info"}">Confidence: ${esc((mp.confidence || "—").toLowerCase())}</span>
          <span class="badge">Bias: ${esc((mp.direction_bias || "—").toLowerCase())}</span></div>
      </div>
    </div>
    ${compact ? `<p class="insight">${ICON.spark}<span>${esc(String(mp.reason || "").split(/(?<=\.)\s+(?=[A-Z])/).pop())}
      <button class="link small" data-go="market">Full analysis →</button></span></p>` : ""}`;
}

function marketsList(t) {
  const rows = Object.entries(t.markets || {});
  if (!rows.length) return "";
  return `<div class="mkt-list">${rows.map(([, m]) => {
    const g = m.regime || {}, p = m.primary || {}, up = g.trend === "up", down = g.trend === "down";
    const ret = p.window_return_pct;
    return `<div class="mkt"><div><b>${esc(m.instrument)}</b><div class="muted small">${esc(g.label || "—")} · ${esc(g.volatility || "—")} volatility</div></div>
      <div class="mkt-r"><span class="chg ${up ? "pos" : down ? "neg" : ""}">${ret === undefined || ret === null ? "—" : `${ret >= 0 ? "▲" : "▼"} ${n2(Math.abs(ret))}%`}</span>
        <span class="muted small">ADX ${p.adx === undefined || p.adx === null ? "—" : n1(p.adx)}</span></div></div>`;
  }).join("")}</div>`;
}

async function homeMarket(t) {
  const el = $("home-market-body");
  const r = await getRegime();
  if (hasProbs(r)) { el.innerHTML = regimeBlock(r, true); return; }
  const why = !me.can_see_regime ? "Trending vs consolidating probabilities are not switched on for members yet."
    : r && r._error ? r._error : r ? r.market_prediction.reason : "";
  el.innerHTML = `${marketsList(t)}
    <p class="insight">${ICON.spark}<span>${esc(t.recommendation.market_summary || "")}</span></p>
    ${why ? `<p class="muted small note-line">${ICON.info}<span>${esc(why)}</span></p>` : ""}`;
}

function renderHomePick(t) {
  const r = t.recommendation, el = $("home-pick-body");
  if (r.top_strategy_id === "NO_TRADE") {
    el.innerHTML = `<div class="pick notrade"><span class="badge warn">No trade</span><div class="pick-name">Sit this one out</div><p>${esc(r.why_top_over_others)}</p></div>`;
    return;
  }
  const top = r.rankings.find((x) => x.strategy_id === r.top_strategy_id) || {};
  const s = t.strategies[r.top_strategy_id] || {};
  el.innerHTML = `<div class="pick">
    <div class="chips"><span class="badge good">Best match</span><span class="badge ${{ high: "good", medium: "info", low: "warn" }[String(r.confidence).toLowerCase()] || "info"}">Confidence: ${esc(r.confidence)}</span>
      ${s.category ? `<span class="badge">${esc(CATEGORY[s.category] || s.category)}</span>` : ""}</div>
    <div class="pick-name">${esc(s.name || r.top_strategy_id)}${r.run_on ? ` <span class="runon">on ${esc(r.run_on)}</span>` : ""}</div>
    <div class="fit"><span>Fit score</span><div class="bar"><i style="width:${Math.max(0, Math.min(100, Number(top.fit_score) || 0))}%"></i></div><b>${esc(top.fit_score ?? "—")}</b></div>
    <p>${esc(r.why || top.why || "")}</p>
    ${top.watch_out ? `<div class="watch"><b>Watch out</b><span>${esc(top.watch_out)}</span></div>` : ""}
    <div class="muted small" style="margin-top:10px">${t.meta.engine === "claude" ? "AI analysis" : "Rule engine"} · data: ${esc(t.meta.data_provider || "—")}</div>
  </div>`;
}

function perfFor(p, strategyId) {
  if (!p || !p.strategies) return null;
  return p.strategies.find((x) => x.config_strategy_id === strategyId || x.id === strategyId) || null;
}

async function homeCards(t) {
  const r = t.recommendation, p = await getPerf();
  const ranked = r.rankings.slice(0, 6);
  $("home-cards").innerHTML = ranked.map((a, i) => {
    const s = t.strategies[a.strategy_id] || {}, best = a.strategy_id === r.top_strategy_id, ps = perfFor(p, a.strategy_id), st = ps && ps.stats;
    const stat = (k, v) => `<div><span>${k}</span><b>${v}</b></div>`;
    return `<article class="strat-card${best ? " best" : ""}" style="animation-delay:${i * 60}ms">
      <div class="sc-head"><span class="sc-rank">#${i + 1}</span>${best ? '<span class="badge good">Best match</span>' : ""}<span class="pill ${esc(a.verdict)}">${esc(a.verdict)}</span></div>
      <h3>${esc(s.name || a.strategy_id)}</h3>
      <div class="muted small">${esc(CATEGORY[s.category] || s.category || "—")}</div>
      <div class="fit"><span>Fit score</span><div class="bar"><i style="width:${Math.max(0, Math.min(100, Number(a.fit_score) || 0))}%"></i></div><b>${esc(a.fit_score)}</b></div>
      <div class="sc-stats">${stat("Win rate", st ? pct(st.win_rate) : "—")}${stat("Profit factor", st && st.profit_factor !== null ? n2(st.profit_factor) : "—")}${stat("Max drawdown", st ? `${n1(st.max_drawdown_pct_margin)}%` : "—")}</div>
      <p class="small">${esc(a.why)}</p>
      ${st ? `<button class="link small" data-perf="${esc(ps.id)}">Performance details →</button>`
        : `<div class="muted small">${me.can_see_performance ? "No imported backtest data for this strategy yet." : "Historical stats are not shared with members yet."}</div>`}
    </article>`;
  }).join("") || emptyState("No strategies ranked", "There is no ranking for today yet.");
}

async function homeChart(t) {
  const keys = t ? Object.keys(t.markets || {}) : [];
  const insts = keys.length ? keys : ["NIFTY50"];
  if (!homeInst || !insts.includes(homeInst)) homeInst = insts.includes("NIFTY50") ? "NIFTY50" : insts[0];
  $("home-inst").innerHTML = insts.map((k) => `<button type="button" data-k="${esc(k)}" class="${k === homeInst ? "on" : ""}">${esc(t?.markets?.[k]?.instrument || k)}</button>`).join("");
  const c = await getCandles(homeInst, 90);
  $("home-chart-note").textContent = c.candles && c.candles.length
    ? `Daily candles · last ${c.candles.length} sessions · source: ${c.source}` : "Daily candles";
  Charts.candles($("home-chart"), { candles: c.candles, dayFmt: shortDay, emptyMsg: c.message || "No market data yet" });
}
$("home-inst").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { homeInst = b.dataset.k; homeChart(today); } });

// ---- strategy selector -------------------------------------------------------------------------
async function renderSelector() {
  initMarket().catch(() => {});
  const t = await getToday();
  hide($("today-loading"));
  if (!t) { showError($("error"), todayErr || new Error("Today's pick is unavailable.")); return; }
  $("today-result").innerHTML = recHTML(t, { daily: true });
}

const DAY_RULE = { expiry_day: "trades only on expiry day", expiry_and_day_before: "trades only on expiry day and the day before" };
function marketHint() {
  if (!marketOpts) return;
  const sel = $("instrument-select").value;
  $("instrument").classList.toggle("hidden", sel !== "__other");
  const inst = marketOpts.instruments.find((i) => i.key === sel);
  if (!inst) { $("market-hint").textContent = "Strategies without a fixed index are judged on the stock you type."; return; }
  const here = inst.strategies.filter((st) => st.horizons.includes(horizon));
  $("market-hint").textContent = here.length
    ? `Judged for ${inst.label} (${horizon}): ` + here.map((st) => st.name + (DAY_RULE[st.active_days] && horizon === "1d" ? ` — ${DAY_RULE[st.active_days]}` : "")).join("; ")
    : `No strategy for ${inst.label} is meant for the ${horizon} horizon — try another horizon.`;
}
async function initMarket() {
  if (marketOpts) return;
  marketOpts = await api("/api/options");
  $("instrument-select").innerHTML = marketOpts.instruments.map((i) =>
    `<option value="${esc(i.key)}">${esc(i.label)} (${i.strategies.length} strateg${i.strategies.length === 1 ? "y" : "ies"})</option>`).join("") +
    (marketOpts.any_symbol ? '<option value="__other">Other NSE stock…</option>' : "");
  $("horizons").innerHTML = marketOpts.horizons.map((h) => `<button type="button" data-h="${esc(h.key)}" class="${h.key === horizon ? "on" : ""}">${esc(h.label)}</button>`).join("");
  $("horizons").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    horizon = b.dataset.h; [...$("horizons").children].forEach((x) => x.classList.toggle("on", x === b)); marketHint();
  });
  $("instrument-select").onchange = marketHint;
  marketHint();
}
$("go").onclick = async () => {
  hide($("error"));
  await busy($("go"), async () => {
    try {
      const payload = await api("/api/recommend", { method: "POST", json: { instrument: $("instrument-select").value === "__other" ? $("instrument").value.trim() : $("instrument-select").value, horizon } });
      $("market-result").innerHTML = recHTML(payload);
    } catch (err) { showError($("error"), err); $("market-result").innerHTML = ""; }
  }, "Analyzing…");
};

// ---- market analysis -----------------------------------------------------------------------------
function sessionCard(label, s) {
  if (!s) return "";
  const cls = s.classification, kind = cls === "TRENDING" ? "trend" : cls === "CONSOLIDATING" ? "range" : "unsure";
  const sub = s.subtype ? ` (${String(s.subtype).toLowerCase().replace(/_/g, " ")})` : "";
  const ohlc = s.open === undefined ? "" : `<div class="ohlc-row"><div><span>Open</span><b>${n0(s.open)}</b></div><div><span>High</span><b>${n0(s.high)}</b></div>
      <div><span>Low</span><b>${n0(s.low)}</b></div><div><span>Close</span><b>${n0(s.close)}</b></div></div>
    <div class="muted small">Body/range ${pct(s.body_ratio)} · close in range ${pct(s.close_location)} · range/ATR ${s.range_atr === undefined || s.range_atr === null ? "—" : n2(s.range_atr)}</div>`;
  return `<div class="session ${kind}"><div class="muted small">${esc(label)} · ${esc(s.date ? shortDay(s.date, true) : "—")}</div>
    <div class="s-cls">${kind === "trend" ? ICON.up : kind === "range" ? ICON.range : ICON.info}${esc((REGIME_NAME[cls] || cls) + sub)}</div>${ohlc}
    ${s.reason ? `<p class="small" style="margin-bottom:0">${esc(s.reason)}</p>` : ""}</div>`;
}

function aiCardHTML(t) {
  if (!t) return "";
  const ai = t.recommendation;
  return `<section class="card"><div class="card-head"><h2 class="with-icon">${ICON.spark}${t.meta.engine === "claude" ? "AI Analysis" : "Rule-engine Analysis"}</h2></div>
      <p style="margin-top:0">${esc(ai.market_summary || "")}</p>
      ${ai.regime ? `<p class="small"><b>Regime read:</b> ${esc(ai.regime)}</p>` : ""}
      ${(ai.deciding_factors || []).length ? `<ul class="factor-list">${ai.deciding_factors.slice(0, 8).map((f) => `<li><b>${esc(f.factor)}</b>
        <span class="muted small">${f.favors.length ? `favours ${f.favors.length} strateg${f.favors.length === 1 ? "y" : "ies"}` : ""}${f.favors.length && f.hurts.length ? " · " : ""}${f.hurts.length ? `works against ${f.hurts.length}` : ""}</span></li>`).join("")}</ul>` : ""}
      ${ai.reassess_if ? `<div class="watch"><b>Reassess if</b><span>${esc(ai.reassess_if)}</span></div>` : ""}
      <div class="muted small">Data: ${esc(t.meta.data_provider || "—")} · markets: ${esc((t.meta.markets || []).join(", "))}</div></section>`;
}

async function renderMarket() {
  const body = $("ma-body"), t = await getToday();
  const symbols = t ? Object.keys(t.markets || {}) : [];
  if (!maSymbol) maSymbol = symbols.includes("NIFTY50") ? "NIFTY50" : symbols[0] || null;
  $("ma-symbol").innerHTML = symbols.map((k) => `<button type="button" data-k="${esc(k)}" class="${k === maSymbol ? "on" : ""}">${esc(t.markets[k].instrument)}</button>`).join("");
  body.innerHTML = `<div class="card loading-card"><div class="skeleton big"></div><div class="skeleton"></div></div>`;
  const [r, c] = await Promise.all([getRegime(maSymbol), getCandles(maSymbol || "NIFTY50", 120)]);
  const chart = `<section class="card"><div class="card-head"><div><h2>Market Movement</h2><p class="muted small" style="margin:2px 0 0">${c.candles?.length ? `${esc(c.label || maSymbol)} · daily candles · source: ${esc(c.source)}` : ""}</p></div>
      <div class="legend"><span><i class="hollow"></i>Up session</span><span><i class="filled"></i>Down session</span></div></div><div class="viz" id="ma-chart"></div></section>`;
  if (!hasProbs(r)) {
    const locked = !me.can_see_regime;
    const reason = locked ? "Trending and consolidating probabilities come from the regime engine, which the admin has not switched on for members yet. Today's market read from the strategy selector is shown instead."
      : r && r._error ? r._error : r ? `${r.market_prediction?.reason || "Not enough data."}` : "";
    const title = locked ? "Regime analysis not enabled" : `Regime: ${REGIME_NAME[r?.market_prediction?.expected_regime] || "not available"}`;
    body.innerHTML = `<section class="card">${emptyState(title, reason, locked ? ICON.lock : ICON.info)}${t ? marketsList(t) : ""}</section>
      ${r && !r._error && r.market_analysis ? `<section class="card"><h2>Previous two sessions</h2><div class="sessions">${sessionCard("Day before previous", r.market_analysis.day_before_previous)}${sessionCard("Previous session", r.market_analysis.previous_session)}</div></section>` : ""}
      ${chart}${aiCardHTML(t)}`;
  } else {
    const mp = r.market_prediction, ma = r.market_analysis || {}, mf = r.market_factors || {};
    // The engine's own sentences, split for reading; factor details stay in the full report below.
    const insights = [...String(mp.reason || "").split(/(?<=\.)\s+(?=[A-Z])/),
      ma.pattern_description && `Two-day pattern: ${ma.pattern_description}.`,
      mp.direction_reason && `Direction bias ${String(mp.direction_bias || "").toLowerCase()}: ${mp.direction_reason}.`].filter(Boolean);
    const events = mf.events || [];
    const wd = mf.weekday ? mf.weekday.charAt(0) + mf.weekday.slice(1).toLowerCase() : "—";
    body.innerHTML = `
      <section class="card glow">${regimeBlock(r, false)}</section>
      <div class="grid-main">
        <section class="card"><h2>Key Insights</h2><ul class="insights">${insights.map((x) => `<li>${ICON.spark}<span>${esc(x)}</span></li>`).join("")}</ul></section>
        <section class="card"><h2>Expiry &amp; Event Impact</h2>
          <div class="factor-tiles">
            <div><span>Expiry session</span><b>${mf.expiry_day === true ? "Yes" : mf.expiry_day === false ? "No" : "Unknown"}</b></div>
            <div><span>Weekday</span><b>${esc(wd)}</b></div>
            <div><span>Scheduled events</span><b>${esc((mf.news_impact || "—").toLowerCase())}</b></div>
          </div>
          ${events.length ? `<ul class="small">${events.map((e) => `<li><b>${esc(e.name)}</b> — impact ${esc(e.impact)} (source: ${esc(e.source)})</li>`).join("")}</ul>`
            : `<p class="muted small" style="margin-bottom:0">${mf.news_impact === "UNKNOWN" ? "No event calendar is connected, so event impact is unknown rather than assumed to be none." : "No scheduled events recorded for this session."}</p>`}
        </section>
      </div>
      <section class="card"><h2>Previous two sessions</h2><div class="sessions">${sessionCard("Day before previous", ma.day_before_previous)}${sessionCard("Previous session", ma.previous_session)}</div></section>
      ${chart}${aiCardHTML(t)}
      <details class="card"><summary><b>Full regime report</b> <span class="muted small">factors, recommended strategies and validation</span></summary>${regimeHTML(r)}</details>
      <p class="muted small">${esc(r.disclaimer || "")}</p>`;
  }
  Charts.candles($("ma-chart"), { candles: c.candles, dayFmt: shortDay, emptyMsg: c.message || "No market data yet" });
}
$("ma-symbol").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { maSymbol = b.dataset.k; renderMarket(); } });

// ---- strategy performance ------------------------------------------------------------------------
async function renderPerformance(id) {
  $("perf-list").classList.toggle("hidden", !!id);
  $("perf-detail").classList.toggle("hidden", !id);
  if (!me.can_see_performance) {
    $("perf-list").classList.remove("hidden"); hide($("perf-detail"));
    $("perf-body").innerHTML = `<section class="card">${emptyState("Strategy performance is not shared yet", "The admin has not switched on historical strategy results for members.", ICON.lock)}</section>`;
    return;
  }
  if (id) return renderPerfDetail(id);
  const p = await getPerf();
  const withStats = (p.strategies || []).filter((s) => s.stats);
  if (!withStats.length) {
    $("perf-body").innerHTML = `<section class="card">${emptyState("No backtest data yet", p._error || p.message || "No strategy P&L has been imported. An admin can import it under Strategy research; until then nothing is shown rather than estimates.")}</section>`;
    return;
  }
  const missing = (p.strategies || []).filter((s) => !s.stats);
  $("perf-body").innerHTML = `
    <section class="card"><div class="card-head"><div><h2>Strategy comparison</h2><p class="muted small" style="margin:2px 0 0">Net return over each strategy's imported history, as % of its margin</p></div></div>
      <div class="viz" id="perf-compare"></div></section>
    <div class="strat-grid">${withStats.map((s, i) => { const st = s.stats; return `
      <article class="strat-card perf" style="animation-delay:${i * 60}ms" data-perf="${esc(s.id)}" tabindex="0" role="button" aria-label="Open ${esc(s.name)}">
        <div class="sc-head"><span class="badge">${esc(s.underlying)}</span><span class="chg ${st.net_pnl >= 0 ? "pos" : "neg"}">${st.net_return_pct_margin >= 0 ? "+" : ""}${n1(st.net_return_pct_margin)}%</span></div>
        <h3>${esc(s.name)}</h3><div class="muted small">${esc(fmtDate(s.first_day))} – ${esc(fmtDate(s.last_day))} · ${n0(st.days)} sessions</div>
        <div class="sc-spark">${Charts.spark((s.equity || []).map((e) => e[1]), { color: st.net_pnl >= 0 ? "var(--s1)" : "var(--neg)" })}</div>
        <div class="sc-stats"><div><span>Win rate</span><b>${pct(st.win_rate)}</b></div><div><span>Profit factor</span><b>${st.profit_factor === null ? "—" : n2(st.profit_factor)}</b></div><div><span>Max drawdown</span><b>${n1(st.max_drawdown_pct_margin)}%</b></div></div>
      </article>`; }).join("")}</div>
    ${missing.length ? `<p class="muted small">No imported P&amp;L yet for: ${missing.map((s) => esc(s.name)).join(", ")}.</p>` : ""}`;
  Charts.bars($("perf-compare"), { data: withStats.map((s) => ({ label: s.name.length > 14 ? s.name.slice(0, 13) + "…" : s.name, tip: s.name, value: s.stats.net_return_pct_margin, sub: `${rupee(s.stats.net_pnl)} net` })),
    fmt: (v) => `${n1(v)}%`, height: 240 });
}

async function renderPerfDetail(id) {
  const el = $("perf-detail");
  el.innerHTML = `<div class="card loading-card"><div class="skeleton big"></div><div class="skeleton"></div></div>`;
  const back = `<button class="link back" data-go="performance">← All strategies</button>`;
  let s;
  try { s = await api(`/api/app/performance/${encodeURIComponent(id)}`, { noRedirect: true }); }
  catch (err) { el.innerHTML = `${back}<section class="card">${emptyState("Strategy not found", err.message)}</section>`; return; }
  const st = s.stats;
  if (!st) { el.innerHTML = `${back}<section class="card">${emptyState(s.name, "No imported P&L for this strategy yet.")}</section>`; return; }
  const [t, p] = await Promise.all([getToday(), getPerf()]);
  const link = (p.strategies || []).find((x) => x.id === id)?.config_strategy_id;
  const rk = t && link ? t.recommendation.rankings.find((x) => x.strategy_id === link) : null;
  const kpi = (k, v, d, cls = "") => `<div class="kpi ${cls}"><div class="k">${k}</div><div class="v sm">${v}</div>${d ? `<div class="d">${d}</div>` : ""}</div>`;
  el.innerHTML = `${back}
    <div class="page-head"><div><h1>${esc(s.name)}</h1><p>${esc(s.underlying)} · margin ${rupee(s.margin)} · ${esc(fmtDate(s.first_day))} – ${esc(fmtDate(s.last_day))}</p></div>
      ${link ? `<button class="primary" data-go="selector">See today's fit</button>` : ""}</div>
    <div class="kpis">
      ${kpi("Win rate", pct(st.win_rate, 1), `${n0(st.win_days)} up · ${n0(st.loss_days)} down days`, "good")}
      ${kpi("Profit factor", st.profit_factor === null ? "—" : n2(st.profit_factor), "gross wins ÷ gross losses", "info")}
      ${kpi("Max drawdown", rupee(st.max_drawdown), `${n1(st.max_drawdown_pct_margin)}% of margin`, "bad")}
      ${kpi("Avg return / day", rupee(st.avg_day), `net of ${st.cost_estimated_days ? "estimated " : ""}costs`)}
      ${kpi("Total sessions", n0(st.days), st.avg_trades_per_active_day === null ? "trade count not in the import" : `${n1(st.avg_trades_per_active_day)} trades per active day`)}
      ${kpi("Net P&amp;L", rupee(st.net_pnl), `${st.net_return_pct_margin >= 0 ? "+" : ""}${n1(st.net_return_pct_margin)}% of margin`, st.net_pnl >= 0 ? "good" : "bad")}
    </div>
    <section class="card"><div class="card-head"><div><h2>Performance trend</h2><p class="muted small" style="margin:2px 0 0">Cumulative net P&amp;L per ₹1 lakh of margin</p></div></div><div class="viz" id="pd-equity"></div></section>
    <div class="grid-main">
      <section class="card"><h2>Monthly net P&amp;L</h2><div class="viz" id="pd-months"></div></section>
      <section class="card"><h2>By weekday</h2><div class="viz" id="pd-week"></div></section>
    </div>
    <div class="grid-main">
      <section class="card"><h2>Strategy details</h2><dl class="kv">
        <dt>Sharpe (annualised)</dt><dd>${st.sharpe === null ? "—" : n2(st.sharpe)}</dd>
        <dt>Best day</dt><dd>${rupee(st.best_day)}</dd><dt>Worst day</dt><dd>${rupee(st.worst_day)}</dd>
        <dt>Avg winning day</dt><dd>${rupee(st.avg_win_day)}</dd><dt>Avg losing day</dt><dd>${rupee(st.avg_loss_day)}</dd>
        <dt>Longest win streak</dt><dd>${n0(st.longest_win_streak)} days</dd><dt>Longest loss streak</dt><dd>${n0(st.longest_loss_streak)} days</dd>
        <dt>Costs</dt><dd>${rupee(st.costs)}${st.cost_estimated_days ? ` <span class="muted small">(estimated on ${n0(st.cost_estimated_days)} days)</span>` : ""}</dd></dl></section>
      <section class="card"><h2>Why this strategy?</h2>
        ${rk ? `<div class="chips"><span class="pill ${esc(rk.verdict)}">${esc(rk.verdict)} · ${esc(rk.fit_score)}</span>${rk.strategy_id === t.recommendation.top_strategy_id ? '<span class="badge good">Today\'s best match</span>' : ""}</div>
          <p>${esc(rk.why)}</p>${rk.watch_out ? `<div class="watch"><b>Watch out</b><span>${esc(rk.watch_out)}</span></div>` : ""}`
          : `<p class="muted">This strategy's imported results are not linked to a strategy in today's selector ranking.</p>`}
        ${(s.by_regime || []).length ? `<h3>Results by market regime</h3><div class="table-scroll"><table><tr><th>Regime</th><th class="num">Days</th><th class="num">Win rate</th><th class="num">Net</th></tr>
          ${s.by_regime.map((g) => `<tr><td>${esc(g.regime)}</td><td class="num">${n0(g.days)}</td><td class="num">${pct(g.win_rate)}</td><td class="num">${rupee(g.net)}</td></tr>`).join("")}</table></div>` : ""}
        <p class="muted small" style="margin-bottom:0">Historical results only. No orders are placed from this app.</p></section>
    </div>`;
  Charts.line($("pd-equity"), { series: [{ name: s.name, color: "var(--s1)", points: s.equity }], yFmt: (v) => rupee(v), xFmt: (d, long) => shortDay(d, long), zero: true });
  Charts.bars($("pd-months"), { data: (s.by_month || []).map((m) => ({ label: m.month, tip: m.month, value: m.net, sub: `${m.days} sessions · ${n1(m.pct_margin)}% of margin` })),
    fmt: (v) => rupee(v), labelFmt: (m) => new Date(m + "-01T00:00:00").toLocaleDateString(undefined, { month: "short", year: "2-digit" }) });
  Charts.bars($("pd-week"), { data: (s.by_weekday || []).map((w) => ({ label: w.weekday.slice(0, 3), tip: w.weekday, value: w.net, sub: `${w.days} sessions · win rate ${pct(w.win_rate)}` })), fmt: (v) => rupee(v) });
}

// ---- account forms ------------------------------------------------------------------------------
$("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ok = fieldError($("pf-first"), validators.name($("pf-first").value, "First name"))
    & fieldError($("pf-last"), validators.name($("pf-last").value, "Last name"))
    & fieldError($("pf-email"), validators.email($("pf-email").value));
  if (!ok) return;
  await busy($("pf-save"), async () => {
    try { await api("/api/me", { method: "PATCH", json: { first_name: $("pf-first").value, last_name: $("pf-last").value, email: $("pf-email").value } });
      await loadMe(); toast("Profile saved."); } catch (err) { toast(err.message, "err"); }
  }, "Saving…");
});
$("ph-open").onclick = () => { $("phone-form").classList.toggle("hidden"); if (!$("phone-form").classList.contains("hidden")) $("ph-new").focus(); };
$("ph-send").onclick = async () => {
  if (!fieldError($("ph-new"), validators.phone($("ph-new").value))) return;
  try { const r = await api("/api/me/phone/start", { method: "POST", json: { phone: $("ph-new").value } });
    toast(r.message); $("ph-code-wrap").classList.remove("hidden"); $("ph-code").focus(); cooldown($("ph-send"), 30);
  } catch (err) { toast(err.message, "err"); }
};
$("phone-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await busy($("ph-verify"), async () => {
    try { await api("/api/me/phone/verify", { method: "POST", json: { phone: $("ph-new").value, code: $("ph-code").value } });
      await loadMe(); $("phone-form").reset(); hide($("phone-form")); hide($("ph-code-wrap")); toast("WhatsApp number verified.");
    } catch (err) { toast(err.message, "err"); }
  });
});
bindMeter($("pw-new"), $("pw-meter"));
$("pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw = $("pw-new").value, isUser = me.kind === "user";
  const ok = fieldError($("pw-new"), isUser ? validators.password(pw) : pw.length >= 12 ? "" : "Admin passwords need at least 12 characters")
    & fieldError($("pw-new2"), pw === $("pw-new2").value ? "" : "Passwords do not match");
  if (!ok) return;
  await busy($("pw-save"), async () => {
    try {
      await api(isUser ? "/api/me/password" : "/api/admin/me/password", { method: "POST", json: { current_password: $("pw-cur").value, new_password: pw, confirm_password: $("pw-new2").value } });
      e.target.reset(); bindMeter($("pw-new"), $("pw-meter")); $("pw-msg").textContent = "";
      toast(isUser ? "Password updated. Other devices were signed out." : "Password updated."); loadMe();
    } catch (err) { $("pw-msg").textContent = err.message; $("pw-msg").className = "small error"; }
  }, "Updating…");
});
$("opt-in").onchange = async (e) => {
  try { await api("/api/me/notifications", { method: "PUT", json: { opt_in: e.target.checked } }); me.notify_opt_in = e.target.checked; renderMe(me);
    toast(e.target.checked ? "WhatsApp notifications on." : "WhatsApp notifications off."); }
  catch (err) { e.target.checked = !e.target.checked; toast(err.message, "err"); }
};

// ---- theme ------------------------------------------------------------------------------------------
function markTheme() {
  document.querySelectorAll(".theme-choice").forEach((b) => b.classList.toggle("on", b.dataset.pref === srTheme.get()));
  $("dark-switch").checked = srTheme.resolved() === "dark";
}
$("theme-choices").addEventListener("click", (e) => { const b = e.target.closest(".theme-choice"); if (b) srTheme.set(b.dataset.pref); });
$("dark-switch").onchange = (e) => srTheme.set(e.target.checked ? "dark" : "light");
document.addEventListener("themechange", markTheme);
document.addEventListener("themesave", (e) => {
  if (!me) return;
  api(me.kind === "user" ? "/api/me/theme" : "/api/admin/me/theme", { method: "PUT", json: { theme: e.detail } }).catch(() => {});
});

// ---- shell ---------------------------------------------------------------------------------------------
$("nav").addEventListener("click", (e) => { const b = e.target.closest("[data-view]"); if (b) go(b.dataset.view); });
document.addEventListener("click", (e) => {
  const g = e.target.closest("[data-go]"); if (g) { e.preventDefault(); go(g.dataset.go); return; }
  const p = e.target.closest("[data-perf]"); if (p) go("performance", p.dataset.perf);
});
document.addEventListener("keydown", (e) => {
  const p = e.target.closest && e.target.closest(".strat-card[data-perf]");
  if (p && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); go("performance", p.dataset.perf); }
});
$("menu-btn").onclick = () => $("shell").classList.add("nav-open");
$("scrim").onclick = () => $("shell").classList.remove("nav-open");
$("user-chip").onclick = () => go("profile");
$("logout").onclick = async () => {
  await Promise.all([api("/api/auth/logout", { method: "POST" }).catch(() => {}),
    me && me.is_admin ? api("/api/admin/auth/logout", { method: "POST" }).catch(() => {}) : null]);
  location.href = "/login";
};
window.addEventListener("hashchange", route);

(async () => {
  try { await loadMe(); } catch { return; }   // 401 -> api() already redirects to /login
  if (new URLSearchParams(location.search).get("welcome")) { toast(`Welcome aboard, ${me.first_name || me.name}! Your account is ready.`); history.replaceState(null, "", "/"); }
  route();
})();
