# Routen und Seiten des lokalen Servers: was automatisch gilt, was Sie nicht tun dürfen

Für alle, die in `app/bam_app/web/` eine Seite oder Route ergänzen. Der Schutz steckt in `security.py` (eine
Middleware mit ausdrücklicher Liste offener Pfade) und in `server.py` (Aufbau der App). Die Tests dazu stehen in
`test_web_security.py` und `test_web_server.py`.

## Was automatisch gilt

- **Alle Sitzungsseiten liegen unter einem zufälligen Pfad** `/s/<Zeichenfolge>` (`app.state.prefix`, neu bei jedem
  Start). Das Sitzungs-Cookie `bam_session` gilt nur für diesen Pfad. Grund: Cookies von `127.0.0.1` gehen an jeden
  lokalen Port; ein anderes Programm auf einem anderen Port bekäme sonst das Cookie und könnte damit Seiten lesen.
  Anfragen an Sitzungspfade außerhalb des Pfades bekommen dieselbe 401-Seite wie jeder unbekannte Pfad, auch mit Cookie.
- **Offen** (ohne Sitzung, am Wurzelpfad) sind nur `/enter`, `/launch` und `/static/…`. `/ping` gibt es nicht mehr.
  Eine neue Route ist ohne weiteres Zutun geschützt, wenn sie über `server.ROUTERS` eingebunden wird (der Router
  bekommt den Pfad vorangestellt). Die Liste der offenen Pfade steht in `security.OPEN_PATHS` und nirgends sonst.
- **Jede Anfrage:** `Host` muss genau `127.0.0.1:<Port>` sein (421), sonst nichts anderes (auch nicht `localhost`).
- **Jede ändernde Anfrage** (alles außer GET, HEAD, OPTIONS): `Origin` (falls vorhanden) gleich
  `http://127.0.0.1:<Port>`, `Sec-Fetch-Site` (falls vorhanden) `same-origin` oder `none`, sonst 403; dazu das
  Formular-Token (`_csrf` oder Kopf `X-CSRF`).
- **Die Sitzung wird vor dem Körper geprüft**; der Körper ist auf 256 KiB begrenzt (413), jedes Warten auf Daten auf
  10 Sekunden (408). Es gibt keine Uploads.
- **Antwortköpfe** (Content-Security-Policy, nosniff, no-referrer, X-Frame-Options, COOP/CORP, `no-store` außer unter
  `/static/`) setzt die Middleware bei jeder Antwort selbst und überschreibt, was eine Route gesetzt hat.
- **HEAD** wird wie GET behandelt, ohne Körper.
- **Fehler:** eine unerwartete Ausnahme zeigt eine Seite mit kurzer Kennung, die Einzelheiten stehen im Protokoll
  (`~/.bam_app/server.log`). Der Protokollfilter `SecretMask` ersetzt Werte aus dem Schlüsselspeicher und Paare wie
  `key=…`, `token=…`, `password=…`. Eigene Fehlerseiten sind nur über `pages.error_response` zu erzeugen.
- **Zweiter Start:** weist sich über Nonce und HMAC aus; der Startschlüssel wird nie gesendet, und es wird kein Browser
  an eine Stelle geöffnet, die den Beweis nicht liefert.

## Was Sie nicht tun dürfen

1. **Kein Zustand ändert sich bei GET, HEAD oder OPTIONS.** Ausnahme (bewusst hingenommen): `GET /ki` stößt eine
   Prüfung der KI-Anbieter als Hintergrundauftrag an (idempotent, Ergebnisse 120 Sekunden wiederverwendet). Das ist
   harmlos, weil sich kein Zustand der Person ändert (nichts wird gespeichert oder gesendet) und die Seite eine Sitzung
   voraussetzt. Weitere Ausnahmen nur mit derselben Begründung.
2. **Nichts Geheimes oder Sitzungsbezogenes unter `/static/`** (offen, ohne Sitzung, zwischenspeicherbar).
3. **Kein `add_middleware`, kein CORS.** `SecurityMiddleware` muss die äußerste Middleware bleiben (ein Test prüft das).
4. **Den Kopf `x-bam-sandboxed` nie selbst setzen** und nie Daten aus Anfrage oder Modell in Antwortköpfe kopieren.
5. **HTML, das ein Modell beeinflusst hat, nur über `sandboxed_document`** ausliefern und nur in einem Rahmen mit
   `sandbox="allow-scripts"` (kein `allow-same-origin`) einbetten.
6. **Kein `|safe`, kein `Markup`, kein HTML aus Python-Zeichenketten.** Texte über `t("schlüssel")`, Adressen von
   Sitzungsseiten immer über `url(...)` / `pages.url` / `pages.redirect`, nie als Literal.
7. **Kein Geheimnis in Ausnahmetexten, Protokoll oder Adresse.** Der Protokollfilter ist das zweite Netz, nicht das erste.
8. **Keine Uploads, keine Körper über 256 KiB.**
9. **`postMessage` aus Prüfseiten ist nicht vertrauenswürdig:** im Empfänger `event.source === frame.contentWindow` und
   `event.origin === "null"` prüfen (der Rahmen hat einen undurchsichtigen Ursprung) und den Inhalt als Daten behandeln.
10. **Verweise mit `target=_blank` im abgeschotteten Rahmen tun nichts.** Die übergeordnete Seite öffnet erlaubte
    Verweise (Liste) auf eine `postMessage` hin.

## Bekannte Grenzen

- Die eigenen 400- und die letzte 500-Antwort von uvicorn und Starlette (kaputte Anfragen, bevor die Middleware sie
  sieht) tragen die Köpfe nicht. Sie enthalten keine Seiteninhalte.
- Zwei gleichzeitige `serve`-Aufrufe können beide einen Server starten (kein Sperrmechanismus für den Start).
- Sitzungen enden mit „Beenden“ bzw. dem Ende des Servers; es gibt keine Abmeldung einzelner Fenster.
