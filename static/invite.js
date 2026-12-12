// Invite and password-reset links: the token lives in the URL fragment, which browsers never send to servers.
const token = location.hash.slice(1);
const forAdmin = location.pathname.startsWith("/admin");
history.replaceState(null, "", location.pathname);   // keep the token out of history and screenshots
if (forAdmin) {
  $("pw-rule").textContent = "(min 12 characters)";
  $("after").textContent = "Afterwards, sign in to the admin console with your email and this password.";
}
if (!token) showError($("error"), "This link is incomplete. Ask the admin to send it again.");
bindMeter($("pw1"), $("meter"));

$("invite-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  hide($("error"));
  const pw = $("pw1").value;
  const rule = forAdmin ? (pw.length < 12 ? "Admin passwords need at least 12 characters" : "") : validators.password(pw);
  if (!(fieldError($("pw1"), rule) & fieldError($("pw2"), pw === $("pw2").value ? "" : "Passwords do not match"))) return;
  try {
    await api(forAdmin ? "/api/admin/auth/accept-invite" : "/api/auth/accept-invite",
              { method: "POST", json: { token, password: pw } });
    location.href = forAdmin ? "/admin" : "/";
  } catch (err) { showError($("error"), err); }
});
