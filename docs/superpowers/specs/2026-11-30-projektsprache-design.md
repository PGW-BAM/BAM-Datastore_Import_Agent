# Projektsprache Deutsch / English (App, Variante 3)

Stand: 2026-11-30 · Zweig: auf `app-variante-3` aufbauend

## Ziel

Beim Anlegen eines Projekts wählt die Person **Deutsch** oder **English**. Diese Sprache gilt für den ganzen Lauf
dieses Projekts: Oberfläche der Projektseiten, Interviewfragen und Vorschläge, PRD/ablauf, Inventar-Auswertung,
`design.md`, Prüfseiten, Antragstexte. Namen bleiben in beiden Sprachen zweisprachig (P8: „Deutsch / Englisch“,
`label` + `label_de`). Bestehende Projekte ohne Angabe bleiben Deutsch.

## Entscheidungen

1. **Wo die Wahl liegt.** `project.yaml` bekommt `language: de|en`. Das Formular „Neues Projekt“
   (`views_projekt.new_save` → `Workspace.create_project(..., language=)`) hat ein Auswahlfeld
   „Sprache / Language“ (Vorgabe Deutsch). Fehlt der Schlüssel oder ist er unbekannt: `de`. Die Sprache wird nach dem
   Anlegen nicht mehr geändert (kein Feld dafür); die Projektseite nennt sie.

2. **Globale Seiten** (Start, Einrichtung, KI verbinden, Neues Projekt, Fehlerseiten) **bleiben Deutsch**. Nur das
   Sprachfeld im Formular ist zweisprachig beschriftet. Eine globale Umschaltung wäre mit dem englischen Wörterbuch
   später billig, ist aber nicht Teil dieser Runde.

3. **Nachschlagen.** Neues Modul `bam_app/i18n.py` (ohne Web-Abhängigkeit): `LANGUAGES = ("de", "en")`,
   `normalize(value) -> "de"|"en"`, eine `ContextVar` mit der Sprache der laufenden Anfrage und `use(lang)`.
   `web/texts.py` bekommt `TEXTS_EN` mit genau denselben Schlüsseln; `t()` wählt das Wörterbuch nach der ContextVar
   (Englisch fehlt → Deutsch). Jede Projektansicht setzt die Sprache aus `project.yaml` (in `project_or_404` bzw. dem
   Ereignisstrom), `render()` gibt `lang` an `base.html` (`<html lang="{{ lang }}">`).

4. **Texte des Kerns, die die Person sieht.** Die Halte-Texte aus `steps.py` bis Prüfpunkt A und die häufigen danach
   (erste Interviewfrage, Freigabe, openBIS-Aktion, Senden, Admin, Vorprojekt, Fertig) und die Schrittnamen kommen aus
   einem kleinen Wörterbuch in `i18n.py` (`msg(key, lang, **v)`), mit derselben Gleichheitsprüfung der Schlüssel.
   **Fehlertexte** (Stopps „fehler“, Meldungen der Prüfer, openBIS-Fehler) bleiben in dieser Runde Deutsch; das ist
   eine bekannte Grenze und steht als Folgearbeit im Bericht. `STATUS.md` (für Agenten) bleibt Deutsch.

5. **Wie die KI die Sprache erfährt.** Die Prompt-Dateien bleiben einsprachig Deutsch (eine Quelle, keine doppelte
   Pflege). `tasks.Ctx` bekommt `language`; `tasks._instructions` hängt bei `en` einen Abschnitt „## Sprache der
   Ergebnisse“ an: alle Texte für Menschen auf Englisch (Fragen, `verstanden`, `vorschlag`, Prosa in PRD/ablauf,
   `inventory.md`, `design.md`, Antragstexte), Überschriften englisch mit derselben Nummerierung, die vorgegebenen
   englischen Überschriften und Tabellenköpfe je Aufgabe (s. 6), Namen weiter „Deutsch / Englisch“, Codes und
   Klassennamen des Abgleichs unverändert. Bei `de` ändert sich nichts an `AUFGABE.md` (bestehende Tests bleiben).

