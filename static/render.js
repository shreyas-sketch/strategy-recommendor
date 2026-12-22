// Renders a recommendation payload (market check or the shared daily pick) as HTML. All values are escaped.

// ---- suitability cards (multiple recommendations, 60/70/80 %) -------------------------------------
const SG_SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
const SG_ICON = {
  trend: `${SG_SV}<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>`,
  range: `${SG_SV}<path d="M3 8h18M3 16h18"/><path d="M6 12c2-3 4 3 6 0s4 3 6 0"/></svg>`,
  unknown: `${SG_SV}<circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v5h1"/></svg>`,
  spark: `${SG_SV}<path d="M12 2l2.2 5.3L20 9.5l-5.8 2.2L12 17l-2.2-5.3L4 9.5l5.8-2.2z"/></svg>`,
  crown: `${SG_SV}<path d="M3 7l4 4 5-7 5 7 4-4-2 11H5z"/></svg>`,
  ban: `${SG_SV}<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>`,
  cal: `${SG_SV}<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/></svg>`,
  shield: `${SG_SV}<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/></svg>`,
  lock: `${SG_SV}<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>`,
};
const SG_TIER = { 80: "t80", 70: "t70", 60: "t60" };
const SG_REJECT = { schedule: "Not trading this session", unsuitable: "Below 50% suitability",
  losing_record: "Losing track record", wrong_market: "Built for a different market" };
const sgPct = (x) => (x === null || x === undefined ? "—" : `${Math.round(x * 100)}%`);
const sgNum = (x, d = 2) => (x === null || x === undefined || !isFinite(x) ? "—" : Number(x).toFixed(d));
let sgSeq = 0;

function sgDayTitle(day) {
  // "Tomorrow" when the pick is for the next calendar day (the usual evening view), else the actual day.
  if (!day) return "for the next session";
  const ist = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const next = new Date(ist); next.setDate(ist.getDate() + 1);
  if (day === iso(ist)) return "for Today";
  if (day === iso(next)) return "for Tomorrow";
  return `for ${new Date(day + "T00:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}`;
}

function sgRing(pct, big) {
  const id = `sg${++sgSeq}`, r = 44, c = 2 * Math.PI * r, f = Math.max(0, Math.min(100, pct)) / 100;
  return `<div class="sg-ring${big ? " big" : ""}" role="img" aria-label="${pct}% suitability">
    <svg viewBox="0 0 100 100"><defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" style="stop-color:var(--sg-a)"/><stop offset="1" style="stop-color:var(--sg-b)"/></linearGradient></defs>
      <circle cx="50" cy="50" r="${r}" class="sg-track"/>
      <circle cx="50" cy="50" r="${r}" class="sg-arc" stroke="url(#${id})" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 50 50)"/>
    </svg><div class="sg-ring-v"><b>${pct}<small>%</small></b><span>suitability</span></div></div>`;
}

function sgBar(pct) {
  return `<div class="sg-bar" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, pct))}%"></i>
    ${[60, 70, 80].map((t) => `<span class="sg-tick${pct >= t ? " on" : ""}" style="left:${t}%"><em>${t}</em></span>`).join("")}</div>`;
}

function sgCondition(c) {
  if (!c) return "";
  const kind = c.kind === "trend" ? "trend" : c.kind === "range" ? "range" : "unknown";
  const dir = c.direction === "up" ? " · up" : c.direction === "down" ? " · down" : "";
  return `<span class="sg-cond ${kind}" title="${esc(c.detail || "")}">${SG_ICON[kind]}${esc(c.label)}${kind === "trend" ? esc(dir) : ""}</span>`;
}

function sgStats(x, hidden) {
  const st = x.stats;
  const cell = (k, v, cls = "") => `<div class="${cls}"><span>${k}</span><b>${v}</b></div>`;
  if (st) {
    const pf = st.profit_factor === null || st.profit_factor === undefined ? "No losses" : sgNum(st.profit_factor);
    return `<div class="sg-stats">${cell("Win rate", sgPct(st.win_rate))}${cell("Profit factor", pf, st.profit_factor >= 1 ? "pos" : st.profit_factor !== null && st.profit_factor !== undefined ? "neg" : "")}
      ${cell("Max drawdown", `${sgNum(Math.abs(st.max_drawdown_pct_margin || 0), 1)}%`, "neg")}</div>
      <div class="sg-src muted small">${esc(String(st.active_days))} traded days · ${esc(st.first_day || "")} → ${esc(st.last_day || "")}${st.source_name ? ` · ${esc(st.source_name)}` : ""}</div>`;
  }
  const note = hidden && x.evidence !== "none" ? `${SG_ICON.lock}Shared once the admin enables performance` : "No imported P&L yet";
  return `<div class="sg-stats sg-nostats">${cell("Win rate", "—")}${cell("Profit factor", "—")}${cell("Max drawdown", "—")}</div>
    <div class="sg-src muted small">${note}</div>`;
}

