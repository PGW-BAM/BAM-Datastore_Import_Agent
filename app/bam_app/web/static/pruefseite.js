// The review page in its frame (sandbox="allow-scripts", an opaque origin, served at /r/<token>).
// It reports its height and, when the person uses its own button, its answer text, by postMessage. A message counts
// only when it comes from that frame's window, with the origin "null" and data.source "bam-review"; its content is
// data. The height is clamped. The answer text is a PROPOSAL: it is shown, as plain text, in the block "Vorschlag aus
// der Prüfseite" and never written into the answer field by itself (the frame holds content a model had a hand in, and
// any script there can post a message). Only the person's press of "Diesen Text übernehmen" on this page copies it;
// when the field already holds other text, the button first asks ("Eigenen Text ersetzen?") and a second press
// replaces it. An approval needs the tick on this page in any case (checked by the server). This script never sends
// anything to the frame and never submits the form.
(function () {
  "use strict";
  var frame = document.getElementById("pruefseite");
  var field = document.getElementById("feld-antwort-text");
  var block = document.getElementById("antwort-anzeige");
  var shown = document.getElementById("antwort-anzeige-text");
  var when = document.getElementById("vorschlag-zeit");
  var take = document.getElementById("vorschlag-uebernehmen");
  if (!frame) { return; }
  // without the proposal block (the look back at an approved checkpoint) only the height is taken, never a text
  var answers = !!(block && shown);
  var PLACEHOLDER = "(erscheint, sobald alle Teile beantwortet sind)";
  var MAX = 50000;
  var proposal = "";
  var label = take ? take.textContent : "";
  var asking = false;
  // the block is there from the start: an arrival changes a text in place (aria-live) and moves neither focus nor view
  if (answers) { block.hidden = false; }

  function reset() {
    asking = false;
    if (take) { take.textContent = label; }
  }

  if (take && field) {
    take.addEventListener("click", function () {
      if (!proposal) { return; }
      var own = field.value.trim();
      if (own && own !== proposal && !asking) {      // the person's own text: ask once, by the button itself
        asking = true;
        take.textContent = take.getAttribute("data-ersetzen") || label;
        return;
      }
      field.value = proposal;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      reset();
    });
    field.addEventListener("input", function () { if (asking) { reset(); } });
  }

  window.addEventListener("message", function (event) {
    if (event.source !== frame.contentWindow || event.origin !== "null") { return; }
    var data = event.data;
    if (!data || typeof data !== "object" || data.source !== "bam-review") { return; }
    if (data.type === "height") {
      var h = Number(data.height);
      if (!isFinite(h)) { return; }
      frame.style.height = Math.min(20000, Math.max(200, Math.round(h))) + "px";
    } else if (data.type === "answer") {
      if (!answers || typeof data.text !== "string" || data.text.length > MAX) { return; }
      var text = data.text.trim();
      if (!text || text === PLACEHOLDER) { return; }
      proposal = text;
      shown.textContent = text;
      shown.classList.add("ist-angekommen");
      if (when) {
        var now = new Date();
        var stamp = ("0" + now.getHours()).slice(-2) + ":" + ("0" + now.getMinutes()).slice(-2) + ":" +
          ("0" + now.getSeconds()).slice(-2);
        when.textContent = (when.getAttribute("data-text") || "{time}").replace("{time}", stamp);
      }
      if (take) { take.hidden = false; reset(); }
      // counts as typed for projekt.js: the page is not reloaded under a proposal the person has not taken yet
      block.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });
})();
