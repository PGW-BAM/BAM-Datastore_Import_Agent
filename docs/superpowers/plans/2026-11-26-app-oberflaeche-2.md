# App Variante 3, Baustufe 2: Oberfläche und Einrichtung ohne Konsole

> **Für die Umsetzung:** superpowers:subagent-driven-development. Je Aufgabe ein Implementierer (Tests zuerst), danach
> eine Gegenprüfung, die Fehler sucht und nicht bestätigt; Befunde behebt derselbe Implementierer.
>
> **Abweichung von den Plänen 1a bis 1c:** Dieser Plan enthält keine vollständigen Codeblöcke. Dort galt am Ende
> ohnehin das Repository und nicht der Plan. Hier steht je Aufgabe, was gebaut wird, mit welchen Schnittstellen, nach
> welchen Regeln und mit welchen Tests.

**Ziel:** Alles, was heute `python -m bam_app new|run|doctor` kann, geht über Seiten im Browser, gestartet per
Doppelklick ohne Konsolenfenster. Schlüssel für KI-Anbieter (Requesty, Mistral, Anthropic, Vibe) gibt die Person in der
Oberfläche ein.

**Grundlage:** Spezifikation `docs/superpowers/specs/2026-11-24-openbis-app-design.md`, Abschnitte 6.3, 9 und 15.

**Technik:** FastAPI, uvicorn, Jinja2, wenig JavaScript ohne Bibliotheken, Server-Sent Events; `keyring`; `tomli-w`;
Tests mit pytest und dem Testclient von FastAPI (`httpx`).

## Aufbau

```
tools/bam_tokens.css            Farben und Schriften (aus render_review.py herausgelöst)
app/bam_app/settings.py         + schreiben, Arbeitsordner, Modelle je Stufe, Schlüssel speichern/löschen
app/bam_app/providers/presets.py  Vorlagen für api_openai (Requesty, Mistral, eigener Endpunkt)
app/bam_app/web/
  server.py      App-Fabrik, Start/Ende, eine Instanz je Person, server.json
  security.py    Start-Token, Cookie, Host/Origin/Formular-Token, Kopfzeilen
  worker.py      Arbeitsprozess: der Ablauf wie cli.loop, JSON-Zeilen über Ein- und Ausgabe
  runs.py        im Server: Arbeitsprozesse starten, Halt merken, Antworten weiterreichen, Fortschritt, Abbruch
  views_*.py     Seiten: Einrichtung, KI verbinden, Start, Projekt (mit allen Halten), openBIS
  templates/, static/
app/launcher.pyw                Startfenster (tkinter, nur Standardbibliothek)
start_app.bat                   Doppelklick: verkleinert sich, startet launcher.pyw
start_konsole.bat               die bisherige Startdatei mit Menü
```

## Regeln für alle Aufgaben

1. **Geheimnisse:** Ein Schlüssel, Token oder Passwort steht nie in einer Datei, einem Protokoll, einer Adresse, einer
   Ausnahme, einer Vorlage oder einer Antwort des Servers. Formulare dafür: `type=password`, `autocomplete=off`,
   Antwort `Cache-Control: no-store`. Tests nutzen den nachgebauten Schlüsselspeicher aus `conftest.py`, nie den echten.
2. **Der Server führt keinen Schritt des Ablaufs aus** und ändert weder sein Arbeitsverzeichnis noch seine Umgebung.
3. **Nichts aus dem Internet laden**, keine eingebetteten Skripte oder Stile in den Vorlagen der App (CSP).
4. **Texte:** Deutsch, Anrede „Sie“, über eine Nachschlagefunktion `t("schlüssel")`, damit Englisch folgen kann.
   Fachbegriffe aus openBIS nur dort, wo sie nötig sind.
5. **Gestaltung:** Abschnitt 9.1 der Spezifikation. Farben und Schriften nur in `tools/bam_tokens.css`; ein Test
   schlägt fehl, wenn eine Vorlage oder ein Stylesheet der App einen Farbwert oder eine Schriftfamilie nennt.
6. **Tests und Prüfungen** starten nie die echten Programme `claude` oder `vibe`, sprechen mit keinem echten Dienst
   und lesen weder `~/.bam_app` noch den echten Schlüsselspeicher.
7. Variante 2 (`tools/`, `templates/`, `schemas/`) ändert sich nur durch Aufgabe 1.

