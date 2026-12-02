// The pulse: while a page of the app is open, the server hears about it every 20 seconds.
// Without a pulse for a long time (12 hours, and without a running job) the server ends itself.
// Addresses of session pages start with the prefix the page names in <meta name="prefix">.
// When two pulses in a row fail (the server has ended, or was restarted: the old address is then refused), a banner
// (#app-beendet, hidden by default) says so and the pulse stops; a pulse that works again (the tab becomes visible
// once more) hides the banner.
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="csrf"]');
  var token = meta ? meta.getAttribute("content") : "";
  var prefixMeta = document.querySelector('meta[name="prefix"]');
  var prefix = prefixMeta ? prefixMeta.getAttribute("content") || "" : "";
  var banner = document.getElementById("app-beendet");
  var failures = 0;
  var timer = null;
  if (!token) { return; }

  function failed() {
    failures += 1;
    if (failures >= 2) {
      if (banner) { banner.hidden = false; }
      if (timer !== null) { window.clearInterval(timer); timer = null; }
    }
  }

  function worked() {
    failures = 0;
    if (banner) { banner.hidden = true; }
    if (timer === null) { timer = window.setInterval(pulse, 20000); }
  }

  function pulse() {
    fetch(prefix + "/puls", { method: "POST", headers: { "X-CSRF": token }, credentials: "same-origin", keepalive: true })
      .then(function (r) { if (r.ok) { worked(); } else { failed(); } })
      .catch(failed);
  }

  pulse();
  timer = window.setInterval(pulse, 20000);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") { pulse(); }     // a tab that slept: say hello at once
  });
})();
