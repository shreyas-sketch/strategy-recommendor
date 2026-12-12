// Loaded in <head> on every page so the right theme is applied before the first paint (no flash).
// Preference: "light" | "dark" | "system". Stored per browser; signed-in pages also save it to the
// account (see the "themesave" event) and adopt the account's value after sign-in.
(function () {
  var KEY = "sr_theme", root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : { matches: false };
  function read() { try { return localStorage.getItem(KEY) || "dark"; } catch (e) { return "dark"; } }   // dark by default
  function write(p) { try { localStorage.setItem(KEY, p); } catch (e) {} }
  function apply(pref) {
    if (["light", "dark", "system"].indexOf(pref) < 0) pref = "system";
    var resolved = pref === "system" ? (mq.matches ? "dark" : "light") : pref;
    root.setAttribute("data-theme", resolved);
    root.setAttribute("data-theme-pref", pref);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", resolved === "dark" ? "#060b1a" : "#f5f7fb");
    document.dispatchEvent(new CustomEvent("themechange", { detail: { pref: pref, resolved: resolved } }));
  }
  apply(read());
  if (mq.addEventListener) mq.addEventListener("change", function () { if (read() === "system") apply("system"); });
  window.srTheme = {
    get: read,
    resolved: function () { return root.getAttribute("data-theme"); },
    // set(): user choice — saved locally and announced so the page can store it on the account.
    set: function (pref) { write(pref); apply(pref); document.dispatchEvent(new CustomEvent("themesave", { detail: pref })); },
    // adopt(): the account's saved preference after sign-in — applied without re-saving.
    adopt: function (pref) { if (pref && pref !== read()) { write(pref); apply(pref); } },
  };
  document.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-theme-toggle]");
    if (b) window.srTheme.set(window.srTheme.resolved() === "dark" ? "light" : "dark");
  });
  // Animate colour changes only after the first paint.
  window.addEventListener("load", function () { setTimeout(function () { root.classList.add("theme-ready"); }, 50); });
})();
