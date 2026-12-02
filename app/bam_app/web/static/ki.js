// "KI verbinden": opening the page shows the last known states and never starts a check itself (a GET has no
// effect). When the page says a check is due (form[data-pruefen-auto]: no result, or one older than 2 minutes), this
// script sends that form once, which is the same as a click on "Erneut prüfen". Without script the button does it.
(function () {
  "use strict";
  var form = document.querySelector("form[data-pruefen-auto]");
  if (!form) { return; }
  var KEY = "bam-pruefen-auto", now = Date.now(), last = 0;
  try { last = parseInt(window.sessionStorage.getItem(KEY), 10) || 0; } catch (e) { last = 0; }
  if (now - last < 10000) { return; }            // never in a loop: at most once in 10 seconds per window
  try { window.sessionStorage.setItem(KEY, String(now)); } catch (e) { /* without storage: once per page load */ }
  form.submit();
})();
