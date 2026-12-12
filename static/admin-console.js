// Admin console shell: navigation, dashboard, user management, audit log, sign-up settings, theme,
// and the shared daily pick. Uses api(), esc(), showError() and `me` from admin.js.

const VIEW_TITLES = { overview: "Dashboard", users: "Users", selector: "Strategy selector", strategies: "Strategies",
  expiry: "Expiry calendar", notify: "WhatsApp", ai: "AI & spend", admins: "Admins", audit: "Audit log", settings: "Settings" };
const STATUS_LABEL = { active: "Active", pending: "Pending", inactive: "Inactive", suspended: "Suspended" };
const fmtDay = (iso) => { if (!iso) return "—"; const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  return isNaN(d) ? esc(iso) : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }); };
const userName = (u) => [u.first_name, u.last_name].filter(Boolean).join(" ") || u.name || "—";
const statusBadge = (s) => `<span class="badge ${esc(s)}">${esc(STATUS_LABEL[s] || s)}</span>`;
const phoneBadge = (u) => !u.phone ? '<span class="muted small">no phone</span>'
  : u.phone_verified ? '<span class="badge good">Verified</span>' : '<span class="badge warn">Unverified</span>';

function toast(msg, kind = "ok") {
  let box = document.querySelector(".toasts");
  if (!box) { box = document.createElement("div"); box.className = "toasts"; box.setAttribute("role", "status"); document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = `toast ${kind === "err" ? "err" : ""}`; t.textContent = msg; box.appendChild(t);
  setTimeout(() => { t.style.opacity = "0"; t.style.transition = "opacity .3s"; setTimeout(() => t.remove(), 300); }, 3800);
}

// ---- navigation -----------------------------------------------------------------
const loaders = {};
function go(view) {
  if (!VIEW_TITLES[view]) view = "overview";
  const btn = document.querySelector(`.nav-item[data-view="${view}"]`);
  if (btn && getComputedStyle(btn).display === "none") view = "overview";      // master-only view for a sub-admin
  document.querySelectorAll("[data-view-pane]").forEach((p) => p.classList.toggle("hidden", p.dataset.viewPane !== view));
  document.querySelectorAll(".nav-item[data-view]").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  $("view-title").textContent = VIEW_TITLES[view];
  document.title = `${VIEW_TITLES[view]} · Admin console`;
  $("panel").classList.remove("nav-open");
  try { sessionStorage.setItem("sr_admin_view", view); } catch {}
  if (history.replaceState) history.replaceState(null, "", `#${view}`);
  clearError();
  loaders[view]?.();
  window.scrollTo({ top: 0 });
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-view], [data-goto]");
  if (b && !b.closest(".drawer")) { e.preventDefault(); go(b.dataset.view || b.dataset.goto); }
});
$("menu-btn").onclick = () => $("panel").classList.toggle("nav-open");
$("scrim").onclick = () => $("panel").classList.remove("nav-open");

