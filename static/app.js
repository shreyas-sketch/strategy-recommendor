// User panel: today's pick, market check, account (profile, phone, password, theme, WhatsApp).
let horizon = "1d";
let todayLoaded = false;
let me = null;

function showTab(tab) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  ["today", "market", "settings"].forEach((t) => $(`tab-${t}`).classList.toggle("hidden", t !== tab));
  hide($("error"));
  if (tab === "today" && !todayLoaded) loadToday();
  try { sessionStorage.setItem("sr_tab", tab); } catch {}
}

const fmtDate = (iso) => { if (!iso) return "—"; const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  return isNaN(d) ? iso : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); };

function renderMe(m) {
  me = m;
  const first = m.first_name || (m.name || "").split(" ")[0] || "there";
  const hour = new Date().getHours();
  $("greeting").textContent = `${hour < 12 ? "Good morning" : hour < 17 ? "Good afternoon" : "Good evening"}, ${first}`;
  $("who").textContent = m.name;
  $("avatar").textContent = $("avatar-lg").textContent = initials(m.name);
  $("p-name").textContent = m.name;
  $("p-badges").innerHTML = `<span class="badge ${esc(m.status)}">${esc(m.status.charAt(0).toUpperCase() + m.status.slice(1))}</span>` +
    (m.phone ? (m.phone_verified ? '<span class="badge good">WhatsApp verified</span>' : '<span class="badge warn">WhatsApp not verified</span>') : "") +
    (m.email ? `<span class="badge info nocap" style="text-transform:none">${esc(m.email)}</span>` : "");
  $("pf-first").value = m.first_name || ""; $("pf-last").value = m.last_name || ""; $("pf-email").value = m.email || "";
  $("ph-current").textContent = m.phone ? `+${m.phone}` : "No number yet";
  $("ph-badge").innerHTML = m.phone ? (m.phone_verified ? '<span class="badge good">verified</span>' : '<span class="badge warn">not verified</span>') : "";
  $("ph-open").textContent = !m.phone ? "Add number" : m.phone_verified ? "Change number" : "Verify or change";
  $("p-since").textContent = fmtDate(m.created); $("p-last").textContent = fmtDate(m.last_login);
  $("pw-cur-wrap").classList.toggle("hidden", !m.has_password);
  $("opt-in").checked = m.notify_opt_in;
  $("opt-in").disabled = !m.phone;
  $("opt-in-label").textContent = m.phone ? `Send me today's strategy on WhatsApp at ${m.notify_time} IST`
    : "WhatsApp messages need a phone number — add one in your profile.";
  $("opt-in-note").textContent = m.notifications_live
    ? "Messages go out on trading days. You can turn this off anytime."
    : "Daily messages aren't switched on by the admin yet — your choice is saved for when they are.";
  srTheme.adopt(m.theme);
  markTheme();
}

async function loadMe() { renderMe(await api("/api/me")); }

async function loadRegime() {
  // Shown only when the admin has switched the market-regime panel on (the API answers 404 otherwise).
  try { $("regime-panel").innerHTML = regimeHTML(await api("/api/regime/today", { noRedirect: true })); }
  catch { $("regime-panel").innerHTML = ""; }
}

async function loadToday() {
  loadRegime();
  $("today-loading").classList.remove("hidden");
  $("today-result").innerHTML = "";
  try {
    const payload = await api("/api/me/today");
    $("today-result").innerHTML = recHTML(payload, { daily: true });
    if (payload.meta?.day) $("today-chip").textContent = `For ${new Date(payload.meta.day + "T00:00:00").toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "short" })}`;
    todayLoaded = true;
  } catch (err) { showError($("error"), err); }
  finally { hide($("today-loading")); }
}

// ---- account ----------------------------------------------------------------
$("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ok = fieldError($("pf-first"), validators.name($("pf-first").value, "First name"))
    & fieldError($("pf-last"), validators.name($("pf-last").value, "Last name"))
    & fieldError($("pf-email"), validators.email($("pf-email").value));
  if (!ok) return;
  await busy($("pf-save"), async () => {
    try {
      renderMe(await api("/api/me", { method: "PATCH", json: { first_name: $("pf-first").value, last_name: $("pf-last").value, email: $("pf-email").value } }));
      toast("Profile saved.");
    } catch (err) { toast(err.message, "err"); }
  }, "Saving…");
});

