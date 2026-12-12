// Registration: 1) details  2) WhatsApp code -> one-time verification ticket  3) password -> account.
let ticket = null;

function step(n) {
  ["step1", "step2", "step3"].forEach((id, i) => $(id).classList.toggle("hidden", i + 1 !== n));
  document.querySelectorAll(".steps .st").forEach((s) => {
    const k = Number(s.dataset.step);
    s.classList.toggle("on", k === n); s.classList.toggle("done", k < n);
  });
  hide($("error"));
  const focus = { 1: "first", 2: "otp", 3: "pw1" }[n];
  setTimeout(() => $(focus)?.focus(), 0);
}

fetch("/api/auth/config").then((r) => r.json()).then((c) => {
  if (!c.registration) {
    $("closed").textContent = "New sign-ups are closed right now. Ask the admin for an invite."; $("closed").classList.remove("hidden");
    $("send-btn").disabled = true;
  } else if (!c.whatsapp_verification) {
    $("closed").textContent = "WhatsApp verification isn't set up on this server yet, so new accounts can't be created. Please try again later.";
    $("closed").classList.remove("hidden"); $("send-btn").disabled = true;
  }
}).catch(() => {});

function checkDetails() {
  return [fieldError($("first"), validators.name($("first").value, "First name")),
          fieldError($("last"), validators.name($("last").value, "Last name")),
          fieldError($("email"), validators.email($("email").value)),
          fieldError($("phone"), validators.phone($("phone").value))].every(Boolean);
}
["first", "last", "email", "phone"].forEach((id) => $(id).addEventListener("blur", () => {
  if (!$(id).value) return;
  const v = { first: () => validators.name($("first").value, "First name"), last: () => validators.name($("last").value, "Last name"),
              email: () => validators.email($("email").value), phone: () => validators.phone($("phone").value) }[id]();
  fieldError($(id), v);
}));

async function sendCode(btn) {
  const r = await api("/api/auth/register/start", { method: "POST", json: { phone: $("phone").value } });
  $("sent-msg").textContent = r.message.replace("We've sent", `We've sent ${$("phone").value.trim()}`);
  cooldown($("resend"), 30);
  return r;
}

$("step1").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!checkDetails()) return;
  await busy($("send-btn"), async () => {
    try { await sendCode(); step(2); } catch (err) { showError($("error"), err); }
  }, "Sending…");
});

$("resend").onclick = async () => {
  try { await sendCode(); toast("A new code is on its way."); } catch (err) { showError($("error"), err); }
};
$("change-number").onclick = (e) => { e.preventDefault(); ticket = null; step(1); $("phone").select(); };
$("otp").addEventListener("input", (e) => {
  e.target.value = e.target.value.replace(/\D/g, "").slice(0, 6);
  if (e.target.value.length === 6) $("step2").requestSubmit();
});

$("step2").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!fieldError($("otp"), /^\d{6}$/.test($("otp").value) ? "" : "Enter the 6-digit code")) return;
  await busy($("verify-btn"), async () => {
    try {
      const r = await api("/api/auth/register/verify", { method: "POST", json: { phone: $("phone").value, code: $("otp").value } });
      ticket = r.ticket;
      $("verified-msg").textContent = `WhatsApp number ${r.phone} verified`;
      step(3);
    } catch (err) { showError($("error"), err); $("otp").select(); }
  }, "Verifying…");
});

bindMeter($("pw1"), $("meter"));
$("step3").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw = $("pw1").value;
  const ok = fieldError($("pw1"), validators.password(pw))
    & fieldError($("pw2"), pw === $("pw2").value ? "" : "Passwords do not match");
  if (!ok) return;
  if (!$("agree").checked) return showError($("error"), new Error("Please confirm you understand this is decision support."));
  await busy($("create-btn"), async () => {
    try {
      const r = await api("/api/auth/register", { method: "POST", json: {
        first_name: $("first").value.trim(), last_name: $("last").value.trim(), email: $("email").value.trim(),
        phone: $("phone").value, password: pw, confirm_password: $("pw2").value, ticket } });
      if (r.status === "active") { location.href = "/?welcome=1"; return; }
      ["step3"].forEach((id) => hide($(id)));
      document.querySelector(".steps").classList.add("hidden");
      $("done-msg").textContent = r.message; $("done").classList.remove("hidden");
    } catch (err) {
      showError($("error"), err);
      if (err.status === 400) { ticket = null; step(2); }        // ticket expired: verify again
      if (err.status === 409 || err.status === 422) {
        if (/name|email|mobile|phone/i.test(err.message) && !/password/i.test(err.message)) step(1);
      }
    }
  }, "Creating account…");
});
