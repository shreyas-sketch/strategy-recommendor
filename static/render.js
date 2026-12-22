// Renders a recommendation payload (market check or the shared daily pick) as HTML. All values are escaped.

// ---- suitability cards: an individual percentage per strategy ----------------------------------------
const SG_SV = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">';
const SG_ICON = {
  trend: `${SG_SV}<path d="M3 17l6-6 4 4 8-8"/><path d="M15 7h6v6"/></svg>`,
  range: `${SG_SV}<path d="M3 8h18M3 16h18"/><path d="M6 12c2-3 4 3 6 0s4 3 6 0"/></svg>`,
  both: `${SG_SV}<path d="M7 7h10M7 7l3-3M7 7l3 3M17 17H7m10 0l-3-3m3 3l-3 3"/></svg>`,
  unknown: `${SG_SV}<circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v5h1"/></svg>`,
  spark: `${SG_SV}<path d="M12 2l2.2 5.3L20 9.5l-5.8 2.2L12 17l-2.2-5.3L4 9.5l5.8-2.2z"/></svg>`,
  crown: `${SG_SV}<path d="M3 7l4 4 5-7 5 7 4-4-2 11H5z"/></svg>`,
  check: `${SG_SV}<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/></svg>`,
  ban: `${SG_SV}<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>`,
  cal: `${SG_SV}<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 11h18"/></svg>`,
};
// Colour band of a recommended card: green for the strongest, blue below.
const sgTier = (pct) => (pct >= 70 ? "t-high" : pct >= 60 ? "t-mid" : "t-base");
let sgSeq = 0;

function sgDayTitle(day) {
  // "Tomorrow" when the pick is for the next calendar day (the usual evening view), else the actual day.
  if (!day) return "for the Next Session";
  const ist = new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const next = new Date(ist); next.setDate(ist.getDate() + 1);
  if (day === iso(ist)) return "for Today";
  if (day === iso(next)) return "for Tomorrow";
  return `for ${new Date(day + "T00:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}`;
}

function sgRing(pct, { big = false, label = "suitability" } = {}) {
  const id = `sg${++sgSeq}`, r = 44, c = 2 * Math.PI * r;
  const f = pct === null || pct === undefined ? 0 : Math.max(0, Math.min(100, pct)) / 100;
  return `<div class="sg-ring${big ? " big" : ""}" role="img" aria-label="${pct === null || pct === undefined ? "Score unavailable" : `${pct}% ${label}`}">
    <svg viewBox="0 0 100 100"><defs><linearGradient id="${id}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" style="stop-color:var(--sg-a)"/><stop offset="1" style="stop-color:var(--sg-b)"/></linearGradient></defs>
      <circle cx="50" cy="50" r="${r}" class="sg-track"/>
      ${f ? `<circle cx="50" cy="50" r="${r}" class="sg-arc" stroke="url(#${id})" stroke-dasharray="${(c * f).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 50 50)"/>` : ""}
    </svg><div class="sg-ring-v">${pct === null || pct === undefined ? "<b class=\"na\">N/A</b>" : `<b>${pct}<small>%</small></b>`}<span>${esc(label)}</span></div></div>`;
}

// Progress bar 0-100 with the 50 % recommendation line.
function sgBar(pct) {
  return `<div class="sg-bar" aria-hidden="true"><i style="width:${Math.max(0, Math.min(100, pct || 0))}%"></i><span class="sg-line"><em>50%</em></span></div>`;
}

function sgRegime(x) {
  const c = x.market_condition || {}, built = x.suited_condition || "Both";
  const kind = c.kind === "trend" ? "trend" : c.kind === "range" ? "range" : "unknown";
  const exp = c.label && c.label !== "Unknown" ? `${c.label}${c.direction ? ` ${c.direction === "up" ? "↑" : "↓"}` : ""}` : "Unclear";
  const bk = built === "Trending" ? "trend" : built === "Consolidating" ? "range" : "both";
  return `<div class="sg-regime">
    <div><span>Built for</span><b class="${bk}">${SG_ICON[bk]}${esc(built === "Both" ? "Any market" : built)}</b></div>
    <div><span>Expected market</span><b class="${kind}">${SG_ICON[kind]}${esc(exp)}</b>${c.index ? `<small>${esc(c.index)}</small>` : ""}</div>
  </div>`;
}

function sgCardHTML(x, { best = false, i = 0 } = {}) {
  return `<article class="sg-card ${sgTier(x.display_pct)}${best ? " best" : ""}" style="animation-delay:${i * 70}ms">
    ${best ? `<div class="sg-ribbon">${SG_ICON.crown}Most suitable</div>` : ""}
    <div class="sg-top">
      <div class="sg-head">
        <div class="sg-chips"><span class="sg-status ok">${SG_ICON.check}Recommended</span><span class="sg-tier">${esc(x.tier)}</span></div>
        <h3>${esc(x.name)}</h3>
      </div>
      ${sgRing(x.display_pct, { big: best })}
    </div>
    ${sgBar(x.display_pct)}
    ${sgRegime(x)}
    <p class="sg-why">${SG_ICON.spark}<span>${esc(x.explanation)}</span></p>
  </article>`;
}

