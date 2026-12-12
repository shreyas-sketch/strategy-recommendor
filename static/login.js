const msgs = {
  not_registered: "That Google account isn't registered yet. Create an account first, or ask the admin to add your Gmail address.",
  google_failed: "Google sign-in failed — please try again.",
  google_not_configured: "Google sign-in isn't available yet — use your email or mobile number.",
};
const params = new URLSearchParams(location.search);
if (params.get("error")) showError($("error"), msgs[params.get("error")] || "Sign-in failed.");
if (params.get("registered") === "pending") { $("info").textContent = "Thanks for signing up! An admin will approve your account shortly."; $("info").classList.remove("hidden"); }
if (params.get("reset") === "1") { $("info").textContent = "Your password was changed. Sign in with the new one."; $("info").classList.remove("hidden"); }
if ([...params.keys()].length) history.replaceState(null, "", "/login");

$("show-pw").onchange = (e) => { $("password").type = e.target.checked ? "text" : "password"; };

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  hide($("error"));
  const ok = fieldError($("identifier"), $("identifier").value.trim() ? "" : "Enter your email or mobile number")
           & fieldError($("password"), $("password").value ? "" : "Enter your password");
  if (!ok) return;
  await busy($("login-btn"), async () => {
    const identifier = $("identifier").value.trim(), password = $("password").value;
    try {
      await api("/api/auth/login", { method: "POST", json: { identifier, password } });
      location.href = "/";
    } catch (err) {
      // Administrators sign in on the same form (email or their registered mobile number).
      if (err.status === 401) {
        try { await api("/api/admin/auth/login", { method: "POST", json: { email: identifier, password }, noRedirect: true }); location.href = "/"; return; }
        catch (e2) { if (e2.status === 429) err = e2; }
      }
      showError($("error"), err); $("password").select();
    }
  }, "Signing in…");
});

function showCodeForm(on) {
  $("code-form").classList.toggle("hidden", !on);
  $("login-form").classList.toggle("hidden", on);
  $("use-code").classList.toggle("hidden", on || !window.__codeLogin);
  hide($("error"));
}
fetch("/api/auth/config").then((r) => r.json()).then((c) => {
  window.__codeLogin = c.whatsapp_code;
  $("google-btn").classList.toggle("hidden", !c.google);
  $("use-code").classList.toggle("hidden", !c.whatsapp_code);
  $("alt-methods").classList.toggle("hidden", !c.google && !c.whatsapp_code);
  $("register-link").classList.toggle("hidden", !c.registration);
}).catch(() => {});
$("use-password").onclick = (e) => { e.preventDefault(); showCodeForm(false); };
$("use-code").onclick = () => showCodeForm(true);

let codeSent = false;
$("code-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  hide($("error"));
  if (!fieldError($("code-phone"), validators.phone($("code-phone").value))) return;
  await busy($("code-btn"), async () => {
    try {
      if (!codeSent) {
        const r = await api("/api/auth/code/request", { method: "POST", json: { phone: $("code-phone").value } });
        codeSent = true;
        $("info").textContent = r.message; $("info").classList.remove("hidden");
        $("code-step").classList.remove("hidden"); $("code").required = true;
        setTimeout(() => $("code").focus(), 0);
      } else {
        await api("/api/auth/code/verify", { method: "POST", json: { phone: $("code-phone").value, code: $("code").value } });
        location.href = "/";
      }
    } catch (err) { showError($("error"), err); }
  });
  $("code-btn").textContent = codeSent ? "Sign in" : "Get a WhatsApp code";
});
$("code-phone").addEventListener("input", () => {   // changing the number restarts the flow
  if (!codeSent) return;
  codeSent = false; $("code-step").classList.add("hidden"); $("code").required = false;
  hide($("info")); $("code-btn").textContent = "Get a WhatsApp code";
});