// ---- dashboard -----------------------------------------------------------------
async function loadStats() {
  const s = await api("/api/admin/users/stats");
  const pct = (n) => (s.total ? `${Math.round((n / s.total) * 100)}% of all users` : "—");
  const tiles = [
    ["Total users", s.total, "", "", `${s.recent} joined in the last ${s.recent_days} days`],
    ["Active", s.active, "good", "active", pct(s.active)],
    ["Inactive / suspended", s.inactive + s.suspended, "bad", "inactive", `${s.suspended} suspended`],
    ["Pending approval", s.pending, "warn", "pending", s.pending ? "waiting for you" : "none waiting"],
    ["Phone verified", s.phone_verified, "info", "v1", pct(s.phone_verified)],
    ["Unverified phone", s.phone_unverified, "warn", "v0", pct(s.phone_unverified)],
  ];
  const KI = {
    "": '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
    active: '<path d="M22 11.1V12a10 10 0 1 1-5.9-9.1"/><path d="M22 4L12 14l-3-3"/>',
    inactive: '<circle cx="12" cy="12" r="10"/><path d="M4.9 4.9l14.2 14.2"/>',
    pending: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
    v1: '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    v0: '<rect x="5" y="2" width="14" height="20" rx="2"/><path d="M12 18h.01"/>' };
  $("kpis").innerHTML = tiles.map(([k, v, cls, f, d]) => `<button type="button" class="kpi ${cls}" data-filter="${f}">
      <span class="kpi-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${KI[f]}</svg></span>
      <div class="k">${esc(k)}</div><div class="v">${Number(v).toLocaleString()}</div><div class="d">${esc(d)}</div></button>`).join("");
  // One bar per calendar day; a day with no sign-ups is a real zero (it is a count of rows).
  const byDay = Object.fromEntries((s.registrations_by_day || []).map((r) => [r.day, r.n]));
  const days = [];
  for (let i = 29; i >= 0; i--) { const d = new Date(Date.now() - i * 86400000).toISOString().slice(0, 10); days.push({ label: d, value: byDay[d] || 0 }); }
  const total30 = days.reduce((a, d) => a + d.value, 0);
  $("reg-chart-note").textContent = `Accounts created per day (UTC), last 30 days · ${total30} in total`;
  Charts.bars($("reg-chart"), { data: days.map((d) => ({ ...d, tip: new Date(d.label + "T00:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) })),
    fmt: (v) => Number(v).toLocaleString(undefined, { maximumFractionDigits: 1 }), height: 180,
    labelFmt: (d) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "short" }) });
  $("recent-users").innerHTML = s.recent_users.length ? s.recent_users.map((u) => `<li data-open="${u.id}" tabindex="0">
      <span class="avatar">${esc(userName(u).trim().split(/\s+/).slice(0, 2).map((p) => p[0] || "").join("").toUpperCase() || "·")}</span><div class="who"><b>${esc(userName(u))}</b><span class="muted small">${esc(u.email || (u.phone ? "+" + u.phone : "—"))}</span></div>
      <div class="when"><span class="small muted">${esc(ago(u.created))}</span>${statusBadge(u.status)}</div></li>`).join("")
    : `<li class="empty">No users yet.</li>`;
  loadActivity().catch(() => {});
  const r = s.registration;
  const line = (ok, text) => `<div class="spread"><span>${text}</span>${ok}</div>`;
  $("ov-status").innerHTML = [
    line(r.open ? '<span class="badge good">Open</span>' : '<span class="badge inactive">Closed</span>', "Self-registration"),
    line(r.requires_approval ? '<span class="badge warn">Required</span>' : '<span class="badge inactive">Off</span>', "Admin approval for new sign-ups"),
    line(r.otp_provider ? `<span class="badge good">${esc(r.otp_provider === "aisensy" ? "AiSensy" : "Dev log")}</span>` : '<span class="badge bad">Not configured</span>', "WhatsApp verification codes"),
  ].join("") + (r.otp_provider ? "" : '<p class="small notice" style="margin:4px 0 0">Set AISENSY_API_KEY and the login-code campaign (WhatsApp page) so people can register and reset passwords.</p>');
  $("reg-open").checked = r.open; $("reg-approval").checked = r.requires_approval;
  $("reg-provider").textContent = r.otp_provider ? `Verification codes are sent with ${r.otp_provider === "aisensy" ? "AiSensy (WhatsApp)" : "the development log"}.`
    : "WhatsApp codes are not configured, so sign-up and password reset are unavailable until they are.";
}
$("kpis").addEventListener("click", (e) => {
  const k = e.target.closest(".kpi"); if (!k) return;
  const f = k.dataset.filter;
  $("u-status").value = ["active", "inactive", "pending"].includes(f) ? f : "";
  $("u-verified").value = f === "v1" ? "1" : f === "v0" ? "0" : "";
  $("u-q").value = ""; uState.page = 1; go("users");
});
$("recent-users").addEventListener("click", (e) => { const tr = e.target.closest("[data-open]"); if (tr) openUser(Number(tr.dataset.open)); });
$("recent-users").addEventListener("keydown", (e) => { const tr = e.target.closest("[data-open]"); if (tr && e.key === "Enter") openUser(Number(tr.dataset.open)); });

function ago(iso) {
  if (!iso) return "—";
  const t = new Date(iso.length === 10 ? iso + "T00:00:00" : iso).getTime(); if (isNaN(t)) return iso;
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (m < 1) return "just now"; if (m < 60) return `${m} min${m === 1 ? "" : "s"} ago`;
  const h = Math.round(m / 60); if (h < 24) return `${h} hour${h === 1 ? "" : "s"} ago`;
  const d = Math.round(h / 24); if (d < 30) return `${d} day${d === 1 ? "" : "s"} ago`;
  return new Date(t).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}
async function loadActivity() {
  const { entries } = await api("/api/admin/audit?limit=6");
  $("ov-activity").innerHTML = entries.length ? entries.map((a) => `<li><span class="dot-i"></span><div><b>${esc(ACTION_LABEL[a.action] || a.action)}</b>
      ${a.target_user_id ? `<span class="muted small">· user #${esc(a.target_user_id)}</span>` : ""}<div class="muted small">${esc(a.admin_email)} · ${esc(ago(a.ts))}</div></div></li>`).join("")
    : `<li class="empty">No admin activity yet.</li>`;
}

// ---- users table -----------------------------------------------------------------
const uState = { page: 1, pages: 1 };
let searchTimer = null;
async function fetchUsers() {
  const q = new URLSearchParams({ q: $("u-q").value.trim(), status: $("u-status").value, verified: $("u-verified").value,
    sort: $("u-sort").value, page: uState.page, per_page: $("u-per").value });
  const r = await api(`/api/admin/users?${q}`);
  Object.assign(uState, { page: r.page, pages: r.pages });
  const master = me?.role === "master";
  $("users-table").innerHTML = `<tr><th class="num">ID</th><th>First name</th><th>Last name</th><th>Email</th><th>Phone</th>
      <th>Phone status</th><th>Registered</th><th>Status</th><th class="num">Actions</th></tr>` +
    (r.users.length ? r.users.map((u) => `<tr>
      <td class="num muted">${u.id}</td><td><b>${esc(u.first_name || "—")}</b></td><td>${esc(u.last_name || "—")}</td>
      <td class="small">${esc(u.email || "—")}</td><td class="small" style="white-space:nowrap">${u.phone ? "+" + esc(u.phone) : "—"}</td>
      <td>${phoneBadge(u)}</td><td class="small" style="white-space:nowrap">${fmtDay(u.created)}${u.registered_via === "self" ? '<div class="muted small">self sign-up</div>' : ""}</td>
      <td>${statusBadge(u.status)}</td>
      <td><div class="actions"><button class="sm" data-open="${u.id}">View</button>
        ${u.status === "active" ? `<button class="sm" data-status="inactive" data-id="${u.id}">Deactivate</button>`
          : `<button class="sm" data-status="active" data-id="${u.id}">${u.status === "pending" ? "Approve" : "Activate"}</button>`}
        ${master ? `<button class="icon danger" data-del="${u.id}" data-name="${esc(userName(u))}" aria-label="Delete ${esc(userName(u))}" title="Delete user"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/></svg></button>` : ""}</div></td></tr>`).join("")
      : `<tr><td colspan="9" class="empty">No users match these filters.</td></tr>`);
  const from = r.total ? (r.page - 1) * r.per_page + 1 : 0;
  $("u-count").textContent = `${from}–${Math.min(r.total, r.page * r.per_page)} of ${r.total.toLocaleString()} users`;
  $("u-page").textContent = `Page ${r.page} of ${r.pages}`;
  $("u-prev").disabled = r.page <= 1; $("u-next").disabled = r.page >= r.pages;
}
window.loadUsers = async () => { await fetchUsers(); loadStats().catch(() => {}); };
$("u-q").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { uState.page = 1; fetchUsers().catch(showError); }, 250); });
["u-status", "u-verified", "u-sort", "u-per"].forEach((id) => $(id).addEventListener("change", () => { uState.page = 1; fetchUsers().catch(showError); }));
$("u-prev").onclick = () => { uState.page -= 1; fetchUsers().catch(showError); };
$("u-next").onclick = () => { uState.page += 1; fetchUsers().catch(showError); };
$("add-user-btn").onclick = () => { $("add-users-card").classList.toggle("hidden"); if (!$("add-users-card").classList.contains("hidden")) $("p-name").focus(); };

async function setStatus(id, status) {
  await api(`/api/admin/users/${id}`, { method: "PATCH", body: JSON.stringify({ status }) });
  toast(`User ${status === "active" ? "activated" : status === "suspended" ? "suspended" : "deactivated"}.`);
  await window.loadUsers();
}
async function deleteUser(id, name) {
  if (!confirm(`Delete ${name} and all their data (sessions, message history)? This cannot be undone.`)) return false;
  await api(`/api/admin/users/${id}`, { method: "DELETE" });
  toast(`${name} was deleted.`);
  await window.loadUsers();
  return true;
}
$("users-table").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b) return;
  try {
    if (b.dataset.open) openUser(Number(b.dataset.open));
    else if (b.dataset.status) await setStatus(b.dataset.id, b.dataset.status);
    else if (b.dataset.del) await deleteUser(b.dataset.del, b.dataset.name);
  } catch (err) { toast(err.message, "err"); }
});