## Aufgaben

### Aufgabe 1: Design-Tokens als Datei, Prüfseiten für die Einbettung

- Der Token-Block aus `tools/render_review.py` zieht nach `tools/bam_tokens.css`; `render_review.py` bindet die Datei
  beim Erzeugen ein. Die erzeugten Prüfseiten des Testprojekts bleiben Zeichen für Zeichen gleich (Test gegen den
  Stand vor der Änderung).
- Neuer Schalter `--embedded`: Die Seite gibt den Antworttext per `postMessage` an die umgebende Seite, statt ihn nur
  zum Kopieren zu zeigen. Ohne den Schalter bleibt alles wie heute.

### Aufgabe 2: Einstellungen schreiben, Vorlagen, Schlüssel, Modelle, Vibe-Schlüssel

- `settings.save(changes)`: schreibt `~/.bam_app/config.toml` in einem Zug (Zwischendatei, ersetzen), erhält, was es
  nicht kennt; neue Werte `workspace`, `[api_openai.models]`, `[api_anthropic.models]`, `[vibe_cli] own_key`.
- `settings.store_key(name, value)`, `forget_key(name)`, `has_key(name)`: Schlüsselspeicher; dieselben Namensregeln wie
  `api_key` (kein openBIS-Name).
- `providers/presets.py`: Vorlagen mit Adresse(n), Schlüsselname, Hinweistext; `which(cfg)` erkennt die gewählte
  Vorlage an der Adresse.
- `registry.make`: persönliche Modelle je Stufe gelten, wenn das Profil keine nennt.
- `vibe_cli`: mit `own_key` gibt der Adapter den Schlüssel aus dem Schlüsselspeicher (`VIBE_MISTRAL_API_KEY`) nur dem
  Vibe-Prozess als `MISTRAL_API_KEY` mit.
- `api_openai`: nennt die Antwort `usage.cost` und hat das Modell keinen Preis, zählt diese Angabe (endlich, nicht
  negativ, höchstens die bekannte Obergrenze); sonst wie bisher.
- `api_openai.list_models()`: die Modellliste des Endpunkts für die Auswahl (mit Zeitgrenze, wirft nie).

### Aufgabe 3: Server, Schutz, Lebenszeit

- `python -m bam_app serve [--workspace]`: FastAPI auf `127.0.0.1` und freiem Port; schreibt `~/.bam_app/server.json`
  (Port, Prozess, Startschlüssel); eine Instanz je Person; endet auf „Beenden“ oder ohne Fenster und ohne Lauf.
- `security.py` nach Abschnitt 15.4; jede Regel hat einen Test, der den Angriff nachstellt (fremder `Host`, fremder
  `Origin`, fehlendes Formular-Token, zweites Einlösen des Start-Tokens, Anfrage ohne Cookie).
- Grundgerüst der Seiten (Kopf in Petrol, Schrittleiste, Fußzeile mit „Beenden“), statische Dateien, Fehlerseiten.

### Aufgabe 4: Arbeitsprozess und Laufverwaltung

- `web/worker.py`: wie `cli.loop`, aber jeder Halt als JSON-Zeile hinaus, jede Antwort als JSON-Zeile herein; hält die
  Projektsperre; Anbieterwahl, Regeln des Fachbereichs und der Hinweis vor dem ersten Lauf wie in `__main__`; endet,
  wenn die Eingabe schließt. Anmeldung an openBIS aus einer Antwortzeile, nie aus einer Datei.
- `web/runs.py`: startet und beendet Arbeitsprozesse (ganzer Prozessbaum), merkt den aktuellen Halt je Projekt, reicht
  Antworten weiter, liefert Fortschritt aus `lauf.json` und den Ereignissen des Arbeitsprozesses als SSE.
- Tests: ein kleines Projekt läuft mit abgespielten Ergebnissen (`FakeProvider`) über das Protokoll von Anfang bis
  Ende; Abbruch mitten im Lauf; gesperrtes Projekt; Absturz des Arbeitsprozesses.

### Aufgabe 5: Gestaltung, Einrichtung, „KI verbinden“

