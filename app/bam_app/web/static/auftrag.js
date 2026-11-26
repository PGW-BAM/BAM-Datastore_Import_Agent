// Running work (ui.verlauf): the elapsed time counts on, and the job is asked for its state every 1.5 seconds at the
// address in data-auftrag (rendered by the template, with the server's prefix). When it is done the page reloads and
// shows the result; with data-ziel the result's path fills that field instead (the folder dialog).
// Every page works without this script: it has a link or button that reloads.
(function () {
  "use strict";
  var boxes = document.querySelectorAll("[data-auftrag]");
  if (!boxes.length) { return; }

  function label(seconds) {
    if (seconds < 60) { return "läuft seit " + seconds + " s"; }
    return "läuft seit " + Math.floor(seconds / 60) + " min " + (seconds % 60) + " s";
  }

  Array.prototype.forEach.call(boxes, function (box) {
    var address = box.getAttribute("data-auftrag");
    var target = box.getAttribute("data-ziel");
    var clock = box.querySelector("[data-seit]");
    var seconds = clock ? parseInt(clock.getAttribute("data-seit"), 10) || 0 : 0;
    var ticker = window.setInterval(function () {
      seconds += 1;
      if (clock) { clock.textContent = label(seconds); }
    }, 1000);

    function finish(result) {
      window.clearInterval(ticker);
      if (target) {
        var field = document.getElementById(target);
        if (field && result && result.path) {
          field.value = result.path;
          field.focus();
        }
        box.hidden = true;
        return;
      }
      window.location.reload();
    }

    function ask() {
      fetch(address, { credentials: "same-origin", headers: { "Accept": "application/json" } })
        .then(function (answer) {
          if (answer.status === 404) { finish(null); return null; }
          return answer.ok ? answer.json() : null;
        })
        .then(function (state) {
          if (!state) { return; }
          if (state.status === "done") { finish(state.result); } else { window.setTimeout(ask, 1500); }
        })
        .catch(function () { window.setTimeout(ask, 3000); });
    }
    window.setTimeout(ask, 800);
  });
})();