// ---- user drawer -------------------------------------------------------------------
let drawerUser = null;
function closeDrawer() { $("drawer").classList.remove("open"); $("overlay").classList.remove("open"); $("drawer").setAttribute("aria-hidden", "true"); }
$("d-close").onclick = closeDrawer; $("overlay").onclick = closeDrawer;
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

const ACTION_LABEL = { "user.update": "Details updated", "user.create": "Added by an admin", "user.delete": "Deleted",
  "user.reinvite": "New invite link (password cleared)", "user.password_reset_link": "Password-reset link created",
  "user.status.active": "Activated", "user.status.inactive": "Deactivated", "user.status.suspended": "Suspended", "user.status.pending": "Set to pending" };

async function openUser(id) {
  try {
    const { user: u, audit } = await api(`/api/admin/users/${id}`);
    drawerUser = u;
    $("d-title").textContent = userName(u);
    $("d-body").innerHTML = `
      <div class="profile-head"><span class="avatar lg">${esc((userName(u).match(/\b\p{L}/gu) || ["?"]).slice(0, 2).join("").toUpperCase())}</span>
        <div><b style="font-size:17px">${esc(userName(u))}</b><div class="chips" style="margin-top:6px">${statusBadge(u.status)} ${phoneBadge(u)}
        ${u.has_password ? '<span class="badge info">Password set</span>' : '<span class="badge inactive">No password</span>'}</div></div></div>
      <dl class="kv" style="margin-bottom:18px"><dt>User ID</dt><dd>${u.id}</dd><dt>Registered</dt><dd>${fmtDay(u.created)} · ${u.registered_via === "self" ? "self sign-up" : "added by an admin"}</dd>
        <dt>Last sign-in</dt><dd>${fmtDay(u.last_login)}</dd><dt>Last change</dt><dd>${fmtDay(u.updated)}</dd>
        <dt>WhatsApp daily</dt><dd>${u.notify_opt_in ? "Opted in" : "Off"}</dd><dt>Theme</dt><dd style="text-transform:capitalize">${esc(u.theme)}</dd></dl>
      <form id="d-form" novalidate>
        <div class="field-row"><div class="field"><label for="d-first">First name</label><input id="d-first" value="${esc(u.first_name)}"></div>
          <div class="field"><label for="d-last">Last name</label><input id="d-last" value="${esc(u.last_name)}"></div></div>
        <div class="field"><label for="d-email">Email</label><input id="d-email" type="email" value="${esc(u.email || "")}"></div>
        <div class="field"><label for="d-phone">Phone</label><input id="d-phone" type="tel" value="${esc(u.phone || "")}">
          <div class="hint">Changing the number marks it unverified until the user confirms it on WhatsApp.</div></div>
        <div class="field"><label for="d-status">Account status</label><select id="d-status">${Object.entries(STATUS_LABEL).map(([k, v]) =>
          `<option value="${k}" ${k === u.status ? "selected" : ""}>${v}</option>`).join("")}</select></div>
        <button class="primary" id="d-save">Save changes</button>
      </form>
      <h3 style="margin-top:24px">Password</h3>
      <p class="small muted" style="margin-top:0">Passwords are stored as one-way hashes and can't be viewed by anyone. Create a single-use reset link and send it to the user privately; their current password keeps working until they use it.</p>
      <button type="button" id="d-reset">Create password-reset link</button>
      <div id="d-reset-out" class="hidden" style="margin-top:10px"></div>
      <h3 style="margin-top:24px">History</h3>
      ${audit.length ? `<ul class="timeline">${audit.map((a) => `<li><b>${esc(ACTION_LABEL[a.action] || a.action)}</b>
        <div class="muted">${esc(new Date(a.ts).toLocaleString())} · ${esc(a.admin_email)}</div></li>`).join("")}</ul>` : '<p class="small muted">No admin changes yet.</p>'}`;
    const master = me?.role === "master";
    $("d-foot").innerHTML = `${u.status !== "suspended" ? `<button type="button" data-dstatus="suspended">Suspend</button>` : ""}
      ${u.status === "active" ? `<button type="button" data-dstatus="inactive">Deactivate</button>` : `<button type="button" data-dstatus="active">${u.status === "pending" ? "Approve" : "Activate"}</button>`}
      ${master ? `<button type="button" class="danger solid" id="d-delete">Delete user</button>` : ""}`;
    $("drawer").classList.add("open"); $("overlay").classList.add("open"); $("drawer").setAttribute("aria-hidden", "false");
    $("d-form").addEventListener("submit", saveDrawer);
    $("d-reset").onclick = resetLink;
  } catch (err) { toast(err.message, "err"); }
}
async function saveDrawer(e) {
  e.preventDefault();
  const body = { first_name: $("d-first").value, last_name: $("d-last").value, email: $("d-email").value,
                 phone: $("d-phone").value, status: $("d-status").value };
  try {
    await api(`/api/admin/users/${drawerUser.id}`, { method: "PATCH", body: JSON.stringify(body) });
    toast("User updated."); await window.loadUsers(); openUser(drawerUser.id);
  } catch (err) { toast(err.message, "err"); }
}
async function resetLink() {
  try {
    const r = await api(`/api/admin/users/${drawerUser.id}/password-reset`, { method: "POST" });
    $("d-reset-out").innerHTML = `<div class="notice info small">Send this link to ${esc(userName(drawerUser))} privately. It works once and expires in ${r.expires_in_days} days. It is shown only now.</div>
      <div class="invite-box" style="margin-top:8px">${esc(r.reset_url)}</div><button type="button" class="sm" id="d-copy" style="margin-top:8px">Copy link</button>`;
    $("d-reset-out").classList.remove("hidden");
    $("d-copy").onclick = () => navigator.clipboard?.writeText(r.reset_url).then(() => toast("Link copied."));
  } catch (err) { toast(err.message, "err"); }
}
$("d-foot").addEventListener("click", async (e) => {
  const b = e.target.closest("button"); if (!b || !drawerUser) return;
  try {
    if (b.dataset.dstatus) {
      if (b.dataset.dstatus === "suspended" && !confirm(`Suspend ${userName(drawerUser)}? They are signed out and can't sign in until reactivated.`)) return;
      await setStatus(drawerUser.id, b.dataset.dstatus); openUser(drawerUser.id);
    } else if (b.id === "d-delete" && await deleteUser(drawerUser.id, userName(drawerUser))) closeDrawer();
  } catch (err) { toast(err.message, "err"); }
});