- Zuerst den Skill `frontend-design:frontend-design` laden; Vorgabe sind `tools/bam_tokens.css` und die Prüfseiten.
- Seiten der Einrichtung (Arbeitsordner mit Ordnerdialog, KI verbinden, Fertig mit Desktop-Verknüpfung) und die
  Seite „KI verbinden“ nach Abschnitt 15.3: Karten je Anbieter mit Zustand, Schlüssel eingeben und löschen, prüfen,
  Probelauf, Modelle je Stufe, Standard wählen, Hinweise, Regeln des Fachbereichs.
- Gestaltungstest (Regel 5), Tastaturbedienung, sichtbarer Fokus.

### Aufgabe 6: Start, Projekt und alle Halte, openBIS

- Start: Projekte mit Schritt und offenem Prüfpunkt, „Neues Projekt“.
- Projekt: Schrittleiste mit Prüfpunkten, „Ihr nächster Schritt“, Fortschritt eines Laufs, Abbrechen, Größe verschieben,
  Sperre eines beendeten Laufs aufheben, Kostenhinweise.
- Je Halt eine Ansicht: Fragen (Formular), Freigabe (Prüfseite im abgeschotteten Rahmen, „freigeben“ oder Änderungen),
  Vorprojekt wählen, Senden (Issue-Text, Mail, Link eintragen), openBIS (Anmeldung, Trockenlauf, Anlegen bestätigen),
  Nachfrage ans Data-Store-Team, Fehler, fertig.

### Aufgabe 7: Start ohne Konsole

- `app/launcher.pyw`, `start_app.bat`, `start_konsole.bat`, Desktop-Verknüpfung nach Abschnitt 15.1.

### Aufgabe 8: Gesamtprüfung und Durchsicht

- Gegenprüfung der ganzen Oberfläche mit dem Blick eines Angreifers (lokale Webseite in einem anderen Tab, Inhalte eines
  Modells in Prüfseiten und Texten, zweite Person am selben Rechner).
- Ein Durchlauf im Browser mit abgespielten Ergebnissen; Bildschirmfotos bei 1280 und 1920 Pixel und schmal.
- Von Hand durch die Person: Doppelklick, echter Schlüssel, echter Probelauf, echtes openBIS.

---

## Stand nach dem Bau (2026-11-26)

Alle Aufgaben sind gebaut und gegengeprüft; maßgeblich ist das Repository. Die Gegenprüfungen fanden in jeder Aufgabe
Fehler, die kein Test gezeigt hatte. Die wichtigsten:

| Aufgabe | Befund der Gegenprüfung | Behoben in |
|---|---|---|
| 2 Einstellungen, Schlüssel | Ein Endpunkt konnte mit gemeldeten Kosten von 0 die Kostengrenze abschalten; Schlüsselname nicht an den Dienst gebunden; beliebige Umgebungsvariable als „API-Schlüssel“; persönliche Modelle trotz verbindlicher Liste; gleichzeitiges Speichern verlor Änderungen | `2a9766a`, `58e8443`, `0b903c3` |
| 3 Server | Sitzungs-Cookie ging an jeden lokalen Port; zweiter Start schickte den Startschlüssel an ein fremdes Programm; ein fremdes Cookie meldete die Person ab; **jedes Formular wurde in einem echten Browser mit 403 abgelehnt** (`Origin: null`); Protokollfilter konnte den Server anhalten; Server endete trotz offenem, schlafendem Tab | `f09aa9a`, `845ed10`, `300389a`, `f9c27ef`, `48fceb4` |
| 4 Arbeitsprozess | Antwort nicht an ihre Frage gebunden (ein Doppelklick gab die Zustimmung zum Datenhinweis); Abbruch hinterließ Sperren; `OPENBIS_TOKEN` der Umgebung ersetzte die Anmeldung; eine kaputte Zeile ließ einen Lauf für immer „arbeiten“ | `1d7cdb6`, `dbd8a6a` |
| 5, 6 Seiten | Prüfseite hätte den Sitzungspfad lesen können; sie konnte den Antworttext unbemerkt durch „X freigegeben“ ersetzen; „Neues Issue öffnen“ nahm jede Adresse; ein alter Tab konnte den laufenden Lauf abbrechen | `e3b05e9`, `bc96b50`, `a69e737`, `4312261` |
| 7 Start ohne Konsole | „Kein Python gefunden“ bei Umlaut im Benutzerordner; früher Fehlstart ohne jede Spur; kaputte oder verschobene Umgebung, doppelter Doppelklick, fehlende Fensterbibliothek, Abbruch der Einrichtung | `17fed29` |

