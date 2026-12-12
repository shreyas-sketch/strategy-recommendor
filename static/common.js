// Shared helpers for participant pages.
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const headers = { "X-Requested-With": "fetch", ...(opts.headers || {}) };
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const res = await fetch(path, { ...opts, headers, credentials: "same-origin" });
  const body = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith("/api/auth/") && !opts.noRedirect) { location.href = "/login"; throw new Error("Please sign in"); }
  if (!res.ok) {
    const d = body.detail;
    const err = new Error(Array.isArray(d) ? d.map((x) => x.msg.replace(/^Value error, /, "")).join("; ") : d || res.statusText);
    err.status = res.status;
    throw err;
  }
  return body;
}

function showError(el, err) { el.textContent = err.message || String(err); el.classList.remove("hidden"); }
function hide(el) { el.classList.add("hidden"); }

function toast(msg, kind = "ok") {
  let box = document.querySelector(".toasts");
  if (!box) { box = document.createElement("div"); box.className = "toasts"; box.setAttribute("role", "status"); document.body.appendChild(box); }
  const t = document.createElement("div");
  t.className = `toast ${kind === "err" ? "err" : ""}`;
  t.textContent = msg;
  box.appendChild(t);
  setTimeout(() => { t.style.opacity = "0"; t.style.transition = "opacity .3s"; setTimeout(() => t.remove(), 300); }, 3800);
}

// Runs an async action while a button shows it is busy.
async function busy(btn, fn, label) {
  const old = btn.innerHTML;
  btn.disabled = true; btn.setAttribute("aria-busy", "true");
  if (label) btn.textContent = label;
  try { return await fn(); } finally { btn.disabled = false; btn.removeAttribute("aria-busy"); btn.innerHTML = old; }
}

function initials(name) {
  return String(name || "?").trim().split(/\s+/).slice(0, 2).map((p) => p[0] || "").join("").toUpperCase() || "?";
}

// Client-side checks mirror the server's; the server is still the authority.
const validators = {
  name: (v, label) => !v.trim() ? `${label} is required` : v.trim().length > 50 ? `${label} must be 50 characters or fewer`
    : !/^[\p{L}](?:[\p{L}\p{M} .'\-])*$/u.test(v.trim()) ? `${label} can only contain letters, spaces, apostrophes, dots and hyphens` : "",
  email: (v) => !v.trim() ? "Email is required" : !/^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/.test(v.trim()) ? "Enter a valid email address" : "",
  phone: (v) => { const d = v.replace(/\D/g, "").replace(/^0(?=\d{10}$)/, ""); return !d ? "Mobile number is required"
    : (d.length === 10 || (d.length >= 11 && d.length <= 15)) ? "" : "Enter a valid mobile number, e.g. 98XXXXXXXX"; },
  password: (v) => v.length < 8 ? "Use at least 8 characters" : v.length > 128 ? "Password is too long"
    : !(/\p{L}/u.test(v) && /\d/.test(v)) ? "Use at least one letter and one number" : "",
};

function passwordScore(v) {
  let s = 0;
  if (v.length >= 8) s++;
  if (v.length >= 12) s++;
  if (/[a-z]/.test(v) && /[A-Z]/.test(v)) s++;
  if (/\d/.test(v) && /[^\w\s]/.test(v)) s++;
  return Math.min(4, s);
}
function bindMeter(input, meter) {
  const upd = () => { const s = passwordScore(input.value); meter.dataset.score = s; meter.querySelector("i").style.width = `${s * 25}%`; };
  input.addEventListener("input", upd); upd();
}

// Marks a field invalid with a message under it (or clears it).
function fieldError(input, msg) {
  input.setAttribute("aria-invalid", msg ? "true" : "false");
  let el = input.closest(".field")?.querySelector(".err");
  if (!el && msg) { el = document.createElement("div"); el.className = "err"; input.closest(".field")?.appendChild(el); }
  if (el) { el.textContent = msg || ""; el.classList.toggle("hidden", !msg); }
  return !msg;
}

// 30-second resend countdown on a button.
function cooldown(btn, seconds = 30) {
  const label = btn.dataset.label || btn.textContent;
  btn.dataset.label = label;
  let left = seconds;
  btn.disabled = true;
  btn.textContent = `${label} in ${left}s`;
  const t = setInterval(() => {
    left -= 1;
    if (left <= 0) { clearInterval(t); btn.disabled = false; btn.textContent = label; }
    else btn.textContent = `${label} in ${left}s`;
  }, 1000);
}