// ---- audit log ---------------------------------------------------------------------
async function loadAudit() {
  const { entries } = await api("/api/admin/audit?limit=200");
  $("audit-table").innerHTML = `<tr><th>When</th><th>Admin</th><th>Action</th><th class="num">User ID</th><th>Details</th></tr>` +
    (entries.length ? entries.map((a) => `<tr><td class="small" style="white-space:nowrap">${esc(new Date(a.ts).toLocaleString())}</td>
      <td class="small">${esc(a.admin_email)}</td><td>${esc(ACTION_LABEL[a.action] || a.action)}</td>
      <td class="num">${a.target_user_id ?? "—"}</td>
      <td class="small muted">${esc(Object.entries(a.detail || {}).map(([k, v]) => `${k}: ${v && typeof v === "object" && "to" in v ? `${v.from ?? "—"} → ${v.to ?? "—"}` : v}`).join("; "))}</td></tr>`).join("")
      : `<tr><td colspan="5" class="empty">No admin activity yet.</td></tr>`);
}
$("audit-refresh").onclick = () => loadAudit().catch(showError);

// ---- strategy selector (shared pick) ----------------------------------------------------
let todayLoaded = false;
async function loadToday(force = false) {
  if (todayLoaded && !force) return;
  $("admin-today").innerHTML = `<div class="card loading-card"><div class="skeleton" style="width:30%"></div><div class="skeleton big"></div><div class="skeleton"></div></div>`;
  try { $("admin-today").innerHTML = recHTML(await api("/api/admin/today"), { daily: true }); todayLoaded = true; }
  catch (err) { $("admin-today").innerHTML = `<div class="error">${esc(err.message)}</div>`; }
}
$("today-refresh").onclick = () => loadToday(true);

