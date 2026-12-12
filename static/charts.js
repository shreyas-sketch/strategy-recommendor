// Small, dependency-free SVG charts (the CSP allows only same-origin scripts).
// Every chart draws exactly the numbers it is given; empty input renders an explicit empty state.
// Colours come from CSS tokens, so charts follow the light/dark theme. Hover shows exact values.
(function () {
  const NS = "http://www.w3.org/2000/svg";
  const escH = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (x, d = 0) => (x === null || x === undefined || Number.isNaN(x) ? "—"
    : Number(x).toLocaleString("en-IN", { maximumFractionDigits: d, minimumFractionDigits: d }));

  function niceTicks(min, max, count = 4) {
    if (min === max) { min -= 1; max += 1; }
    const span = max - min, step0 = span / count, mag = 10 ** Math.floor(Math.log10(step0));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
    const lo = Math.floor(min / step) * step, hi = Math.ceil(max / step) * step, out = [];
    for (let v = lo; v <= hi + step / 2; v += step) out.push(+v.toFixed(10));
    return out;
  }

  function empty(el, msg) {
    el.innerHTML = `<div class="chart-empty">${escH(msg || "No data yet")}</div>`;
  }

  // Re-render when the container width changes (layout, rotation, sidebar toggle).
  function responsive(el, draw) {
    draw();
    if (!window.ResizeObserver) return;
    if (el._ro) el._ro.disconnect();
    let w = el.clientWidth, t;
    el._ro = new ResizeObserver(() => {
      if (Math.abs(el.clientWidth - w) < 8) return;
      w = el.clientWidth; clearTimeout(t); t = setTimeout(draw, 120);
    });
    el._ro.observe(el);
  }

  function tooltip(el) {
    let tip = el.querySelector(".chart-tip");
    if (!tip) { tip = document.createElement("div"); tip.className = "chart-tip"; tip.setAttribute("role", "status"); el.appendChild(tip); }
    return {
      show(html, x, y) {
        tip.innerHTML = html; tip.style.opacity = "1";
        const w = tip.offsetWidth, W = el.clientWidth;
        tip.style.left = `${Math.max(4, Math.min(W - w - 4, x - w / 2))}px`;
        tip.style.top = `${Math.max(0, y - tip.offsetHeight - 12)}px`;
      },
      hide() { tip.style.opacity = "0"; },
    };
  }

  // ---- ring gauge: one share out of 100 --------------------------------------------
  function ring(value, { label = "", color = "var(--s1)", size = 132 } = {}) {
    const r = 52, c = 2 * Math.PI * r, has = value !== null && value !== undefined && !Number.isNaN(Number(value));
    const v = has ? Math.max(0, Math.min(100, Number(value))) : 0;
    return `<svg class="ring" viewBox="0 0 132 132" width="${size}" height="${size}" role="img"
        aria-label="${escH(label)} ${has ? v + "%" : "not available"}">
      <circle cx="66" cy="66" r="${r}" fill="none" stroke="var(--track)" stroke-width="11"/>
      ${has ? `<circle class="ring-arc" cx="66" cy="66" r="${r}" fill="none" stroke="${color}" stroke-width="11" stroke-linecap="round"
        stroke-dasharray="${(c * v) / 100} ${c}" transform="rotate(-90 66 66)" style="--len:${c}"/>` : ""}
      <text x="66" y="${label ? 64 : 72}" text-anchor="middle" class="ring-v">${has ? `${Math.round(v)}%` : "—"}</text>
      ${label ? `<text x="66" y="86" text-anchor="middle" class="ring-l">${escH(label)}</text>` : ""}
    </svg>`;
  }

  // ---- sparkline -------------------------------------------------------------------
  function spark(values, { color = "var(--s1)", w = 120, h = 36 } = {}) {
    const ys = values.filter((v) => v !== null && v !== undefined);
    if (ys.length < 2) return `<span class="muted small">—</span>`;
    const lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
    const pts = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - 3 - ((v - lo) / span) * (h - 6)}`);
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" width="100%" height="${h}" aria-hidden="true">
      <polyline points="${pts.join(" ")}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/></svg>`;
  }

  // ---- line / area chart with crosshair tooltip ----------------------------------------
  // series: [{name, color, points: [[xLabel, y], ...]}] sharing the same x labels.
  function line(el, { series, height = 240, yFmt = (v) => num(v), xFmt = (x) => x, area = true, zero = false, emptyMsg } = {}) {
    series = (series || []).filter((s) => s.points && s.points.length);
    if (!series.length) return empty(el, emptyMsg);
    responsive(el, () => {
      const W = Math.max(280, el.clientWidth || 600), H = height, padL = 56, padR = 14, padT = 14, padB = 28;
      const n = Math.max(...series.map((s) => s.points.length));
      const all = series.flatMap((s) => s.points.map((p) => p[1])).filter((v) => v !== null);
      let lo = Math.min(...all), hi = Math.max(...all);
      if (zero) { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
      const ticks = niceTicks(lo, hi);
      lo = ticks[0]; hi = ticks[ticks.length - 1];
      const x = (i) => padL + (n === 1 ? 0 : (i / (n - 1)) * (W - padL - padR));
      const y = (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (H - padT - padB);
      const xs = series[0].points.map((p) => p[0]);
      const xticks = [0, Math.floor((n - 1) / 3), Math.floor((2 * (n - 1)) / 3), n - 1].filter((v, i, a) => a.indexOf(v) === i);
      let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="${escH(series.map((s) => s.name).join(", "))} chart">`;
      svg += `<defs>${series.map((s, k) => `<linearGradient id="g${k}${el.id || ""}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${s.color}" stop-opacity=".28"/><stop offset="1" stop-color="${s.color}" stop-opacity="0"/></linearGradient>`).join("")}</defs>`;
      svg += ticks.map((t) => `<line x1="${padL}" x2="${W - padR}" y1="${y(t)}" y2="${y(t)}" class="grid${t === 0 ? " zero" : ""}"/><text x="${padL - 8}" y="${y(t) + 4}" text-anchor="end" class="axis">${escH(yFmt(t))}</text>`).join("");
      svg += xticks.map((i) => `<text x="${x(i)}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}" class="axis">${escH(xFmt(xs[i]))}</text>`).join("");
      series.forEach((s, k) => {
        const pts = s.points.map((p, i) => (p[1] === null ? null : [x(i), y(p[1])])).filter(Boolean);
        const d = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join("");
        if (area && k === 0) svg += `<path d="${d}L${pts[pts.length - 1][0]},${y(Math.max(lo, Math.min(0, hi)) )}L${pts[0][0]},${y(Math.max(lo, Math.min(0, hi)))}Z" fill="url(#g${k}${el.id || ""})" class="area-fill"/>`;
        svg += `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" pathLength="1" class="draw${s.dash ? " dash" : ""}"/>`;
      });
      svg += `<line class="xhair" y1="${padT}" y2="${H - padB}" x1="0" x2="0" style="opacity:0"/>`;
      svg += series.map((s, k) => `<circle class="dot" data-k="${k}" r="4.5" fill="${s.color}" style="opacity:0"/>`).join("");
      svg += `<rect class="hit" x="${padL}" y="0" width="${W - padL - padR}" height="${H}" fill="transparent"/></svg>`;
      el.innerHTML = svg + (series.length > 1 ? `<div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${escH(s.name)}</span>`).join("")}</div>` : "");
      const root = el.querySelector("svg"), tip = tooltip(el), hair = root.querySelector(".xhair"), dots = root.querySelectorAll(".dot");
      const move = (ev) => {
        const b = root.getBoundingClientRect(), px = ((ev.touches ? ev.touches[0].clientX : ev.clientX) - b.left) * (W / b.width);
        const i = Math.max(0, Math.min(n - 1, Math.round(((px - padL) / (W - padL - padR)) * (n - 1))));
        hair.setAttribute("x1", x(i)); hair.setAttribute("x2", x(i)); hair.style.opacity = "1";
        let rows = "";
        series.forEach((s, k) => {
          const v = s.points[i] ? s.points[i][1] : null;
          if (v === null || v === undefined) { dots[k].style.opacity = "0"; return; }
          dots[k].setAttribute("cx", x(i)); dots[k].setAttribute("cy", y(v)); dots[k].style.opacity = "1";
          rows += `<div><i style="background:${s.color}"></i>${escH(s.name)} <b>${escH(yFmt(v))}</b></div>`;
        });
        tip.show(`<div class="t-h">${escH(xFmt(xs[i], true))}</div>${rows}`, (x(i) / W) * b.width, (padT / H) * b.height + 10);
      };
      root.querySelector(".hit").addEventListener("mousemove", move);
      root.querySelector(".hit").addEventListener("touchmove", move, { passive: true });
      root.querySelector(".hit").addEventListener("mouseleave", () => { tip.hide(); hair.style.opacity = "0"; dots.forEach((d) => (d.style.opacity = "0")); });
    });
  }

  // ---- bar chart (signed values supported; negative bars use --neg) -----------------------
  function bars(el, { data, height = 220, fmt = (v) => num(v), labelFmt = (l) => l, color = "var(--s1)", emptyMsg } = {}) {
    data = (data || []).filter((d) => d.value !== null && d.value !== undefined);
    if (!data.length) return empty(el, emptyMsg);
    responsive(el, () => {
      const W = Math.max(280, el.clientWidth || 600), H = height, padL = 56, padR = 10, padT = 12, padB = 30;
      const vals = data.map((d) => d.value), ticks = niceTicks(Math.min(0, ...vals), Math.max(0, ...vals));
      const lo = ticks[0], hi = ticks[ticks.length - 1];
      const y = (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (H - padT - padB);
      const slot = (W - padL - padR) / data.length, bw = Math.max(3, Math.min(42, slot - 2));
      const every = Math.ceil(data.length / Math.max(2, Math.floor((W - padL) / 64)));
      let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="Bar chart">`;
      svg += ticks.map((t) => `<line x1="${padL}" x2="${W - padR}" y1="${y(t)}" y2="${y(t)}" class="grid${t === 0 ? " zero" : ""}"/><text x="${padL - 8}" y="${y(t) + 4}" text-anchor="end" class="axis">${escH(fmt(t))}</text>`).join("");
      data.forEach((d, i) => {
        const cx = padL + slot * i + slot / 2, y0 = y(0), y1 = y(d.value), top = Math.min(y0, y1), h = Math.max(1, Math.abs(y1 - y0));
        const r = Math.min(4, bw / 2, h);
        const path = d.value >= 0
          ? `M${cx - bw / 2},${y0}V${top + r}Q${cx - bw / 2},${top} ${cx - bw / 2 + r},${top}H${cx + bw / 2 - r}Q${cx + bw / 2},${top} ${cx + bw / 2},${top + r}V${y0}Z`
          : `M${cx - bw / 2},${y0}V${top + h - r}Q${cx - bw / 2},${top + h} ${cx - bw / 2 + r},${top + h}H${cx + bw / 2 - r}Q${cx + bw / 2},${top + h} ${cx + bw / 2},${top + h - r}V${y0}Z`;
        svg += `<path d="${path}" fill="${d.color || (d.value < 0 ? "var(--neg)" : color)}" class="bar grow" style="animation-delay:${Math.min(i * 18, 400)}ms" data-i="${i}"/>`;
        svg += `<rect x="${padL + slot * i}" y="${padT}" width="${slot}" height="${H - padT - padB}" fill="transparent" class="hitbar" data-i="${i}"/>`;
        if (i % every === 0) svg += `<text x="${cx}" y="${H - 10}" text-anchor="middle" class="axis">${escH(labelFmt(d.label))}</text>`;
      });
      el.innerHTML = svg + "</svg>";
      const root = el.querySelector("svg"), tip = tooltip(el);
      root.querySelectorAll(".hitbar").forEach((r) => {
        r.addEventListener("mouseenter", () => {
          const i = +r.dataset.i, d = data[i], b = root.getBoundingClientRect();
          root.querySelectorAll(".bar").forEach((p) => p.classList.toggle("dim", +p.dataset.i !== i));
          tip.show(`<div class="t-h">${escH(d.tip || d.label)}</div><b>${escH(fmt(d.value))}</b>${d.sub ? `<div class="muted">${escH(d.sub)}</div>` : ""}`,
            ((padL + slot * i + slot / 2) / W) * b.width, (Math.min(y(0), y(d.value)) / H) * b.height);
        });
      });
      root.addEventListener("mouseleave", () => { tip.hide(); root.querySelectorAll(".bar").forEach((p) => p.classList.remove("dim")); });
    });
  }

  // ---- candlesticks: [[day, open, high, low, close], ...] --------------------------------
  // Up sessions are hollow, down sessions filled, so direction never depends on colour alone.
  function candles(el, { candles: rows, height = 280, fmt = (v) => num(v, 0), dayFmt = (d) => d, emptyMsg } = {}) {
    if (!rows || !rows.length) return empty(el, emptyMsg);
    responsive(el, () => {
      const W = Math.max(280, el.clientWidth || 600), H = height, padL = 62, padR = 10, padT = 12, padB = 28;
      const ticks = niceTicks(Math.min(...rows.map((r) => r[3])), Math.max(...rows.map((r) => r[2])), 5);
      const lo = ticks[0], hi = ticks[ticks.length - 1];
      const y = (v) => padT + (1 - (v - lo) / (hi - lo || 1)) * (H - padT - padB);
      const slot = (W - padL - padR) / rows.length, bw = Math.max(2, Math.min(12, slot * 0.62));
      const n = rows.length, xticks = [0, Math.floor(n / 3), Math.floor((2 * n) / 3), n - 1].filter((v, i, a) => a.indexOf(v) === i);
      let svg = `<svg viewBox="0 0 ${W} ${H}" width="100%" height="${H}" role="img" aria-label="Daily candlestick chart, ${n} sessions">`;
      svg += ticks.map((t) => `<line x1="${padL}" x2="${W - padR}" y1="${y(t)}" y2="${y(t)}" class="grid"/><text x="${padL - 8}" y="${y(t) + 4}" text-anchor="end" class="axis">${escH(fmt(t))}</text>`).join("");
      rows.forEach((r, i) => {
        const [, o, h, l, c] = r, up = c >= o, cx = padL + slot * i + slot / 2, col = up ? "var(--up)" : "var(--down)";
        const top = y(Math.max(o, c)), bh = Math.max(1, Math.abs(y(o) - y(c)));
        svg += `<g class="candle" style="animation-delay:${Math.min(i * 8, 500)}ms" data-i="${i}"><line x1="${cx}" x2="${cx}" y1="${y(h)}" y2="${y(l)}" stroke="${col}" stroke-width="1.2"/>
          <rect x="${cx - bw / 2}" y="${top}" width="${bw}" height="${bh}" rx="1" fill="${up ? "var(--surface)" : col}" stroke="${col}" stroke-width="1.2"/></g>`;
      });
      svg += xticks.map((i) => `<text x="${padL + slot * i + slot / 2}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === n - 1 ? "end" : "middle"}" class="axis">${escH(dayFmt(rows[i][0]))}</text>`).join("");
      svg += `<line class="xhair" y1="${padT}" y2="${H - padB}" style="opacity:0"/><rect class="hit" x="${padL}" y="0" width="${W - padL - padR}" height="${H}" fill="transparent"/></svg>`;
      el.innerHTML = svg;
      const root = el.querySelector("svg"), tip = tooltip(el), hair = root.querySelector(".xhair");
      const move = (ev) => {
        const b = root.getBoundingClientRect(), px = ((ev.touches ? ev.touches[0].clientX : ev.clientX) - b.left) * (W / b.width);
        const i = Math.max(0, Math.min(n - 1, Math.floor((px - padL) / slot))), [d, o, h, l, c] = rows[i], cx = padL + slot * i + slot / 2;
        const prev = i > 0 ? rows[i - 1][4] : null, chg = prev ? ((c - prev) / prev) * 100 : null;
        hair.setAttribute("x1", cx); hair.setAttribute("x2", cx); hair.style.opacity = "1";
        tip.show(`<div class="t-h">${escH(dayFmt(d, true))}</div><div class="ohlc"><span>O</span><b>${fmt(o)}</b><span>H</span><b>${fmt(h)}</b><span>L</span><b>${fmt(l)}</b><span>C</span><b>${fmt(c)}</b></div>${chg === null ? "" : `<div class="${chg >= 0 ? "pos" : "neg"}">${chg >= 0 ? "▲" : "▼"} ${num(Math.abs(chg), 2)}% vs previous close</div>`}`,
          (cx / W) * b.width, (padT / H) * b.height + 10);
      };
      root.querySelector(".hit").addEventListener("mousemove", move);
      root.querySelector(".hit").addEventListener("touchmove", move, { passive: true });
      root.querySelector(".hit").addEventListener("mouseleave", () => { tip.hide(); hair.style.opacity = "0"; });
    });
  }

  window.Charts = { ring, spark, line, bars, candles, num, empty };
})();
