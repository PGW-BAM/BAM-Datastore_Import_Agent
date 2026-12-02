# Routen und Seiten des lokalen Servers: was automatisch gilt, was Sie nicht tun dürfen

Für alle, die in `app/bam_app/web/` eine Seite oder Route ergänzen. Der Schutz steckt in `security.py` (eine
Middleware mit ausdrücklicher Liste offener Pfade) und in `server.py` (Aufbau der App). Die Tests dazu stehen in
`test_web_security.py` und `test_web_server.py`.

## Was automatisch gilt

- **Alle Sitzungsseiten liegen unter einem zufälligen Pfad** `/s/<Zeichenfolge>` (`app.state.prefix`, neu bei jedem
  Start). Das Sitzungs-Cookie `bam_session` gilt nur für diesen Pfad. Grund: Cookies von `127.0.0.1` gehen an jeden
  lokalen Port; ein anderes Programm auf einem anderen Port bekäme sonst das Cookie und könnte damit Seiten lesen.
  Anfragen an Sitzungspfade außerhalb des Pfades bekommen dieselbe 401-Seite wie jeder unbekannte Pfad, auch mit Cookie.
- **Offen** (ohne Sitzung, am Wurzelpfad) sind nur `/enter`, `/launch`, `/static/…` und `/r/<token>` (Prüfseiten,
  siehe unten). `/ping` gibt es nicht mehr.
- **Dokumente, die ein Modell beeinflusst hat** (die eingebetteten Prüfseiten), liegen nie unter dem Sitzungspfad: Ein
  Dokument kann seine eigene Adresse lesen und könnte den Pfad über Kanäle verraten, die eine CSP nicht abdeckt. Die
  Projektseite legt die geprüfte Datei in einen kleinen Speicher im Arbeitsspeicher (`review_docs.py`, Zufallstoken,
  15 Minuten oder bis der Halt beantwortet bzw. der Lauf beendet ist, höchstens 20 Dokumente) und bettet sie als
  `src="/r/<token>"` ein. Unter `/r/` erzwingt die Middleware für jede Antwort die Sandbox-Richtlinie (auch für 404),
  lässt nur GET und HEAD zu und zeigt nie den Seitenrahmen der App. Das Cookie wird dorthin nie gesendet.
  Eine neue Route ist ohne weiteres Zutun geschützt, wenn sie über `server.ROUTERS` eingebunden wird (der Router
  bekommt den Pfad vorangestellt). Die Liste der offenen Pfade steht in `security.OPEN_PATHS` und nirgends sonst.
- **Jede Anfrage:** `Host` muss genau `127.0.0.1:<Port>` sein (421), sonst nichts anderes (auch nicht `localhost`).
- **Jede ändernde Anfrage** (alles außer GET, HEAD, OPTIONS), sonst 403 (`security.origin_allowed`): entweder `Origin`
  gleich `http://127.0.0.1:<Port>` (und `Sec-Fetch-Site`, falls vorhanden, `same-origin` oder `none`), oder `Origin`
  genau `null` **und** `Sec-Fetch-Site` genau `same-origin`; ganz ohne `Origin` nur, wenn `Sec-Fetch-Site` fehlt oder
  `same-origin`/`none` ist. Dazu das Formular-Token (`_csrf` oder Kopf `X-CSRF`).
  Gemessen mit Chromium (die Antworten tragen `Referrer-Policy: no-referrer`, dann ist der Origin einer Formular-
  Navigation der Text `null`; der Testclient schickt nichts davon, `web_kit.browser_form_headers` und
  `browser_script_headers` tun es):
  Formular-POST: `Origin: null`, `Sec-Fetch-Site: same-origin`, `Sec-Fetch-Mode: navigate`, `Sec-Fetch-Dest: document`,
  `Sec-Fetch-User: ?1`. `fetch()` eines Skripts der App: `Origin: http://127.0.0.1:<Port>`, `Sec-Fetch-Site:
  same-origin`, `Sec-Fetch-Mode: cors`, `Sec-Fetch-Dest: empty`. `null` mit `cross-site` (abgeschotteter Rahmen,
  `file:`-Seite), `same-site` (anderer lokaler Port) oder ohne `Sec-Fetch-Site` wird abgelehnt.
- **Die Sitzung wird vor dem Körper geprüft**; der Körper ist auf 256 KiB begrenzt (413), jedes Warten auf Daten auf
  10 Sekunden (408). Es gibt keine Uploads.
- **Antwortköpfe** (Content-Security-Policy, nosniff, no-referrer, X-Frame-Options, COOP/CORP, `no-store` außer unter
  `/static/`) setzt die Middleware bei jeder Antwort selbst und überschreibt, was eine Route gesetzt hat.