// ---- settings ---------------------------------------------------------------------
async function loadVisibility() {
  const { settings } = await api("/api/admin/settings");
  $("vis-regime").checked = !!settings.regime_panel_for_participants;
  $("vis-perf").checked = !!settings.performance_for_participants;
}
$("vis-save").onclick = async (e) => {
  e.target.disabled = true;
  try {
    await api("/api/admin/settings", { method: "PUT", body: JSON.stringify({ regime_panel_for_participants: $("vis-regime").checked,
                                                                         performance_for_participants: $("vis-perf").checked }) });
    toast("Member visibility saved.");
  } catch (err) { toast(err.message, "err"); }
  finally { e.target.disabled = false; }
};
$("reg-save").onclick = async (e) => {
  e.target.disabled = true;
  try {
    await api("/api/admin/settings", { method: "PUT", body: JSON.stringify({ registration_open: $("reg-open").checked,
                                                                         registration_requires_approval: $("reg-approval").checked }) });
    toast("Sign-up settings saved."); loadStats().catch(() => {});
  } catch (err) { toast(err.message, "err"); }
  finally { e.target.disabled = false; }
};
function markTheme() { document.querySelectorAll(".theme-choice").forEach((b) => b.classList.toggle("on", b.dataset.pref === srTheme.get())); }
$("theme-choices").addEventListener("click", (e) => { const b = e.target.closest(".theme-choice"); if (b) srTheme.set(b.dataset.pref); });
document.addEventListener("themechange", markTheme);
document.addEventListener("themesave", (e) => {
  if (!$("panel").classList.contains("hidden")) api("/api/admin/me/theme", { method: "PUT", body: JSON.stringify({ theme: e.detail }) }).catch(() => {});
});

Object.assign(loaders, { overview: () => loadStats().catch(showError), users: () => fetchUsers().catch(showError),
  audit: () => loadAudit().catch(showError), selector: () => loadToday(), settings: () => { loadStats().catch(() => {}); loadVisibility().catch(() => {}); } });

// Called by admin.js after every successful refresh (sign-in, settings save).
let started = false;
window.onAdminRefresh = (principal) => {
  if (principal.via === "session") srTheme.adopt(principal.theme);
  markTheme();
  if (started) { loadStats().catch(() => {}); return; }
  started = true;
  let view = location.hash.slice(1);
  if (!VIEW_TITLES[view]) { try { view = sessionStorage.getItem("sr_admin_view") || "overview"; } catch { view = "overview"; } }
  go(view);
};