$("ph-open").onclick = () => {
  $("phone-form").classList.toggle("hidden");
  if (!$("phone-form").classList.contains("hidden")) $("ph-new").focus();
};
$("ph-send").onclick = async () => {
  if (!fieldError($("ph-new"), validators.phone($("ph-new").value))) return;
  try {
    const r = await api("/api/me/phone/start", { method: "POST", json: { phone: $("ph-new").value } });
    toast(r.message); $("ph-code-wrap").classList.remove("hidden"); $("ph-code").focus(); cooldown($("ph-send"), 30);
  } catch (err) { toast(err.message, "err"); }
};
$("phone-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await busy($("ph-verify"), async () => {
    try {
      renderMe(await api("/api/me/phone/verify", { method: "POST", json: { phone: $("ph-new").value, code: $("ph-code").value } }));
      $("phone-form").reset(); hide($("phone-form")); hide($("ph-code-wrap")); toast("WhatsApp number verified.");
    } catch (err) { toast(err.message, "err"); }
  });
});

bindMeter($("pw-new"), $("pw-meter"));
$("pw-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw = $("pw-new").value;
  const ok = fieldError($("pw-new"), validators.password(pw)) & fieldError($("pw-new2"), pw === $("pw-new2").value ? "" : "Passwords do not match");
  if (!ok) return;
  await busy($("pw-save"), async () => {
    try {
      await api("/api/me/password", { method: "POST", json: { current_password: $("pw-cur").value, new_password: pw, confirm_password: $("pw-new2").value } });
      e.target.reset(); bindMeter($("pw-new"), $("pw-meter")); $("pw-msg").textContent = "";
      toast("Password updated. Other devices were signed out."); loadMe();
    } catch (err) { $("pw-msg").textContent = err.message; $("pw-msg").className = "small error"; }
  }, "Updating…");
});

function markTheme() {
  document.querySelectorAll(".theme-choice").forEach((b) => b.classList.toggle("on", b.dataset.pref === srTheme.get()));
}
$("theme-choices").addEventListener("click", (e) => { const b = e.target.closest(".theme-choice"); if (b) srTheme.set(b.dataset.pref); });
document.addEventListener("themechange", markTheme);
document.addEventListener("themesave", (e) => { api("/api/me/theme", { method: "PUT", json: { theme: e.detail } }).catch(() => {}); });

$("opt-in").onchange = async (e) => {
  try { await api("/api/me/notifications", { method: "PUT", json: { opt_in: e.target.checked } }); toast(e.target.checked ? "Daily WhatsApp message on." : "Daily WhatsApp message off."); }
  catch (err) { e.target.checked = !e.target.checked; showError($("error"), err); }
};

$("logout").onclick = async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); location.href = "/login"; };
$("user-chip").onclick = () => showTab("settings");

// ---- market check -------------------------------------------------------------
let marketOpts = null;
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
  marketOpts = await api("/api/options");
  $("instrument-select").innerHTML = marketOpts.instruments.map((i) =>
    `<option value="${esc(i.key)}">${esc(i.label)} (${i.strategies.length} strateg${i.strategies.length === 1 ? "y" : "ies"})</option>`).join("") +
    (marketOpts.any_symbol ? '<option value="__other">Other NSE stock…</option>' : "");
  $("horizons").innerHTML = marketOpts.horizons.map((h) => `<button type="button" data-h="${esc(h.key)}" class="${h.key === horizon ? "on" : ""}">${esc(h.label)}</button>`).join("");
  $("horizons").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    horizon = b.dataset.h;
    [...$("horizons").children].forEach((x) => x.classList.toggle("on", x === b));
    marketHint();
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

$("tabs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) showTab(b.dataset.tab); });

(async () => {
  try { await loadMe(); } catch { return; }   // 401 -> api() already redirects to /login
  if (new URLSearchParams(location.search).get("welcome")) { toast(`Welcome aboard, ${me.first_name || me.name}! Your account is ready.`); history.replaceState(null, "", "/"); }
  initMarket().catch(() => {});
  let tab = "today";
  try { tab = sessionStorage.getItem("sr_tab") || "today"; } catch {}
  if (!$(`tab-${tab}`)) tab = "today";   // e.g. a remembered tab that no longer exists
  showTab(tab);
})();
