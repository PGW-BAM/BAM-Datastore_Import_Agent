// The project page. Every part works without this script; it only makes things quicker:
// - live updates: the page listens to the events of its run (address in data-ereignisse, rendered with the server's
//   prefix). An event carries the state of the run; when it differs from the state the page was built for, the page
//   reloads, unless the person has typed into an answer form: then a quiet bar "Es gibt Neues" offers to reload.
// - every button that sends a form is disabled after the first click (the server is safe without it: each answer
//   carries the seq of the question it belongs to);
// - "Übernehmen", or Tab in an empty answer field, puts the suggestion into its field; "Kopieren" copies a block;
// - the elapsed time of running work counts on.
(function () {
  "use strict";

  // one submit per form; disabled a moment later, so that the clicked button's name and value are still sent
  Array.prototype.forEach.call(document.querySelectorAll("form[method='post']"), function (form) {
    form.addEventListener("submit", function () {
      if (form.dataset.gesendet) { return; }
      form.dataset.gesendet = "1";
      window.setTimeout(function () {
        Array.prototype.forEach.call(form.querySelectorAll("button[type='submit'], button:not([type])"), function (b) {
          b.disabled = true;
        });
      }, 0);
    });
  });

  var typed = false;
  Array.prototype.forEach.call(document.querySelectorAll("form.antwort-formular"), function (form) {
    form.addEventListener("input", function () { typed = true; });
    form.addEventListener("change", function () { typed = true; });
  });

  Array.prototype.forEach.call(document.querySelectorAll("button[data-vorschlag]"), function (button) {
    var source = document.getElementById(button.getAttribute("data-vorschlag"));
    var field = document.getElementById(button.getAttribute("data-ziel"));
    if (!source || !field) { return; }
    button.hidden = false;
    button.addEventListener("click", function () {
      field.value = source.textContent;
      typed = true;
      field.focus();
    });
    // Tab in an empty field takes the suggestion over and goes on to the next question; the button is out of the
    // tab order, so that Tab, Tab, Tab answers question after question. Shift+Tab only goes back.
    field.addEventListener("keydown", function (event) {
      if (event.key !== "Tab" || event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) { return; }
      if (field.value.trim() !== "") { return; }
      field.value = source.textContent;
      typed = true;
    });
  });

  Array.prototype.forEach.call(document.querySelectorAll("button[data-kopieren]"), function (button) {
    var block = document.getElementById(button.getAttribute("data-kopieren"));
    if (!block || !navigator.clipboard) { return; }
    var label = button.textContent;
    button.hidden = false;
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(block.textContent).then(function () {
        button.textContent = button.getAttribute("data-kopiert") || label;
        window.setTimeout(function () { button.textContent = label; }, 2000);
      }).catch(function () { /* the text stays selectable */ });
    });
  });

  Array.prototype.forEach.call(document.querySelectorAll(".verlauf:not([data-auftrag]) [data-seit]"), function (clock) {
    var seconds = parseInt(clock.getAttribute("data-seit"), 10) || 0;
    window.setInterval(function () {
      seconds += 1;
      clock.textContent = seconds < 60 ? "läuft seit " + seconds + " s"
        : "läuft seit " + Math.floor(seconds / 60) + " min " + (seconds % 60) + " s";
    }, 1000);
  });

  var bar = document.getElementById("neues");
  var reload = bar ? bar.querySelector("[data-neu-laden]") : null;
  if (reload) { reload.addEventListener("click", function () { window.location.reload(); }); }

  var live = document.getElementById("live");
  if (!live || !window.EventSource) { return; }
  var address = live.getAttribute("data-ereignisse");
  var mine = live.getAttribute("data-stand");
  if (!address) { return; }
  var source = new EventSource(address);
  source.onmessage = function (event) {
    if (event.data === mine) { return; }
    if (typed) {
      if (bar) { bar.hidden = false; }
      return;
    }
    source.close();
    window.location.reload();
  };
  window.addEventListener("pagehide", function () { source.close(); });
})();