Was dabei entstand und bleibt: `app/tests/test_browser.py` fährt den Ablauf in Edge durch (Marke `browser`,
übersprungen ohne Edge oder Playwright); `docs/superpowers/notes/web-routen.md` nennt die Regeln für neue Seiten;
Bildschirmfotos des Rundgangs unter `docs/superpowers/bildschirmfotos/2026-11-26/`.

Nicht geliefert, obwohl im Plan oder in der Spezifikation genannt: eine eigene Seite „openBIS“ (Anmeldung, Trockenlauf
und Anlegen erscheinen als Halte auf der Projektseite), englische Texte, die Ersatzschrift Barlow als Datei.

### Offene Punkte

- (erledigt am 2026-11-27) Die eingebettete Prüfseite sprach vom „Chat mit dem Agenten“ und von „Text kopieren“. In der
  eingebetteten Fassung heißt der Knopf jetzt „Text an die App geben“; nur die Antwortknöpfe übergeben einen Text, und
  der Platzhalter für unbeantwortete Teile wird nicht übergeben. Die Prüfseiten von Variante 2 bleiben Zeichen für
  Zeichen gleich.
- Ein Klick im selben Augenblick wie ein Scrollen kann im Rahmen der Prüfseite landen statt auf einem Knopf der App
  (der Browser führt den abgeschotteten Rahmen in einem eigenen Prozess). Mit 0,3 Sekunden Abstand tritt es nicht auf.
- Preise für Modelle über Requesty und Mistral fehlen in `models.yaml`: Die Kostengrenze zählt dort vorsichtig und
  hält Läufe eher zu früh an.
- Keine Gesamtkostengrenze je Aufgabe (offen seit Baustufe 1).
- Zwei gleichzeitige Starts von Konsole und Server sind beim Schreiben der Einstellungen nur durch Wiederholen
  abgesichert, nicht durch eine gemeinsame Sperre.
- Ordnernamen mit `!`, `^` oder `%NAME%` kann `start_app.bat` nicht.

### Von Hand zu prüfen (durch die Person, in dieser Reihenfolge)

1. Doppelklick auf `start_app.bat`: Blitzt die Konsole nur kurz auf? Erscheint das Fenster vor dem Explorer? Kommt die
   Installation durch den Proxy, wie lange dauert sie, endet sie mit „teilweise“? (`~/.bam_app/setup.log`)
2. Öffnet sich der Browser mit „Wo sollen Ihre Projekte liegen?“; funktioniert „Ordner auswählen …“ (Dialog im
   Vordergrund)?
3. „KI verbinden“: Requesty-Schlüssel eingeben, „Speichern und prüfen“; steht er danach in der Windows-Anmeldeinformations-
   verwaltung unter `bam_app` und nirgends sonst? Modelle je Stufe wählen, „Als Standard“, „Probelauf“ (kostet wenige
   Cent).
4. Mistral Vibe: erkannt mit richtiger Fassung? Probelauf. (Der Adapter ist gegen 2.26.1 gemessen.)
5. Zweiter Doppelklick bei laufender App: nur ein neuer Tab, kein zweiter Server (Task-Manager: `pythonw.exe`).
   Zweimal schnell hintereinander klicken.
6. Ein echtes Projekt bis Prüfpunkt A: Fragen beantworten, Prüfseite im Rahmen lesen, Vorschlag übernehmen, Häkchen,
   senden. Eigenen Text tippen und dann in der Prüfseite klicken: Bleibt Ihr Text stehen?
7. openBIS-Anmeldung an der Testinstanz, Lesen, später Trockenlauf und Anlegen (Plan 1b, Task 8 Step 4b gilt weiter).
8. Projekt in zwei Tabs öffnen, in einem abbrechen, im anderen antworten: Sagt der alte Tab, dass er veraltet ist?
9. „Beenden“; danach zeigt ein noch offener Tab „Die App wurde beendet“.
10. Tab zwei Stunden im Hintergrund lassen oder den Rechner 15 Minuten schlafen legen: Läuft die App noch?
11. Desktop-Verknüpfung anlegen und von dort starten.
12. Einen Start absichtlich scheitern lassen (z. B. `.venv` umbenennen, während kein Server läuft): Baut das Fenster
    die Umgebung neu, und was steht in `start.log`?
