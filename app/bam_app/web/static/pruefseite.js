// The review page in its frame (sandbox="allow-scripts", an opaque origin, served at /r/<token>).
// It reports its height and, when the person uses its own button, the answer text, by postMessage. A message counts
// only when it comes from that frame's window, with the origin "null" and data.source "bam-review"; its content is
// data: the height is clamped, the answer is put into the field as plain text. This script never sends anything to the
// frame and never submits the form: the person reads the answer and sends it with the button of this page.
(function () {
  "use strict";
  var frame = document.getElementById("pruefseite");
  var field = document.getElementById("feld-antwort-text");
  var shown = document.getElementById("antwort-anzeige");
  var shownText = document.getElementById("antwort-anzeige-text");
  if (!frame) { return; }
  var PLACEHOLDER = "(erscheint, sobald alle Teile beantwortet sind)";
  var MAX = 50000;
  // "Ihre Antwort" is shown from the start (with the sentence that it is still to come), so that its arrival changes a
  // text in place and announces it (aria-live) instead of opening a block: neither the focus nor the view move.
  if (shown) { shown.hidden = false; }

  window.addEventListener("message", function (event) {
    if (event.source !== frame.contentWindow || event.origin !== "null") { return; }
    var data = event.data;
    if (!data || typeof data !== "object" || data.source !== "bam-review") { return; }
    if (data.type === "height") {
      var h = Number(data.height);
      if (!isFinite(h)) { return; }
      frame.style.height = Math.min(20000, Math.max(200, Math.round(h))) + "px";
    } else if (data.type === "answer") {
      if (typeof data.text !== "string" || data.text.length > MAX) { return; }
      var text = data.text.trim();
      if (!text || text === PLACEHOLDER) { return; }
      if (field) { field.value = text; }
      if (shownText) {
        shownText.textContent = text;
        shownText.classList.add("ist-angekommen");
      }
      // counts as typed (projekt.js then does not reload the page under the person's answer); the focus stays put
      if (field) { field.dispatchEvent(new Event("input", { bubbles: true })); }
    }
  });
})();