- **HEAD** wird wie GET behandelt, ohne Körper.
- **Fehler:** eine unerwartete Ausnahme zeigt eine Seite mit kurzer Kennung, die Einzelheiten stehen im Protokoll
  (`~/.bam_app/server.log`). Der Protokollfilter `SecretMask` kürzt jeden Text auf 16 KiB (bevor ein Muster läuft; der
  Filter läuft auf der Ereignisschleife und darf nie lange rechnen), ersetzt Werte aus dem Schlüsselspeicher und Paare
  `Name=Wert`, `Name: Wert`, `'name': 'Wert'`, `"name": "Wert"` und `Authorization: Bearer …`, wenn das LETZTE Wort des
  Namens ein Geheimniswort ist (key, token, password, secret, authorization …; `apiKey` und `OPENAI_API_KEY` ja,
  `KeyError`, `monkey`, `token_count` nein). Eigene Fehlerseiten sind nur über `pages.error_response` zu erzeugen.
- **Lebenszeit:** der Server endet nach 12 Stunden ohne Lebenszeichen einer Seite (Edges schlafende Tabs und Chromes
  Speicherspar-Modus halten die Seite stundenlang an), nie während ein Lauf oder Auftrag arbeitet. Springt die
  Uhr zwischen zwei Prüfungen des Wächters um mehr als 60 s (Rechner im Ruhezustand, Uhr umgestellt), beginnt die Frist
  neu. Fällt der Puls einer Seite zweimal hintereinander aus, zeigt `#app-beendet` (in `base.html`, versteckt) den Satz
  „Die App wurde beendet …“ und `app.js` hört auf zu pulsen; ein erneut sichtbar werdender Tab versucht es noch einmal,
  und ein gelungener Puls blendet den Hinweis wieder aus.
- **`serve` und der Rückgabewert:** Statusdatei und Browser erst, wenn uvicorn wirklich dient (`server.started`); ein
  gescheiterter Start entfernt die Datei, meldet sich im Protokoll und gibt 1 zurück (0 heißt für den Starter „läuft
  schon“). Das Dateiprotokoll wird als Erstes in `serve` eingerichtet.
- **Zweiter Start:** weist sich über Nonce, Zeit und HMAC aus (`HMAC(Schlüssel, "c"+Nonce+"|"+Zeit)`); die Zeit darf
  höchstens 60 s von der des Servers abweichen, eine Nonce gilt einmal und wird 120 s gemerkt (nach Zeit, höchstens 1000;
  ist der Speicher voll, werden Starts abgelehnt statt alte Einträge zu verdrängen). Der Startschlüssel wird nie
  gesendet, und es wird kein Browser an eine Stelle geöffnet, die den Beweis nicht liefert.

## Was Sie nicht tun dürfen

1. **Keine GET-Route hat eine Wirkung, ohne Ausnahme:** Sie speichert nichts, startet keinen Auftrag und keinen
   Lauf und sendet nichts. `GET /ki` zeigt nur den letzten bekannten Stand der Anbieter; die Prüfung startet über
   `POST /ki/pruefen` (das Skript der Seite schickt das Formular einmal ab, wenn kein Ergebnis jünger als 120 Sekunden
   da ist; ohne Skript der Knopf „Erneut prüfen“). Was eine GET-Seite im Arbeitsspeicher des Servers vorhält, ohne dass
   sich ein Zustand der Person ändert, zählt nicht als Wirkung: die Prüfseite der Projektseite unter `/r/<token>`.
   **Meldungen nach einem Formular** (`flash.take`) nimmt die nächste GET-Seite derselben Sitzung und zeigt sie. Das
   bleibt so, weil es sicher ist: Das Cookie ist `SameSite=Strict` und auf den Sitzungspfad beschränkt, eine fremde
   Seite kann also keine GET-Anfrage mit Sitzung auslösen; und selbst wenn, könnte sie eine Meldung höchstens
   verschwinden lassen, nie eine setzen oder lesen.
2. **Nichts Geheimes oder Sitzungsbezogenes unter `/static/`** (offen, ohne Sitzung, zwischenspeicherbar).
3. **Kein `add_middleware`, kein CORS.** `SecurityMiddleware` muss die äußerste Middleware bleiben (ein Test prüft das).
4. **Den Kopf `x-bam-sandboxed` nie selbst setzen** und nie Daten aus Anfrage oder Modell in Antwortköpfe kopieren.
5. **HTML, das ein Modell beeinflusst hat, nur über `sandboxed_document` und nur unter `/r/<token>`** ausliefern (nie
   unter dem Sitzungspfad) und nur in einem Rahmen mit `sandbox="allow-scripts"` (kein `allow-same-origin`) einbetten.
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
- Antwortet ein laufender Server auf `/launch` langsamer als 5 Sekunden, hält ein zweiter `serve` ihn für tot, startet
  einen weiteren Server und überschreibt die Statusdatei. Bewusst so gelassen (Verfügbarkeit, keine Sicherheitslücke).
- Der Startordner des Ordnerdialogs kommt aus einem Formular: `pick_folder.start_folder` nimmt ihn nur, wenn er ein
  vorhandener lokaler Ordner ist (kein UNC-Pfad, kein Netzlaufwerk), sonst den Benutzerordner.
- Zwei gleichzeitige `serve`-Aufrufe können beide einen Server starten (kein Sperrmechanismus für den Start).
- Sitzungen enden mit „Beenden“ bzw. dem Ende des Servers; es gibt keine Abmeldung einzelner Fenster.