function sgCardHTML(x, { best = false, hidden = false, i = 0, perfLink = false } = {}) {
  return `<article class="sg-card ${SG_TIER[x.display_pct] || ""}${best ? " best" : ""}" style="animation-delay:${i * 70}ms">
    ${best ? `<div class="sg-ribbon">${SG_ICON.crown}Top recommendation</div>` : ""}
    <div class="sg-top">
      <div class="sg-head">
        <div class="sg-chips"><span class="sg-rank">#${esc(String(x.rank))}</span><span class="sg-tier">${esc(x.tier)}</span>
          ${x.evidence === "historical" ? `<span class="sg-proof" title="Score includes the strategy's real imported P&L">${SG_ICON.shield}P&amp;L-backed</span>` : ""}</div>
        <h3>${esc(x.name)}</h3>
        <div class="muted small">${x.run_on ? `on <b>${esc(x.run_on)}</b>` : ""}${x.suited_condition ? ` · built for ${esc(x.suited_condition.toLowerCase())}` : ""}</div>
      </div>
      ${sgRing(x.display_pct, best)}
    </div>
    ${sgBar(x.display_pct)}
    <div class="sg-row"><span class="muted small">Expected market</span>${sgCondition(x.market_condition)}</div>
    ${sgStats(x, hidden)}
    <p class="sg-why">${SG_ICON.spark}<span>${esc(x.explanation)}${x.record_note ? ` <span class="muted">${esc(x.record_note)}</span>` : ""}</span></p>
    ${x.watch_out && x.watch_out !== "—" ? `<div class="sg-watch"><b>Watch out</b><span>${esc(x.watch_out)}</span></div>` : ""}
    ${perfLink && x.stats && x.stats.research_id ? `<button class="link small sg-more" data-perf="${esc(x.stats.research_id)}">Performance details →</button>` : ""}
  </article>`;
}

function sgRejectHTML(x) {
  const sched = x.kind === "schedule";
  return `<div class="sg-reject${sched ? " sched" : ""}">
    <span class="sg-x">${sched ? SG_ICON.cal : SG_ICON.ban}</span>
    <div><div class="sg-reject-h"><b>${esc(x.name)}</b>
      <span class="badge ${sched ? "inactive" : "bad"}">${esc(SG_REJECT[x.kind] || SG_REJECT.unsuitable)}</span>
      ${x.market_condition ? sgCondition(x.market_condition) : ""}</div>
      <ul class="small">${(x.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("")}${x.record_note && !sched && x.evidence !== "none" ? `<li class="muted">${esc(x.record_note)}</li>` : ""}</ul></div>
  </div>`;
}

// Main grid + "Not Recommended" section. opts.limit caps the cards (home page); opts.perfLink adds detail links.
function suitabilityHTML(payload, { day = null, limit = 0, perfLink = false, rejected = true } = {}) {
  const r = payload.recommendation, s = r.suitability;
  if (!s) return `<div class="notice info">Recommendations are being prepared. Please refresh shortly.</div>`;
  const hidden = !!s.stats_hidden, list = limit ? s.recommended.slice(0, limit) : s.recommended;
  const cards = list.length
    ? `<div class="sg-grid">${list.map((x, i) => sgCardHTML(x, { best: i === 0, hidden, i, perfLink })).join("")}</div>`
    : `<div class="sg-empty">${SG_ICON.ban}<div><b>No strategy is recommended ${esc(sgDayTitle(day))}</b>
        <p>${esc(r.why_top_over_others || `None reaches the ${s.method.threshold}% minimum suitability.`)}</p></div></div>`;
  const bad = rejected && s.not_recommended.length ? `<section class="sg-not">
      <div class="sg-not-head"><h2>Not Recommended ${esc(day === undefined ? "for this horizon" : sgDayTitle(day))}</h2>
        <span class="muted small">${s.not_recommended.length} strateg${s.not_recommended.length === 1 ? "y" : "ies"}</span></div>
      <div class="sg-not-list">${s.not_recommended.map(sgRejectHTML).join("")}</div></section>` : "";
  return cards + bad;
}

function sgMethodHTML(s) {
  return s ? `<p class="sg-method muted small">${SG_ICON.unknown}<span>${esc(s.method.summary)}</span></p>` : "";
}

