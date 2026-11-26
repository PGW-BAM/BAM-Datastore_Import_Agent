// A card whose id the address names (#karte-…, also after the redirect of a form) opens its form block.
// Without this script the server opens the block for the chosen provider and for a card with a message.
(function () {
  "use strict";
  function open() {
    var id = decodeURIComponent((window.location.hash || "").slice(1));
    if (!id) { return; }
    var card = document.getElementById(id);
    if (!card || !card.classList.contains("karte")) { return; }
    var block = card.querySelector("details.karte-mehr");
    if (block) { block.open = true; }
  }
  open();
  window.addEventListener("hashchange", open);
})();