6. **Prüfer.**
   - `prd`: prüft schon nur Nummern („## N.“) und Platzhalter → unverändert.
   - Ablauftabelle: englisch heißt der Kopf `| No. | Step (German / English) | Recorded data (…) | Instruments / material | Files |`.
     `FILLED_ROW` ist sprachneutral.
   - `inventory_md`: nimmt je Abschnitt die deutsche **oder** englische Überschrift an
     (Stand/Status, Standard-Typen/Standard types, Altbestand/Legacy, Geräte/Instruments, Vergebene Codes/Assigned codes).
     Der Prompt nennt für `en` die englischen.
   - `gap_report`: kennt englische Klassennamen (REUSE, EXTEND, CREATE …) schon über `ALIASES` → unverändert.
   - Meldungstexte der Prüfer bleiben Deutsch (gehen an die KI, die sie versteht).

7. **Variante 2** (nur das, freigegeben mit diesem Entwurf):
   - `tools/render_review.py`: liest `language` aus `project.yaml`; damit `<html lang>` und die **Anfangsstellung** des
     Umschalters (eine eigene Wahl der Person im Browser gilt weiter). Die PRD-Ablauftabelle wird auch mit englischem
     Kopf erkannt (`step`, `data`, `instrument|equipment`, `file` neben `schritt`, `daten`, `ger`, `datei`).
   - `schemas/project.schema.json`: optionaler Schlüssel `language` (`de`|`en`).
   - `templates/`, `workflow/`: keine Änderung (die Vorlage bleibt Deutsch; der Sprachabschnitt sagt der KI, wie sie
     Überschriften übersetzt).

## Tests (TDD)

- Wörterbücher: `TEXTS` und `TEXTS_EN` haben dieselben Schlüssel und je Schlüssel dieselben `{platzhalter}`;
  ebenso das Kern-Wörterbuch.
- `t()` folgt der Sprache; Projekt ohne `language` → Deutsch.
- Neues Projekt mit `language=en`: `project.yaml` enthält `language: en`, Projektseite hat `lang="en"` und englische
  Texte; globale Seiten bleiben `lang="de"`.
- `_instructions`: bei `en` steht der Sprachabschnitt drin, bei `de` ist `AUFGABE.md` unverändert.
- `inventory_md` mit englischen Überschriften besteht.
- Lauf mit dem Fake-Anbieter: englisches Projekt bis Prüfpunkt A, Fragen/PRD englisch, Freigabe „A approved“.
- render_review: englisches Projekt → `lang="en"`, englischer Ablaufkopf wird gelesen.
- Ganze Suite grün (bis auf die zwei bekannten Fehlschläge dieses Rechners).

## Nachtrag 2026-12-01: Fehlertexte, STATUS.md, Seiten ohne Projekt

- **Fehlertexte des Kerns:** Fehler-Stopps, Hinweise und Ablehnungen aus `steps`, `tasks` und `openbis` (Anmeldung,
  Schutzprüfungen vor dem Anlegen) kommen aus `i18n.ERRORS`. Die öffentlichen Schritte (`advance`, `answer_round`,
  `choose_precedent`, `decide`, `sent`) setzen die Projektsprache für alles darunter. Der Worker setzt sie für die
  Anmeldung. Unverändert bleiben: Meldungen des KI-Anbieters, der Werkzeuge aus Variante 2 und von openBIS sowie die
  Prüfbefunde, die an die KI zurückgehen.
- **STATUS.md:** Rahmen, Schritt- und Prüfpunktnamen, Zustände, Abweichungen und die Verlaufseinträge, die die App
  schreibt, folgen der Projektsprache (`i18n.STATUS`). Einträge werden in der Sprache gespeichert, die beim Schreiben
  galt. Zitate der Person bleiben wörtlich. Die Zustandswerte in `status.json` bleiben deutsch (Logik).
- **Seiten ohne Projekt:** `language = "de"|"en"` in `config.toml`. Die Middleware setzt die Sprache je Anfrage, eine
  Projektseite überschreibt sie. Der Umschalter „English / Deutsch“ steht im Kopf aller Seiten ohne Projekt
  (`POST /sprache`). Die Einstellung ist auch die Vorauswahl beim Anlegen eines Projekts. Standard: Deutsch.