// Renders a recommendation payload (market check or the shared daily pick).
function recHTML(payload, { daily = false } = {}) {
  const { recommendation: r, meta } = payload, s = r.suitability;
  const forDay = (d) => d ? new Date(d + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) : "";
  const scope = daily ? `For trading on ${esc(forDay(meta.day))}`
    : `${esc(meta.instrument_label)} · ${esc(meta.horizon)}${meta.trading_day ? ` · for trading on ${esc(forDay(meta.trading_day))}` : ""}`;
  const notice = meta.note ? `<div class="notice info" style="margin-bottom:16px">${esc(meta.note)}</div>` : "";
  const n = s ? s.recommended.length : 0;
  const conf = { high: "good", medium: "info", low: "warn" }[String(r.confidence).toLowerCase()] || "info";
  const day = daily ? meta.day : (meta.horizon === "1d" ? meta.trading_day : undefined);
  const head = `<section class="card sg-hero"><div class="sg-hero-l">
      <div class="eyebrow"><span class="badge info">${esc(scope)}</span><span class="badge ${conf}">Confidence: ${esc(r.confidence)}</span></div>
      <h2>${n ? `${n} strateg${n === 1 ? "y" : "ies"} recommended` : "Sit this session out"}</h2>
      <p>${esc(r.why_top_over_others || "")}</p></div>
      ${n ? `<div class="sg-hero-r"><span class="muted small">Top pick</span><b>${esc(s.recommended[0].name)}</b>${sgRing(s.recommended[0].display_pct)}</div>` : ""}
    </section>`;
  const summary = daily
    ? `<section class="card"><h2>Today's markets</h2><p style="margin-top:0">${esc(r.market_summary || "")}</p>
         ${marketsTable(payload.markets)}
         ${expiryLine(payload.expiries, payload.markets)}</section>`
    : regimeCard(payload.snapshot, r.market_summary);
  const footer = daily
    ? `${meta.engine === "claude" ? "AI analysis" : "Rule engine"} · markets analysed: ${esc((meta.markets || [meta.benchmark]).join(", "))} · data: ${esc(meta.data_provider)}`
    : `${meta.engine === "claude" ? `AI: ${esc(meta.model)}` : "Rule engine"} · data: ${esc(meta.data_provider)} · as of ${esc(new Date(payload.snapshot.as_of).toLocaleString())}${meta.cached ? ` · cached ${Math.round(meta.cache_age_s / 60)} min ago` : ""}`;
  return notice + head + suitabilityHTML(payload, { day }) + sgMethodHTML(s) + summary +
    ((r.reassess_if || []).length ? `<section class="card"><h2>Re-check if…</h2><ul>${r.reassess_if.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></section>` : "") +
    `<p class="muted small" style="text-align:center">${footer}</p>`;
}

function expiryText(e) {
  if (!e || typeof e !== "object") return null;
  if (e.is_expiry_day) return `${e.next_expiry_type} expiry today`;
  return `${e.next_expiry_type} expiry ${e.next_expiry_weekday} ${e.next_expiry} (${e.trading_days_to_expiry} trading day${e.trading_days_to_expiry === 1 ? "" : "s"})`;
}

function expiryLine(expiries, markets) {
  const rows = Object.entries(expiries || {}).map(([k, e]) => [markets?.[k]?.instrument || k, expiryText(e)]).filter(([, t]) => t);
  return rows.length ? `<p class="small muted">Expiries: ${rows.map(([l, t]) => `<b>${esc(l)}</b> — ${esc(t)}`).join(" · ")}</p>` : "";
}

function regimeCard(s, summary) {
  const g = s.regime, p = s.primary;
  const stats = [["Trend", g.trend], ["Strength", g.trend_strength], ["Volatility", `${g.volatility} (${g.volatility_score})`],
    ["Squeeze", g.squeeze ? "yes" : "no"], ["ADX", p.adx], ["Return", `${p.window_return_pct}%`]];
  const exp = expiryText(s.expiry);
  if (exp) stats.push(["Next expiry", exp]);
  return `<section class="card"><h2>Market regime</h2><div class="grid">${stats.map(([k, v]) =>
    `<div class="stat"><div class="k">${k}</div><div class="v">${esc(v)}</div></div>`).join("")}</div>
    <p style="margin:12px 0 0">${esc(summary)}</p></section>`;
}

function marketsTable(markets) {
  const rows = Object.values(markets || {}).map((m) => `<tr><td>${esc(m.instrument)}</td>
    <td>${esc(m.regime?.trend || "—")}${m.regime?.trend_strength ? ` <span class="muted small">(${esc(m.regime.trend_strength)})</span>` : ""}</td>
    <td>${esc(m.regime?.volatility || "—")}</td><td class="num">${esc(m.primary?.adx ?? "—")}</td>
    <td class="num">${m.primary?.window_return_pct ?? "—"}${m.primary?.window_return_pct != null ? "%" : ""}</td></tr>`).join("");
  return rows ? `<div class="table-scroll"><table><tr><th>Index</th><th>Trend</th><th>Volatility</th><th class="num">ADX</th><th class="num">Return</th></tr>${rows}</table></div>` : "";
}
