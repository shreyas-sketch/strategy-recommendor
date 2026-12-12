function show(id) { ["f1", "f2", "done"].forEach((x) => $(x).classList.toggle("hidden", x !== id)); hide($("error")); }

async function send() {
  const r = await api("/api/auth/password/forgot", { method: "POST", json: { identifier: $("ident").value.trim() } });
  $("sent-msg").textContent = r.message;
  cooldown($("resend"), 30);
}

$("f1").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!fieldError($("ident"), $("ident").value.trim() ? "" : "Enter your email or mobile number")) return;
  await busy($("send-btn"), async () => {
    try { await send(); show("f2"); setTimeout(() => $("otp").focus(), 0); } catch (err) { showError($("error"), err); }
  }, "Sending…");
});
$("resend").onclick = async () => { try { await send(); toast("Sent again."); } catch (err) { showError($("error"), err); } };
$("restart").onclick = (e) => { e.preventDefault(); show("f1"); $("ident").select(); };
$("otp").addEventListener("input", (e) => { e.target.value = e.target.value.replace(/\D/g, "").slice(0, 6); });
bindMeter($("pw1"), $("meter"));

$("f2").addEventListener("submit", async (e) => {
  e.preventDefault();
  const pw = $("pw1").value;
  const ok = fieldError($("otp"), /^\d{6}$/.test($("otp").value) ? "" : "Enter the 6-digit code")
    & fieldError($("pw1"), validators.password(pw))
    & fieldError($("pw2"), pw === $("pw2").value ? "" : "Passwords do not match");
  if (!ok) return;
  await busy($("reset-btn"), async () => {
    try {
      const r = await api("/api/auth/password/reset", { method: "POST", json: {
        identifier: $("ident").value.trim(), code: $("otp").value, new_password: pw, confirm_password: $("pw2").value } });
      if (r.signed_in) { location.href = "/"; return; }
      $("done-msg").textContent = r.message || "Password changed."; show("done");
    } catch (err) { showError($("error"), err); }
  }, "Saving…");
});