function sgRejectHTML(x, i = 0) {
  const na = x.display_pct === null || x.display_pct === undefined;
  const label = x.kind === "schedule" ? "Not trading" : na ? "Unavailable" : "Not recommended";
  return `<article class="sg-card sg-bad${na ? " na" : ""}" style="animation-delay:${i * 50}ms">
    <div class="sg-top">
      <div class="sg-head">
        <div class="sg-chips"><span class="sg-status bad">${x.kind === "schedule" ? SG_ICON.cal : SG_ICON.ban}${esc(label.toUpperCase())}</span></div>
        <h3>${esc(x.name)}</h3>
      </div>
      ${sgRing(na ? null : x.display_pct, { label: na ? (x.kind === "schedule" ? "no session" : "no score") : "suitability" })}
    </div>
    ${na ? "" : sgBar(x.display_pct)}
    ${x.market_condition ? sgRegime(x) : ""}
    <p class="sg-why bad">${SG_ICON.unknown}<span>${(x.reasons || []).map(esc).join(" ")}</span></p>
  </article>`;
}

// Section A (recommended) and Section B (not recommended). opts.limit caps the cards (home page).
function suitabilityHTML(payload, { day = null, limit = 0, rejected = true } = {}) {
  const r = payload.recommendation, s = r.suitability;
  if (!s) return `<div class="notice info">Recommendations are being prepared. Please refresh shortly.</div>`;
  const when = day === undefined ? "for This Horizon" : sgDayTitle(day);
  const list = limit ? s.recommended.slice(0, limit) : s.recommended;
  const good = `<section class="sg-section ok">
      <div class="sg-sec-head"><h2><span class="sg-dot ok"></span>Recommended ${esc(when)}</h2>
        <span class="sg-count ok">${s.recommended.length} strateg${s.recommended.length === 1 ? "y" : "ies"}</span></div>
      ${list.length ? `<div class="sg-grid">${list.map((x, i) => sgCardHTML(x, { best: i === 0, i })).join("")}</div>`
        : `<div class="sg-empty">${SG_ICON.ban}<div><b>No strategy reaches ${esc(String(s.method.threshold))}% suitability</b>
            <p>${esc(r.why_top_over_others || "Sitting this session out is the safer choice.")}</p></div></div>`}
    </section>`;
  const bad = rejected && s.not_recommended.length ? `<section class="sg-section bad">
      <div class="sg-sec-head"><h2><span class="sg-dot bad"></span>Not Recommended ${esc(when)}</h2>
        <span class="sg-count bad">${s.not_recommended.length} strateg${s.not_recommended.length === 1 ? "y" : "ies"}</span></div>
      <div class="sg-grid">${s.not_recommended.map((x, i) => sgRejectHTML(x, i)).join("")}</div></section>` : "";
  return good + bad;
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
  const n = s ? s.recommended.length : 0, m = s ? s.not_recommended.length : 0;
  const day = daily ? meta.day : (meta.horizon === "1d" ? meta.trading_day : undefined);
  const head = `<section class="card sg-hero"><div class="sg-hero-l">
      <div class="eyebrow"><span class="badge info">${esc(scope)}</span></div>
      <h2>${n ? `${n} strateg${n === 1 ? "y" : "ies"} recommended` : "Sit this session out"}</h2>
      <p>${daily && payload.markets ? Object.values(payload.markets).map((m) => `<b>${esc(m.instrument)}</b> ${esc(m.regime?.label || "—")}`).join(" · ") : esc(r.market_summary || "")}</p>
      <div class="sg-kpis"><span class="ok">${SG_ICON.check}<b>${n}</b> recommended</span><span class="bad">${SG_ICON.ban}<b>${m}</b> not recommended</span></div></div>
      ${n ? `<div class="sg-hero-r t-high"><span class="muted small">Most suitable</span><b>${esc(s.recommended[0].name)}</b>${sgRing(s.recommended[0].display_pct)}</div>` : ""}
    </section>`;
  const summary = daily
    ? `<section class="card"><h2>Today's markets</h2>
         ${marketsTable(payload.markets)}
         ${expiryLine(payload.expiries, payload.markets)}</section>`
    : regimeCard(payload.snapshot, r.market_summary);
  const footer = daily
    ? `${meta.engine === "claude" ? "AI analysis" : "Rule engine"} · markets analysed: ${esc((meta.markets || [meta.benchmark]).join(", "))} · data: ${esc(meta.data_provider)}`
    : `${meta.engine === "claude" ? `AI: ${esc(meta.model)}` : "Rule engine"} · data: ${esc(meta.data_provider)} · as of ${esc(new Date(payload.snapshot.as_of).toLocaleString())}${meta.cached ? ` · cached ${Math.round(meta.cache_age_s / 60)} min ago` : ""}`;
  return notice + head + suitabilityHTML(payload, { day }) + sgMethodHTML(s) + summary +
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
