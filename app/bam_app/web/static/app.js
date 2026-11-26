// The pulse: while a page of the app is open, the server hears about it every 20 seconds.
// Without a pulse for a longer time (and without a running job) the server ends itself.
(function () {
  "use strict";
  var meta = document.querySelector('meta[name="csrf"]');
  var token = meta ? meta.getAttribute("content") : "";
  if (!token) { return; }
  function pulse() {
    fetch("/puls", { method: "POST", headers: { "X-CSRF": token }, credentials: "same-origin", keepalive: true })
      .catch(function () { /* the server may be gone: nothing to do */ });
  }
  pulse();
  window.setInterval(pulse, 20000);
})();
