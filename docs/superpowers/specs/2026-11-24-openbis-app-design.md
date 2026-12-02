# Variante 3: Data-Store-Assistent als lokale App

Stand: 2026-11-24. Status: Entwurf zur Prüfung. Grundlage: Zweig `standard-startprompt` (Variante 2).

## 1. Ziel

Eine App, die Mitarbeitende eines Fachbereichs vom Laborablauf bis zur angelegten openBIS-Struktur führt. Wer openBIS
kaum kennt, soll zum selben Ergebnis kommen wie jemand mit Erfahrung.

Dafür ändert sich gegenüber Variante 2 die Rollenverteilung:

| | Variante 2 (Browser-Agent) | Variante 3 (App) |
|---|---|---|
| Wer führt durch den Ablauf | der Agent, anhand der Schrittkarten | die App, als feste Schrittfolge im Code |
| Was das KI-Modell tut | alles außer openBIS und Senden | je Schritt eine enge Aufgabe mit festen Ergebnisdateien |
| Wer prüft Ergebnisse | der Agent ruft die Prüfwerkzeuge auf | die App ruft sie immer auf, vor jedem Menschen |
| openBIS | Mensch mit `bruecke.py`, Austausch über git | die App direkt, mit der Anmeldung der Person |
| Wissen des Fachbereichs | im Kopf Erfahrener | im Fachbereichsprofil und in den Vorprojekten |

Nicht-Ziele dieser Fassung: zentraler Server, Benutzerverwaltung, Daten in die fertige Struktur eintragen (dafür kommen
später andere Werkzeuge), Parser erzeugen, die Selbstverbesserungs-Schleife (`/bam-improve`), git-Automatik.

## 2. Rahmen

- **Laufort:** lokal auf dem BAM-Rechner der Person, im BAM-Netz. Python-Prozess plus Oberfläche im Browser unter
  `http://127.0.0.1:<port>`.
- **Rechte auf der Hauptinstanz** (BAM-Wiki „Rights and Roles“): Mitarbeitende sind Space Admin im eigenen Home Space
  (Projekte, Collections, Objekte anlegen), Space User in den Inventar-Spaces des Fachbereichs (Collections und Objekte,
  keine Projekte) und Project User in den BAM-Inventar-Projekten. Data Store Stewards und Fachbereichsleitung sind dort
  jeweils Admin. Masterdaten (Typen, Felder, Vokabulare) legt nur das Data-Store-Team an.
- **Folge:** Die App liest das Inventar direkt, legt aber nie Masterdaten auf der Hauptinstanz an. Fehlendes geht als
  Antrag nach dem offiziellen Weg (Issue bei `BAMresearch/bam-masterdata` plus Mail an datastore@bam.de), den die Person
  selbst sendet. Die eigene Testinstanz mit Admin-Rechten ist nur ein optionaler Testmodus (Baustufe 4).
- **Standard immer frisch:** bam-masterdata ist ein lebendes Projekt. Die App arbeitet nie gegen einen fest
  eingefrorenen Stand, sondern holt ihn vor jedem Schritt, der den Standard benutzt, neu von GitHub (Abschnitt 4.3).
  Das unterscheidet sie von Variante 2, die bewusst auf `v0.17.0` festgelegt ist.
- **Kompatibel mit Variante 2:** gleicher Projektordner `projects/<name>/`, gleiche Dateien, gleiche Prüfseiten, gleiche
  Regeln (`AGENTS.md`). Ein Projekt kann zwischen Browser-Agent und App wechseln.

## 3. Aufbau

```
Oberfläche (Browser, lokal)
        │  HTTP, nur 127.0.0.1
App-Kern (Python)
 ├─ Ablaufsteuerung     Schritte 1–8, Prüfpunkte A–E, Zustand in status.json
 ├─ Aufgabenpakete      je KI-Aufgabe: Eingaben, Anweisung, erlaubte Ergebnisdateien
 ├─ Prüfer              check_files, export_spec, checker, openbis_bridge.validate/check
 ├─ Fachbereichsprofil  Empfehlungen, Vorprojekte, Bausteine, Glossar
 ├─ KI-Anbieter         API (Anthropic, OpenAI-kompatibel) · Claude-CLI · Mistral-CLI
 └─ openBIS             Anmeldung, Rollen, lesen, prüfen, Trockenlauf, anlegen
```

Die vorhandenen Werkzeuge unter `tools/` bleiben, was sie sind. Die App importiert sie über genau ein Modul
(`backend.py`) und ruft ihre Funktionen direkt auf (`openbis_bridge.read_inventory/check/apply`,
`check_files.check_project`, `build_request`, `render_review`, `build_catalog`, `export_spec`).

### 3.1 Ablage im Repo

```
app/
  pyproject.toml
  bam_app/
    __main__.py        Befehle: serve | run | doctor
    workspace.py       Arbeitsordner: projects/, profiles/
    state.py           status.json, STATUS.md, Freigaben mit Prüfsummen
    steps.py           Schrittfolge, je Schritt: Eingaben, Aufgaben, Prüfer, Prüfpunkt
    standard.py        bam-masterdata frisch von GitHub, Katalog, Vergleich mit dem letzten Stand
    tasks.py           Aufgabenpaket bauen, ausführen, prüfen, übernehmen
    validators.py      Prüfer als Funktionen mit einheitlichem Ergebnis
    backend.py         einzige Stelle, die tools/* importiert
    profile.py         Fachbereichsprofil, Vorprojekte, Bausteine
    openbis.py         Sitzung, Rollen, Aktionen
    providers/
      base.py          Schnittstelle, Ergebnis, Fehlerarten
      claude_cli.py
      vibe_cli.py
      api_anthropic.py
      api_openai.py    auch für Mistral und interne Endpunkte
      file_tools.py    Lesen, Suchen, Schreiben, begrenzt auf den Arbeitsordner der Aufgabe
      fake.py          spielt feste Ergebnisse ab (Tests, Vorführung)
      models.yaml      Modell je Anbieter und Stufe (leicht, mittel, schwer)
    prompts/           Anweisung je Aufgabe (Markdown)
    web/
      server.py        FastAPI
      templates/       Jinja2
      static/          CSS im BAM-Stil der Prüfseiten, wenig JavaScript
  tests/
start_app.bat          legt .venv an, installiert, startet, öffnet den Browser
```

### 3.2 Arbeitsordner

Ein Ordner mit `projects/`, `profiles/` und `generated/` (Katalog des Standards). Er ist ein eigener Ordner, nicht das
Repo der App: Die App schreibt den Katalog bei jeder Änderung des Standards neu, und im Repo liegt der Katalog von
Variante 2 auf dem festen Stand `v0.17.0`, der nicht überschrieben werden soll. Der Arbeitsordner darf auf einem
gemeinsamen Laufwerk des Fachbereichs oder in einem eigenen git-Klon liegen; die App setzt keins von beidem voraus und führt selbst keine
git-Befehle aus. Solange eine Aufgabe läuft, liegt im Projekt eine Sperrdatei `.lock` (Benutzer, Zeit); öffnet jemand
anderes das Projekt, zeigt die App das an und arbeitet nur lesend.

Einstellungen der Person (gewählter Anbieter, Arbeitsordner) liegen in `~/.bam_app/config.toml`. API-Schlüssel liegen
im Schlüsselspeicher des Betriebssystems (`keyring`) oder kommen aus einer Umgebungsvariable, nie im Arbeitsordner.

## 4. Ablaufsteuerung

Acht Schritte und fünf Prüfpunkte wie in `workflow/README.md`. Je Schritt ist im Code festgelegt, was die App selbst
tut, welche KI-Aufgaben laufen und was die Person tut.

| # | Schritt | App (ohne KI) | KI-Aufgaben | Person |
|---|---|---|---|---|
| 1 | Standard laden | bam-masterdata frisch von GitHub holen, `build_catalog`, mit dem letzten Stand vergleichen (4.3) | – | – |
| 2 | Interview | Fragenformular, `interview.md` fortschreiben, Prüfseite `prd` | `interview_runde`, `prd` | antwortet; ◆ A |
| 3 | Ist-Stand | Inventar direkt lesen → `inventory_<instanz>.json` | `inventar_auswertung` | meldet sich an |
| 4 | Struktur | Vorprojekt anbieten, `check_files`, Prüfseite `struktur` | `anforderungen`, `struktur` | übernimmt Vorprojekt oder nicht; ◆ B |
| 5 | Abgleich | – | `abgleich` | – |
| 6 | Antrag | `export_spec`, `build_request`, `checker`, Prüfseite `antrag` | `datenmodell`, `antragstexte` | ◆ C; sendet selbst, trägt Issue-Link ein (◆ D) |
| 7 | Lieferung | lesen, `check` → `delivery_check.md` | `nachfrage` (nur wenn etwas fehlt) | meldet sich an |
| 8 | Anlegen | `validate`, `check`, Trockenlauf, Prüfseite `trockenlauf`, nach E anlegen | `objektliste` (`structure.json`) | ◆ E; bestätigt das Anlegen |

Gibt es in Schritt 5 nichts zu beantragen (kein NEU, ERWEITERN oder NACHZIEHEN), überspringt die App die Schritte 6
und 7 wie in Variante 2; die Prüfpunkte C und D stehen dann als „entfällt“ im Zustand.

### 4.1 Zustand

`projects/<name>/status.json` ist die Wahrheit für die App. `STATUS.md` wird daraus bei jeder Änderung neu geschrieben,
im Tabellenformat von Variante 2, damit ein Browser-Agent das Projekt weiter lesen kann.

```json
{
  "step": 4,
  "steps": {"2": {"state": "done", "date": "2026-11-24"}},
  "gates": {"A": {"state": "approved", "date": "…", "by": "…", "text": "A freigegeben",
                  "files": {"prd.md": "sha256:…"}}},
  "provider": {"id": "claude_cli"},
  "size": {"class": "mittel", "steps": 12, "values": 38, "new_objects": "nein", "set_by": "app"},
  "precedent": {"project": "fb72_welded_fatigue", "mode": "adapt"},
  "deviations": [{"setting": "structure.patterns", "recommended": "M1,M4,M5", "chosen": "M2",
                  "reason": "…", "date": "…"}],
  "log": [{"date": "…", "text": "…"}]
}
```

- **Freigaben:** Eine Freigabe speichert Datum, Person (openBIS-Benutzer, sonst Windows-Benutzer), den Antworttext der
  Prüfseite und die Prüfsummen der freigegebenen Dateien. Ändert sich eine dieser Dateien später, zeigt die App den
  Prüfpunkt als „veraltet“ und sperrt die Folgeschritte, bis neu freigegeben ist.
- **Änderungswünsche** sind keine Freigabe. Der Text der Prüfseite geht als `feedback.md` in einen neuen Lauf derselben
  Aufgabe.
- **Projekt aus Variante 2 öffnen** (kein `status.json`): Die App zeigt, welche Dateien vorhanden sind, schlägt den
  Schritt vor und fragt die Person einmal, welche Prüfpunkte als freigegeben gelten. Sie liest dafür nicht `STATUS.md`
  aus.

### 4.2 Interview als geführtes Formular

Kein freier Chat. Die App zeigt je Runde einen Ablaufschritt mit höchstens fünf Fragen (Grundfragen aus
`workflow/interview_fragen.md`, dazu Nachfragen), jede mit Antwortfeld und „weiß ich nicht / später“. Die Aufgabe
`interview_runde` ist zustandslos: Sie bekommt `interview.md` und `ablauf.md` im bisherigen Stand und liefert
`runde.json` mit den nächsten Fragen, Vorschlägen (als Vorschlag markiert) und `fertig: true/false`. Die App führt das
Protokoll, nicht der Anbieter. Deshalb kann die Person jederzeit aufhören, später weitermachen oder den Anbieter
wechseln.

### 4.3 Standard immer frisch

Die App hält einen eigenen Klon von `BAMresearch/bam-masterdata` unter `~/.bam_app/bam-masterdata`. Importtest und
`checker` laden `bam_masterdata` aus diesem Klon (die App setzt ihn für diese Hilfsprogramme an den Anfang des
Suchpfads), damit sie denselben Stand benutzen wie der Katalog. Die App installiert den Klon nicht: Eine Installation
würde bei jedem neuen Stand Installationscode von GitHub ausführen und könnte die Pakete der App selbst verändern.
Die Pakete, die bam-masterdata braucht, werden einmal bei der Einrichtung installiert (`pip install bam-masterdata`);
fehlt später eines, sagt die App welches.

Der Klon gehört der App. Lokale Änderungen darin verwirft sie, einen unbrauchbaren Klon legt sie beiseite und holt ihn
neu, und zwei Fenster der App aktualisieren ihn nie gleichzeitig. Git fragt dabei nie nach Zugangsdaten und bekommt
von der Umgebung der Person nur, was es für den Weg zu GitHub braucht (Pfade, Proxy, Zertifikate).

**Was das bedeutet:** Wer `main` folgt, führt beim Prüfen neuer Klassen den jeweils neuesten Code von bam-masterdata
auf dem eigenen Rechner aus. Ein Fachbereich, der das nicht will, nennt im Profil ein Release-Tag (`standard.ref`).

- **Welcher Stand:** der neueste Commit des Zweigs `main`. Das Fachbereichsprofil kann einen anderen Zweig oder ein
  Release-Tag nennen (`standard.ref`). Es zählt weiterhin nur `bam_masterdata/datamodel/v0/`.
- **Wann:** vor den Schritten 1, 4, 5 und 6 und unmittelbar vor Prüfpunkt D. Liegt die letzte erfolgreiche Abfrage
  weniger als eine Stunde zurück, fragt die App nicht erneut.
- **Was passiert:** `git fetch`, auf den Stand wechseln, Katalog neu bauen, wenn sich der Commit geändert hat. Die App
  hält Zweig, Commit, Datum und Zeitpunkt der Abfrage in `status.json` fest (`standard`) und schreibt den Stand nach
  `project.yaml` (`bam_masterdata: main@<commit>`).
- **Vergleich mit dem letzten Stand:** Hat sich der Commit geändert, vergleicht die App alten und neuen Katalog
  (neue, entfernte, geänderte Typen und Vokabulare) und prüft, was davon das Projekt berührt: Codes aus
  `design.json`, `gap-report.md` und `spec.json`.

| Änderung im Standard | Folge für das Projekt |
|---|---|
| berührt das Projekt nicht | Stand wird fortgeschrieben, Eintrag im Verlauf |
| ein im Projekt benutzter Typ oder ein Vokabular hat sich geändert | Abgleich (Schritt 5) läuft neu; ändert sich `gap-report.md`, ist Prüfpunkt C veraltet |
| ein Element, das das Projekt als NEU beantragen will, gibt es jetzt im Standard | wie oben, zusätzlich ein deutlicher Hinweis: „Inzwischen im Standard: …“ |

- **Ohne Verbindung zu GitHub:** Die App arbeitet mit dem letzten Stand weiter und zeigt dessen Alter. Prüfpunkt D
  (Antrag senden) lässt sie erst zu, wenn der Standard in den letzten 24 Stunden erfolgreich abgefragt wurde, damit
  niemand etwas beantragt, das es inzwischen gibt. Gibt es noch gar keinen Klon, hält Schritt 1 an. Nach einer
  gescheiterten Abfrage wartet die App zehn Minuten, bevor sie es von selbst wieder versucht (außer vor Prüfpunkt D).
- **Andere Störungen** unterscheidet die App von fehlender Verbindung und sagt, was es ist: Git fehlt auf dem Rechner,
  den genannten Stand gibt es nicht, die lokale Kopie lässt sich nicht aktualisieren, ein anderes Fenster aktualisiert
  gerade, oder der neue Stand lässt sich nicht auswerten. Im letzten Fall (etwa ein Fehler im neuesten Commit) bleibt
  die App beim bisherigen Katalog, bis der Standard wieder lesbar ist.
- **Was verglichen wird:** je Typ und Vokabular die Felder (eigene und geerbte) mit Datentyp, Vokabular und
  Pflichtangabe sowie die Begriffe. Zum Projekt zählen auch die Felder, die es neu beantragen will.

## 5. Aufgabenpakete

Jede KI-Aufgabe läuft gleich ab, egal mit welchem Anbieter:

1. Die App legt `projects/<name>/.work/<aufgabe>-<zeit>/` an mit
   - `in/`: Kopien der Eingabedateien (z. B. `prd.md`, `catalog.json`, `inventory.md`, Vorprojekt, `feedback.md`),
   - `AUFGABE.md`: Anweisung aus `prompts/<aufgabe>.md`, der zugehörigen Schrittkarte, den Regeln aus `AGENTS.md` und
     den Empfehlungen des Fachbereichs,
   - `out/`: leer; nur hierhin darf geschrieben werden, und nur die für die Aufgabe genannten Dateinamen.
2. Der Anbieter arbeitet in diesem Ordner, ausschließlich mit Dateiwerkzeugen (lesen, suchen, schreiben). Keine Shell,
   kein Netz, kein Zugriff außerhalb.
3. Die App prüft `out/` mit den Prüfern der Aufgabe.
4. Bei Fehlern startet sie denselben Anbieter erneut mit der Fehlermeldung als `in/pruefung.md`. Es gibt höchstens
   zwei solche Korrekturläufe, also höchstens drei Läufe je Aufgabe.
5. Bestanden: Die Dateien werden ins Projekt übernommen, der Zustand rückt vor. Nicht bestanden: Der Zustand bleibt,
   die Person sieht die Meldung in einfacher Sprache und kann wiederholen oder den Anbieter wechseln.

| Aufgabe | Schreibt | Prüfer |
|---|---|---|
| `interview_runde` | `runde.json` | JSON-Schema |
| `prd` | `ablauf.md`, `prd.md` | Abschnitte nach `templates/prd.md`, Ablauftabelle vorhanden |
| `inventar_auswertung` | `inventory.md` | Pflichtabschnitte vorhanden |
| `anforderungen` | `requirements.json` | JSON-Schema |
| `struktur` | `design.json`, `design.md` | `check_files` (2–4 Varianten, genau eine empfohlen, Namen zweisprachig) |
| `abgleich` | `gap-report.md` | jede Zeile hat Klasse und Beleg; jeder Typ aus `design.json` kommt vor |
| `datenmodell` | `datamodel/*.py`, `extend.json` | zuerst: die Dateien enthalten nur Importe aus `bam_masterdata` und Klassen mit Feld-Definitionen, `extend.json` hat die erwartete Form; dann Importtest (`export_spec`), `checker` ohne Fehler |
| `antragstexte` | `request/issue.md`, `request/mail.txt` | Pflichtteile vorhanden, kein Platzhalter übrig außer `<Issue-Link>` und `<Name>`, die die Person beim Senden einträgt |
| `nachfrage` | `request/nachfrage.md` | nennt jede fehlende Zeile aus `delivery_check.md` |
| `objektliste` | `structure.json` | Space und Projekt wie in `project.yaml`; `@file:` nur auf Dateien des Ergebnisses; `check_files`, `openbis_bridge.validate_structure`, `check` gegen das Inventar |
| `gegenpruefung` (nur nach 5.1) | `befunde.json` | JSON-Schema; jeder Befund hat Art, Fundstelle und Regel |

Für `runde.json`, `requirements.json` und `befunde.json` kommen drei neue Schemas nach `schemas/`
(`runde.schema.json`, `requirements.schema.json`, `befunde.schema.json`); die übrigen Prüfer gibt es schon. `gap-report.md` behält das Tabellenformat von Variante 2
mit den Klassen NUTZEN, ERWEITERN, NEU, NACHZIEHEN und GERÄT FEHLT.

Die Protokolle jedes Laufs bleiben unter `.work/` liegen (Eingaben, Ausgaben, Kosten, Fehlermeldung). `.work/` steht in
`.gitignore`; für einen eigenen Arbeitsordner legt die App beim ersten Projekt eine `.gitignore` an.

**Der Arbeitsordner eines Laufs ist nicht vertrauenswürdig.** Was ein Anbieter dort hinterlässt, behandelt die App wie
fremde Eingaben: Sie folgt dort keiner Verknüpfung (symbolischer Link, Windows-Junction), verwirft harte Links, übernimmt nur die
Dateinamen, die die Aufgabe nennt, und baut die Eingaben einer Gegenprüfung neu aus den Quellen auf. Der Importtest der
Aufgabe `datenmodell` lädt Python-Dateien des Anbieters; deshalb prüft die App vorher am Syntaxbaum, dass darin nichts
Ausführbares steht, und gibt den Hilfsprogrammen, die die Dateien laden, eine Umgebung ohne Tokens, Schlüssel und
Passwörter. Die Übernahme ins Projekt geschieht ganz oder gar nicht; scheitert sie, steht das Projekt wie vorher, oder die
Meldung nennt genau, was liegen blieb.

### 5.1 Aufwand nach Komplexität

Die App setzt so viel KI ein, wie Aufgabe und Projekt brauchen, nicht mehr. Zwei Größen bestimmen das: die Stufe der
Aufgabe (fest) und die Größe des Projekts (gemessen). Die Person muss dafür nichts einstellen.

**Stufe der Aufgabe.** Jede Aufgabe hat eine Grundstufe. Jeder Anbieter ordnet den drei Stufen ein Modell zu.

| Stufe | Aufgaben | Warum |
|---|---|---|
| leicht | `interview_runde`, `inventar_auswertung`, `antragstexte`, `nachfrage` | zusammenfassen, formulieren, nachfragen |
| mittel | `prd`, `anforderungen`, `abgleich`, `objektliste` | vollständig und regelgenau übertragen |
| schwer | `struktur`, `datenmodell` | entwerfen und abwägen; Fehler wirken bis in den Antrag |

| Anbieter | leicht | mittel | schwer |
|---|---|---|---|
| Anthropic (`api_anthropic`, `claude_cli`) | `claude-haiku-5-5` | `claude-sonnet-5-5` | `claude-opus-5-5` |
| Mistral (`api_openai`, `vibe_cli`) | Mistral Small 4 | `mistral-large-4-0` | `mistral-large-4-0` (einen eigenen Schalter für den Denkaufwand setzt die App hier nicht; mittel und schwer unterscheiden sich bei Mistral nur in den Grenzen) |
| anderer OpenAI-kompatibler Endpunkt | im Profil einzutragen | im Profil einzutragen | im Profil einzutragen |

Die Zuordnung steht in `providers/models.yaml` und lässt sich im Fachbereichsprofil überschreiben (z. B. „schwer“ auf
`claude-fable-5-2`). Kennt ein Endpunkt nur ein Modell, nutzen alle Stufen dieses.

**Größe des Projekts.** Nach Prüfpunkt A zählt die App in `ablauf.md` und `requirements.json`, ohne KI:

| Merkmal | klein | mittel | groß |
|---|---|---|---|
| Ablaufschritte | bis 6 | 7 bis 15 | mehr als 15 |
| Werte und Auswahllisten | bis 25 | 26 bis 80 | mehr als 80 |
| unterwegs entstehen neue Objekte (Zwischenprodukte, Teilstücke) | nein | ja | ja, an mehreren Stellen |

Es gilt die höchste Einstufung eines Merkmals. Die App zeigt die Einstufung mit den gezählten Werten; die Person kann
sie um eine Klasse herauf- oder herabsetzen, das wird wie eine Abweichung festgehalten.

**Was die Größe ändert.**

| | klein | mittel | groß |
|---|---|---|---|
| Modellstufe | Grundstufe | Grundstufe | Aufgaben der Stufe „mittel“ laufen auf „schwer“ |
| Zerlegung | ein Lauf je Aufgabe | ein Lauf je Aufgabe | `struktur`: erst Varianten und Gerüst, dann je Objekttyp ein Lauf; `datenmodell`: je Typ ein Lauf; `objektliste`: je Serie ein Lauf |
| Gegenprüfung | keine | für `struktur` | für `struktur`, `abgleich`, `datenmodell` |
| Grenzen für Runden und Kosten | einfach | anderthalbfach | dreifach |

- **Zerlegung** macht die App, nicht der Anbieter: Sie startet die Teilläufe nacheinander, jeder mit eigenem
  Arbeitsordner und dem Ergebnis des vorigen unter `in/`. Die Prüfer laufen am Ende über das zusammengesetzte Ergebnis.
  So verhält sich jeder Anbieter gleich, auch einer ohne eigene Unteragenten.
- **Gegenprüfung** ist ein zweiter Lauf mit frischem Kontext (Aufgabe `gegenpruefung`, Stufe wie die geprüfte Aufgabe).
  Er liest Eingaben und Ergebnis, schreibt nur `befunde.json` und ändert nichts. Befunde der Art „Fehler“ (Regel aus
  `AGENTS.md` oder Angabe aus dem PRD verletzt, mit Fundstelle) lösen einen Korrekturlauf aus und zählen zu den
  höchstens zwei Korrekturen. Befunde der Art „Hinweis“ stehen neben der Prüfseite, die Person entscheidet.
- Die deterministischen Prüfer laufen immer zuerst. Eine Gegenprüfung startet nur für Ergebnisse, die sie bestanden
  haben.

## 6. KI-Anbieter

### 6.1 Schnittstelle

```python
class Provider(Protocol):
    id: str
    def probe(self) -> Probe: ...            # installiert? Version? angemeldet?
    def run(self, task: Task, on_event) -> RunResult: ...

@dataclass
class Task:
    workdir: Path            # Arbeitsordner der Aufgabe
    instructions: Path       # AUFGABE.md
    writable: list[str]      # erlaubte Dateinamen unter out/
    tier: str                # leicht | mittel | schwer (Abschnitt 5.1); der Adapter wählt daraus das Modell
    max_turns: int
    max_cost: float | None
    time_limit: int          # Sekunden

@dataclass
class RunResult:
    ok: bool
    error: ProviderError | None   # nicht_installiert | nicht_angemeldet | limit | zeit | abbruch | sonstiges
    cost: float | None
    log: Path
```

Kein Anbieter liefert das Ergebnis als Text zurück. Das Ergebnis sind immer die Dateien in `out/`. Deshalb braucht die
App kein Ausgabeschema des Anbieters und behandelt alle gleich.

### 6.2 Adapter

| Adapter | Aufruf | Dateiwerkzeuge | Grenzen | Anmeldung prüfen |
|---|---|---|---|---|
| `claude_cli` | `claude -p --output-format json`, Anweisung über stdin, Arbeitsverzeichnis = Arbeitsordner | `--tools Read,Write,Edit,Glob,Grep`, `--permission-mode acceptEdits` | `--max-turns`, `--max-budget-usd` | `claude --version`, `claude auth status` |
| `vibe_cli` | `vibe --prompt-file AUFGABE.md --workdir . --output json --output-dir vibe --trust --agent accept-edits` | eingebauter Agent `accept-edits`, über `--enabled-tools` nur `read_file`, `write_file`, `edit`, `grep` | `--max-turns`, `--max-price`, `--time-limit` | `vibe --version` (mindestens 2.26); die Anmeldung zeigt sich erst beim ersten Lauf |
| `api_anthropic` | Messages API mit Werkzeugaufrufen, eigene Schleife | `file_tools.py` | Runden, Kosten, Zeit | Probeaufruf |
| `api_openai` | Chat Completions mit Werkzeugaufrufen; der Endpunkt kommt aus dem Fachbereichsprofil oder den eigenen Einstellungen (Abschnitt 7) | `file_tools.py` | Runden, Kosten, Zeit | Probeaufruf |

- `api_openai` deckt Mistral (`https://api.mistral.ai/v1`) und einen möglichen BAM-internen Endpunkt ab.
- **Die Grenze des Arbeitsordners** halten bei den beiden API-Anbietern die Werkzeuge der App selbst
  (`file_tools.py`: `liste`, `lies`, `suche`, `schreibe`): Ein Pfad wird zuerst an seinen Teilen beurteilt, kein Teil
  des Weges darf eine Verknüpfung sein, gelesen werden nur gewöhnliche Dateien ohne zweiten Namen, und `schreibe`
  ersetzt nur die Dateinamen aus `Task.writable` unter `out/`. **Bei den beiden CLIs ist diese Grenze nicht geprüft:**
  Sie bringen eigene Dateiwerkzeuge mit. Die ursprünglich vorgesehene eigene Agent-Datei für Vibe mit
  `outside_workdir = "deny"` gibt es nicht; ob die eingebauten Mittel dasselbe leisten, klärt erst die Handprüfung
  (Plan 1c, Task 8). Bis dahin weist die App bei jedem Lauf mit einer CLI darauf hin, sie nicht für vertrauliche Inhalte
  zu verwenden.
- **Umgebung der CLI-Prozesse:** Die App entfernt alles, was wie ein Geheimnis heißt (Token, Schlüssel, Passwörter,
  auch die anderer Dienste), und lässt nur stehen, was die jeweilige CLI für ihre eigene Anmeldung braucht. Ist
  „persönliches Konto“ gewählt, entfernt sie auch `ANTHROPIC_API_KEY` bzw. `MISTRAL_API_KEY`, weil ein geerbter
  Schlüssel sonst Vorrang vor der Anmeldung hätte. Die Werte der Variablen sieht sie nicht an.
- **Start der CLI:** Ausgabe in Dateien, beim Zeitlimit und bei jedem Abbruch (auch Strg+C) wird der ganze Prozessbaum
  beendet. Ein Programm, das unter Windows eine `.cmd`-Datei ist, wird nicht mit Argumenten oder aus einem Ordner
  gestartet, die `cmd.exe` anders lesen würde.
- **Schlüssel:** Ein API-Anbieter sendet nur seinen eigenen Schlüssel und nur an den Endpunkt, der für ihn gilt; ohne
  eigenen Schlüssel wird keine Verbindung aufgebaut. Der Schlüssel steht in keiner Datei, Meldung oder Ausnahme.
- **Kosten:** Jede Runde zählt, auch die gescheiterte, im Zweifel zu hoch. Hat ein Modell keinen Preis, rechnet die
  Grenze mit dem höchsten Preis der Tabelle; ausgewiesen wird dann „unbekannt“, nie 0.

### 6.3 Verbinden

Seite „KI verbinden“: Die App prüft alle Adapter (`probe`) und zeigt je Anbieter „bereit“, „nicht installiert“,
„nicht angemeldet“ oder „Version zu alt“ mit dem nächsten Handgriff. Anmelden bei einer CLI macht die Person selbst im
Terminal (`claude auth login`, `vibe --setup`); die App fasst keine Anmeldedaten der Abos an.

Hinweis auf der Seite, sichtbar bei den CLI-Anbietern: Die Anmeldung mit persönlichem Abo ist für die Einzelnutzung
gedacht. Anthropics Bedingungen verlangen für Produkte API-Schlüssel und regeln den Aufruf der CLI durch ein internes
Werkzeug nicht eindeutig; Mistral verbietet nur die Einbindung in Produkte für Dritte. Für den Regelbetrieb im
Fachbereich empfiehlt die App deshalb einen API-Schlüssel oder einen Team-/Enterprise-Vertrag.

Vor dem ersten Lauf zeigt die App einmal je Projekt, Anbieter und Endpunkt, was an den Anbieter geht und wohin:
Interview-Antworten, PRD, Katalog des Standards und der Export der Instanz (Typen, Projekte, Collections, Namen der
Geräte im Inventar), dazu gegebenenfalls die freigegebenen Strukturen früherer Projekte des Fachbereichs und die
Empfehlungen des Profils. Bei den CLIs nennt der Hinweis den üblichen Dienst und sagt, dass die eigene Konfiguration des
Programms das Ziel bestimmt. Die Person bestätigt das; die Zustimmung steht im Status des Projekts und gilt je Adresse
samt Pfad. Zugangsdaten und Messdaten gehen nie hinaus. Ein API-Anbieter sendet nur verschlüsselt (`https`; `http` nur
zum eigenen Rechner) und nie einen Schlüssel oder eine Adresse aus der Umgebung, die nicht ausdrücklich seine ist.

## 7. Fachbereichsprofil

Datei `profiles/<fachbereich>.yaml`, gepflegt von Data Store Steward oder Fachbereichsleitung. Die App hat keine eigene
Rechteverwaltung: Pflegen kann, wer in den Ordner schreiben darf. Alles im Profil ist eine Empfehlung mit Begründung.
Eine Ausnahme kann verbindlich sein: die Liste der erlaubten KI-Anbieter (Datenschutz). Zur Liste gehört, wohin ein
API-Anbieter sendet (`llm.endpoints`): Ist die Liste verbindlich, gilt für jeden Anbieter der Endpunkt aus dem Profil,
sonst der übliche des Anbieters; ein eigener Endpunkt aus den Einstellungen der Person oder der Umgebung wird dann
abgelehnt. Ohne verbindliche Liste darf die Person einen eigenen Endpunkt eintragen. Lässt sich die Liste nicht sicher
bestimmen (Profil nicht lesbar, widersprüchlich), ist kein Anbieter erlaubt. Dasselbe gilt für die Endpunkte: Bei
verbindlicher Liste zählen die Einträge aller Profile des Fachbereichs; ein unbrauchbarer Eintrag (kein `https`,
unbekannter Anbieter) oder zwei verschiedene Adressen für einen Anbieter beenden den Lauf, statt auf den üblichen
Endpunkt auszuweichen.

```yaml
division: FB 7.2
bam_oe: "<Begriff aus dem Vokabular BAM_OE>"
maintainers: ["<Name>"]
instances:
  haupt: {url: "https://…", role: user}
  test:  {url: "https://playground.datastore.bam.de", role: user}
inventory_projects: ["/…/7_2_EQUIPMENT_OPEN"]
standard: {ref: main}           # optional; Zweig oder Release-Tag von bam-masterdata
recommendations:
  - key: structure.patterns
    value: [M1, M4, M5, M6]
    reason: "Prozesslinie, Geräte als Felder; so entschieden im Projekt Wöhlerversuche"
    source: fb72_welded_fatigue
precedents: {pin: [fb72_welded_fatigue], hide: []}
glossary: [{de: "Bruchfläche", en: "fracture surface"}]
interview_extra: [{keyword: "Schwingbreite", questions: ["…"]}]
llm:
  allowed: [api_openai, vibe_cli, claude_cli, api_anthropic]
  binding: false
  default: api_openai
  endpoints:                    # optional; wohin ein API-Anbieter sendet
    api_openai: "https://api.mistral.ai/v1"
  models:                       # optional; überschreibt providers/models.yaml
    api_anthropic: {schwer: "claude-fable-5-2"}
```

- **Vorprojekte:** Jedes Projekt im Arbeitsordner mit freigegebenem Prüfpunkt B und demselben Fachbereich ist
  automatisch Vorlage; die Leitung kann welche anheften oder ausblenden. Vor der Aufgabe `struktur` zeigt die App die
  Vorprojekte mit gewählter Variante, Mustern und Kennzahlen und fragt: **übernehmen**, **anpassen** (mit Freitext, was
  anders ist) oder **neu entwerfen**. Bei „übernehmen“ und „anpassen“ geht das `design.json` des Vorprojekts als
  `in/vorprojekt/` in die Aufgabe; die übertragene Struktur wird die empfohlene Variante, daneben stehen ein bis drei
  Alternativen. Prüfpunkt B bleibt in jedem Fall.
- **Bausteine:** Aus den `spec.json` aller Projekte des Fachbereichs berechnet die App, welche Typen, Felder und
  Vokabulare schon beantragt oder geliefert sind (`in/bausteine.json`). Die Aufgabe `abgleich` nutzt sie als dritte
  Quelle neben Standard und Instanz.
- **Glossar und Nachfragen** fließen in `interview_runde` und `struktur`.
- **Abweichungen:** Weicht ein Projekt von einer Empfehlung ab, fragt die App nach einem Satz Begründung und legt ihn in
  `status.json` ab. Die Seite „Fachbereich“ listet alle Abweichungen; sie sind erlaubt.
- **Ohne Profil** arbeitet die App mit den allgemeinen Regeln aus `workflow/` und fragt Instanz, Space und
  Inventar-Projekte beim Anlegen des Projekts ab.

## 8. openBIS

- **Anmeldung** je Instanz mit Personal Access Token oder Benutzername und Passwort. Das Token bleibt im Speicher des
  App-Prozesses; `OPENBIS_TOKEN` wird gelesen, wenn gesetzt. Nichts davon wird gespeichert oder weitergereicht.
- **Rollen:** Nach der Anmeldung liest die App die eigenen Rollenzuweisungen und zeigt, was die Person wo darf. Daraus
  folgen der vorgeschlagene Space für neue Projekte (der eigene Home Space) und, wer eine Lücke schließt:

| Lücke | Wer | Was die App tut |
|---|---|---|
| Typ, Feld, Vokabular oder Begriff fehlt | Data-Store-Team | Antragspaket (Schritt 6), bei Nachlieferung `nachfrage` |
| Gerät fehlt im Inventar des Fachbereichs | Data Store Steward | fertiger Text für den Steward; mit eigenem Schreibrecht dort: mit anlegen, nach Rückfrage |
| Projekt im Inventar-Space fehlt | Data Store Steward | Hinweis, kein Versuch |
| Pflichtfeld in `structure.json` fehlt | App | neuer Lauf von `objektliste` |

- **Aktionen:** `lesen`, `prüfen`, `trockenlauf`, `anlegen` rufen `openbis_bridge` auf und schreiben dieselben Dateien
  wie `bruecke.py` (`inventory_<instanz>.json`, `delivery_check.md`, `reports/…`). `anlegen` ist erst nach freigegebenem
  Prüfpunkt E möglich, verweigert bei Lücken und verlangt eine ausdrückliche Bestätigung mit Instanz, Space und Anzahl
  der Objekte. Es legt nur an, was fehlt, und ändert oder löscht nichts.
- **Testinstanz** (Baustufe 4): Ist im Profil `role: admin_test` gesetzt und hat die Person dort Instanz-Admin-Rechte,
  bietet die App zusätzlich „Masterdaten direkt anlegen“ aus `spec.json` an. Auf Instanzen mit `role: user` gibt es
  diese Funktion nicht.

## 9. Oberfläche

FastAPI mit Jinja2-Seiten und wenig JavaScript; Fortschritt langer Aufgaben über Server-Sent Events. Der Server bindet
nur an `127.0.0.1` und verlangt ein Sitzungs-Token, das `start_app.bat` beim Öffnen des Browsers mitgibt. Texte auf
Deutsch und Englisch umschaltbar, Anrede „Sie“.

### 9.1 Gestaltung: BAM-Design, verbindlich

Die App sieht aus wie die Prüfseiten, weil sie dieselbe Quelle nutzt. Der Token-Block, der heute in
`tools/render_review.py` steht (dort als „BAM Design System (00_BAM_Design_System)“ bezeichnet), wandert in eine
Datei `tools/bam_tokens.css`. `render_review.py` bindet sie beim Erzeugen ein, die App lädt sie als erstes Stylesheet.

| Regel | Festlegung |
|---|---|
| Farben | Petrol `#002832` für Überschriften und dunkle Flächen, Cyan `#00AFF0` als einziger Akzent, Steel `#00556A`, die Graustufen der Tokens; Rot `#D2001F` nur für Warnungen und Fehler |
| Schrift | Klavika (auf BAM-Rechnern installiert), Ersatz Barlow, Code in Fira Mono. Die Ersatzschriften liegen in `static/`; die App lädt nichts aus dem Internet |
| Form | eckig, keine abgerundeten Karten; Pillen nur für Marken wie „empfohlen“ oder „wartet“ |
| Modus | nur hell |
| Bausteine | Kopf in Petrol mit Projekt und Fachbereich wie auf den Prüfseiten, nummerierte Abschnitte, „passt / ändern“ wie dort |
| Verboten | Farbverläufe, Emoji als Symbole, weitere Akzentfarben, Schatten außer dem einen Karten-Schatten der Tokens |

Farben und Schriften stehen ausschließlich in `bam_tokens.css`. Ein Test schlägt fehl, wenn ein anderes Stylesheet
oder eine Vorlage der App einen Farbwert oder eine Schriftfamilie direkt nennt.

### 9.2 Vorgehen beim Bau der Oberfläche

Baustufe 2 beginnt mit dem Skill `frontend-design:frontend-design`, mit den Tokens und den Prüfseiten als Vorgabe.
Reihenfolge:

1. Die Seite „Projekt“ als Muster bauen: Schrittleiste mit Prüfpunkten, aktueller Schritt, „Ihr nächster Schritt“.
2. Bildschirmfotos bei 1280 und 1920 Pixel Breite und in schmaler Ansicht zur Durchsicht vorlegen. Erst nach Ihrer
   Zustimmung folgen die übrigen Seiten nach demselben Muster.
3. Jede Seite hat genau eine hervorgehobene Handlung (der nächste Schritt). Fachbegriffe aus openBIS erscheinen nur,
   wo die Person danach fragt, wie in `AGENTS.md` für den Chat festgelegt.
4. Bedienbar mit der Tastatur, sichtbarer Fokus, Kontrast nach WCAG AA; die Tokens erfüllen das für Petrol auf Weiß und
   Weiß auf Petrol, Cyan wird nicht als Textfarbe auf Weiß verwendet (dafür `--accent-strong`).

### 9.3 Seiten

| Seite | Inhalt |
|---|---|
| Start | Projekte im Arbeitsordner mit Schritt und offenem Prüfpunkt; „Neues Projekt“ (Name, Titel DE/EN, Fachbereich; Rest aus dem Profil) |
| Projekt | Schrittleiste mit Prüfpunkten, der aktuelle Schritt, eine Zeile „Ihr nächster Schritt“ |
| Interview | Fragenformular je Runde, bisheriger Ablauf daneben |
| Prüfseite | die von `render_review.py` erzeugte Seite, eingebettet; „Freigeben“ und „Änderungen senden“ gehen an die App |
| openBIS | Anmeldung, Rollen, Lesen, Prüfen, Trockenlauf, Anlegen |
| KI verbinden | Anbieter prüfen, wählen, Hinweise; Probelauf; welches Modell je Stufe gilt |
| Fachbereich | Profil ansehen und bearbeiten, Vorprojekte, Bausteine, Abweichungen |

Die Seite „Projekt“ zeigt auch die Größe des Projekts und, während eine Aufgabe läuft, welche Stufe und welcher
Teillauf gerade arbeitet (z. B. „Struktur, Teil 2 von 4, Stufe schwer“).

Änderungen an bestehendem Code, beide ohne Wirkung auf Variante 2:

- `render_review.py` bekommt einen Schalter, der im eingebetteten Fall den Antworttext per `postMessage` an die
  umgebende Seite gibt, statt ihn nur zum Kopieren anzuzeigen. Ohne den Schalter bleibt die Seite wie heute.
- Der Token-Block zieht nach `tools/bam_tokens.css` um (Abschnitt 9.1). Die erzeugten Prüfseiten bleiben Zeichen für
  Zeichen gleich; das prüft ein Test gegen die heutigen Seiten des Testprojekts.

## 10. Fehler

| Fall | Verhalten |
|---|---|
| Anbieter nicht installiert, nicht angemeldet, Version zu alt | Meldung mit dem nächsten Handgriff, kein Lauf |
| Kontingent oder Kostengrenze erreicht, Zeit abgelaufen | Lauf endet, Zustand unverändert, Wiederholen oder Anbieter wechseln |
| Ergebnis besteht die Prüfer nach zwei Korrekturen nicht | Zustand unverändert; Meldung der Prüfer in einfacher Sprache, Protokoll verlinkt |
| openBIS nicht erreichbar oder Anmeldung scheitert | Hinweis auf VPN und Instanz aus dem Profil |
| GitHub nicht erreichbar | Weiter mit dem letzten Stand des Standards, dessen Alter wird angezeigt; Prüfpunkt D bleibt gesperrt (4.3) |
| Schreibrecht fehlt | vor dem Trockenlauf aus den Rollen erkannt, Hinweis wer zuständig ist |
| Absturz mitten in einer Aufgabe | Nichts ist übernommen; `.lock` wird beim nächsten Start nach Rückfrage entfernt |

Der Zustand rückt nur vor, nachdem Dateien geprüft und übernommen sind. Jede Aufgabe lässt sich deshalb gefahrlos
wiederholen.

## 11. Tests

- **Durchlauf ohne KI und ohne openBIS:** `providers/fake.py` spielt die Dateien des Testprojekts
  `tools/tests/fixtures/synthese` ab, `FakeOpenBIS` aus `tools/tests/test_openbis_bridge.py` ersetzt die Instanz. Der
  Test fährt alle acht Schritte mit `bam_app run` und prüft Zustand, Dateien und Prüfseiten.
- **Standard:** gegen ein lokales git-Repo als Stellvertreter für GitHub: neuer Commit wird geholt und der Katalog neu
  gebaut; unveränderter Commit baut nichts; Vergleich findet neue, entfernte und geänderte Elemente; eine Änderung, die
  das Projekt berührt, setzt Schritt 5 zurück, eine andere nicht; ohne Verbindung läuft es mit dem alten Stand weiter
  und Prüfpunkt D ist gesperrt.
- **Zustand:** Freigabe wird veraltet, wenn eine freigegebene Datei sich ändert; Änderungswunsch ist keine Freigabe;
  Übernahme eines Projekts aus Variante 2.
- **Aufgabenpakete:** Korrekturrunde bei Prüffehler, Abbruch nach zwei Runden, keine Übernahme bei Fehler, unerlaubte
  Dateinamen in `out/` werden verworfen.
- **Aufwand nach Komplexität:** Einstufung aus gezählten Merkmalen (klein, mittel, groß an den Grenzwerten);
  Stufe je Aufgabe und Größe; Zerlegung startet die erwarteten Teilläufe in der richtigen Reihenfolge; ein „Fehler“ der
  Gegenprüfung löst genau einen Korrekturlauf aus, ein „Hinweis“ keinen; Überschreiben der Modelle aus dem Profil.
- **Gestaltung:** kein Farbwert und keine Schriftfamilie außerhalb von `bam_tokens.css`; Prüfseiten nach dem Umzug der
  Tokens unverändert; keine Adresse außerhalb von `127.0.0.1` in Vorlagen und Stylesheets.
- **Dateiwerkzeuge:** Pfade außerhalb des Arbeitsordners (`..`, absolute Pfade, Verknüpfungen) werden abgelehnt.
- **CLI-Adapter:** gegen ein Stellvertreter-Programm, das Aufrufzeile und Umgebung aufzeichnet: richtige Schalter,
  `OPENBIS_TOKEN` und API-Schlüssel entfernt, Fehlerarten aus Exit-Code und Ausgabe.
- **Profil:** Vorprojekte finden, Bausteine berechnen, verbindliche Anbieterliste, Abweichung wird festgehalten.
- **Oberfläche:** Rauchtest der Routen mit dem FastAPI-Testclient; Sitzungs-Token wird verlangt.
- Die bestehenden Tests (`python -m pytest tools/tests -q`) bleiben grün.

Von Hand, je Anbieter: der Probelauf auf der Seite „KI verbinden“ (Baustufe 4 macht daraus eine Referenzaufgabe mit
Bewertung).

## 12. Vor dem Bau am Rechner zu prüfen

Diese Punkte sind aus der Dokumentation nicht sicher belegt und werden als erste Aufgaben des jeweiligen Adapters mit
einem kleinen Versuch geklärt:

1. Form der JSON-Ausgabe von `claude -p --output-format json` (Felder für Fehler und Kosten) und die Exit-Codes von
   `claude auth status`.
2. Form von `vibe --output json` und von `export.json`; ob `--output-dir` für Kosten und Abbruchgrund reicht.
3. Schalter der installierten Vibe-Version: Auf dem Entwicklungsrechner läuft 2.26.1, dokumentiert ist 3.x.
4. Ob die Claude-CLI ohne Projekt- und Nutzererweiterungen (Hooks, Plugins, MCP) startbar ist, ohne die Abo-Anmeldung zu
   verlieren (`--bare` liest sie nicht).
5. Abfrage der eigenen Rollen über die V3-API mit normalen Benutzerrechten auf der Hauptinstanz.
6. Die genauen Modellkennungen je Stufe: beim Verbinden über die Modellliste des Anbieters prüfen. Sicher belegt sind
   die vier Claude-Kennungen und `mistral-large-4-0`; die Kennung von Mistral Small 4 und der Schalter für den
   Denkaufwand bei Mistral sind es nicht.

## 13. Baustufen

| Stufe | Inhalt | Fertig, wenn |
|---|---|---|
| 1 Kern | `workspace`, `state`, `steps`, `standard` (4.3), `tasks` mit Stufen, Einstufung, Zerlegung und Gegenprüfung (5.1), `validators`, `backend`, `providers` (alle vier plus `fake`), `profile` (nur lesen), `openbis` (lesen, prüfen, Trockenlauf, anlegen), Befehl `run` | der Durchlauf-Test für ein kleines und ein großes Testprojekt grün ist und eine Aufgabe mit mindestens einem echten Anbieter läuft |
| 2 Oberfläche | `tools/bam_tokens.css`, Musterseite „Projekt“ mit dem Skill `frontend-design` und Ihrer Zustimmung, danach alle Seiten außer „Fachbereich“, `start_app.bat`, Schalter in `render_review.py` | ein neues Projekt sich nur mit Maus und Tastatur bis Prüfpunkt B führen lässt und die Gestaltungstests grün sind |
| 3 Fachbereich | Profil bearbeiten, Vorprojekte übernehmen, Bausteine, Abweichungen | ein zweites Projekt die Struktur des ersten angeboten bekommt und übernimmt |
| 4 Test und Vergleich | Testinstanz-Modus, Referenzaufgabe je Anbieter | zwei Anbieter dieselbe Referenzaufgabe bestehen |

Jede Baustufe bekommt einen eigenen Umsetzungsplan; zuerst Stufe 1. Gebaut wird auf einem neuen Zweig
`app-variante-3`, abgezweigt von `standard-startprompt`.

## 14. Abhängigkeiten

Python ≥ 3.11. `fastapi`, `uvicorn`, `jinja2`, `pyyaml`, `jsonschema`, `keyring`, `pybis==1.37.4`, `anthropic`,
`openai`, dazu einmalig `bam-masterdata` (bringt die Pakete mit, die der Standard braucht, und das Programm
`bam_masterdata` für den `checker`). Den Stand selbst hält die App als Klon frisch und lädt ihn von dort, ohne ihn zu
installieren (Abschnitt 4.3). Dafür braucht der Rechner git und Zugriff auf `github.com`; `pypi.org` nur bei der
Einrichtung.

## 15. Nachtrag vom 2026-11-26: Alles über die Oberfläche, Einrichtung ohne Konsole

Auftrag: Die App soll auch für Personen bedienbar sein, die keine Konsole benutzen wollen. Baustufe 2 wird deshalb in
einem Zug gebaut (alle Seiten außer „Fachbereich“), und drei Dinge kommen dazu. Wo dieser Abschnitt einem früheren
widerspricht, gilt dieser.

### 15.1 Start ohne Konsole

- `start_app.bat` verkleinert ihr Konsolenfenster sofort und startet `app/launcher.pyw` mit dem Python des Rechners
  (nur Standardbibliothek, Fenster mit tkinter). Das Fenster zeigt beim ersten Mal den Fortschritt der Einrichtung
  (`.venv` anlegen, Pakete installieren), danach nur kurz „wird gestartet“. Fehler stehen als Satz im Fenster, mit
  aufklappbaren Einzelheiten.
- Der Starter startet den Server ohne Konsolenfenster (`pythonw -m bam_app serve`), wartet, bis er bereit ist, öffnet
  den Standardbrowser und schließt sich. Läuft schon ein Server dieser Person, wird nur der Browser geöffnet.
- Die bisherige Startdatei mit Menü bleibt als `start_konsole.bat`.
- Die Seite „Fertig“ der Einrichtung bietet an, eine Verknüpfung auf dem Desktop anzulegen (startet verkleinert).

### 15.2 Einrichtung als geführte Seiten

Drei Schritte, jederzeit wieder erreichbar: (1) Arbeitsordner wählen (Vorschlag
`%USERPROFILE%\BAM_DataStore_Arbeitsordner`, Auswahl über den Ordnerdialog des Betriebssystems), (2) KI verbinden,
(3) Fertig. Der Arbeitsordner steht danach in `~/.bam_app/config.toml` (`workspace`).

### 15.3 KI verbinden: Schlüssel über die Oberfläche

Abschnitt 6.3 sagte, Anmelden geschehe im Terminal. Neu:

- **API-Schlüssel** werden in der Oberfläche eingegeben und im Schlüsselspeicher des Betriebssystems abgelegt
  (`keyring`, Dienst `bam_app`). Die App zeigt einen gespeicherten Schlüssel nie wieder an, nur „gespeichert“, und
  kann ihn löschen. Er steht in keiner Datei, keinem Protokoll, keiner Adresse und keiner Fehlermeldung.
- **Vorlagen für `api_openai`:** „Requesty“ (`https://router.eu.requesty.ai/v1`, wahlweise
  `https://router.requesty.ai/v1`; Schlüsselname `REQUESTY_API_KEY`), „Mistral“ (`https://api.mistral.ai/v1`,
  `MISTRAL_API_KEY`) und „Eigener Endpunkt“. Eine Vorlage zu wählen schreibt den Abschnitt `[api_openai]` der
  persönlichen Einstellungen; die Schlüssel der anderen Vorlagen bleiben im Schlüsselspeicher. Die Regeln des
  Fachbereichs (Abschnitt 7) gelten unverändert: Bei verbindlicher Liste zeigt die Seite, was der Fachbereich erlaubt,
  und bietet anderes nicht an.
- **Modelle je Stufe** für einen API-Anbieter wählt die Person aus der Modellliste des Endpunkts
  (`[api_openai.models]` in den persönlichen Einstellungen: `leicht`, `mittel`, `schwer`). Das Profil des Fachbereichs
  geht vor. Hat ein Modell keinen Preis in der Tabelle und nennt der Endpunkt die Kosten einer Anfrage selbst
  (Requesty: `usage.cost`), rechnet die Grenze mit dieser Angabe; ausgewiesen wird sie als Angabe des Anbieters.
- **Prüfen:** „Verbinden und prüfen“ fragt die Modellliste ab (kostet nichts). „Probelauf“ lässt die kleine
  Probeaufgabe laufen und sagt vorher, dass sie wenige Cent kostet.
- **Mistral Vibe:** Die Seite zeigt, ob das Programm gefunden wurde und in welcher Fassung. Ob die Anmeldung gilt,
  zeigt nur der Probelauf. Wer keinen Schlüssel in Vibe hinterlegt hat, kann ihn in der Oberfläche eingeben
  (Schlüsselspeicher, Name `VIBE_MISTRAL_API_KEY`); die App gibt ihn dem Programm nur für den jeweiligen Lauf als
  `MISTRAL_API_KEY` mit und fasst Vibes eigene Konfiguration nicht an. Installieren kann die App Vibe nicht; die Seite
  nennt die Schritte.
- **Claude Code:** Die Anmeldung bleibt Sache des Programms (`claude auth login`); die Seite bietet einen Knopf, der
  dafür ein Fenster öffnet, und sagt das vorher.
- Der Hinweis zu den CLIs (Arbeitsordner-Grenze ungeprüft, nicht für vertrauliche Inhalte) und der Hinweis vor dem
  ersten Lauf (Abschnitt 6.3) erscheinen in der Oberfläche an denselben Stellen wie in der Konsole.

### 15.4 Server und Arbeitsprozess

- Der Server (FastAPI) führt selbst keinen Schritt des Ablaufs aus. Für ein geöffnetes Projekt startet er einen
  **Arbeitsprozess** (`python -m bam_app.web.worker`), der die Projektsperre hält und denselben Ablauf fährt wie
  `cli.loop`: Jeder Halt geht als eine JSON-Zeile an den Server, jede Antwort der Person als eine JSON-Zeile zurück.
  So bleiben Arbeitsverzeichnis und Umgebung des Servers unberührt, und ein Lauf lässt sich abbrechen (der ganze
  Prozessbaum endet).
- Zugangsdaten für openBIS gehen vom Formular über den Server direkt in die Eingabe des Arbeitsprozesses und bleiben
  dort im Speicher; der Server hält sie nicht.
- **Schutz des lokalen Servers:** nur `127.0.0.1`, zufälliger Port; ein einmaliges Start-Token in der ersten Adresse
  wird gegen ein Cookie getauscht (`HttpOnly`, `SameSite=Strict`); jede Anfrage prüft den `Host`-Kopf, jede ändernde
  Anfrage zusätzlich `Origin` und ein Formular-Token; strenge `Content-Security-Policy` ohne eingebettete Skripte,
  nichts wird aus dem Internet geladen; Antworten mit Geheimnisbezug sind nicht zwischenspeicherbar. Die erzeugten
  Prüfseiten enthalten Inhalte, die ein Modell beeinflusst hat: Sie laufen in einem abgeschotteten Rahmen
  (`sandbox`, ohne gleichen Ursprung) und sprechen nur über `postMessage` mit der App.
- Der Server endet, wenn die Person „Beenden“ wählt oder wenn länger kein Fenster offen ist und kein Lauf arbeitet.

Was die Gegenprüfungen daran geändert haben (maßgeblich sind das Repository und
`docs/superpowers/notes/web-routen.md`):

- **Zufälliger Pfad.** Cookies gelten je Host, nicht je Port: Ein anderes Programm auf `127.0.0.1` hätte das
  Sitzungs-Cookie bekommen können. Alle Seiten liegen deshalb unter `/s/<zufällig>/`, bei jedem Start neu gewählt, und
  das Cookie gilt nur für diesen Pfad. Am Stamm offen sind nur `/enter`, `/launch`, `/static/` und `/r/`.
- **Herkunft.** Unter `Referrer-Policy: no-referrer` sendet ein Browser bei einem abgeschickten Formular
  `Origin: null`. Angenommen wird das nur zusammen mit `Sec-Fetch-Site: same-origin`; eigener Host ist allein
  `127.0.0.1:<Port>`.
- **Prüfseiten** liegen nie unter dem Sitzungspfad, sondern unter `/r/<Einmal-Token>` (15 Minuten, nur solange ihr
  Prüfpunkt offen ist), immer mit der Abschottung im Antwortkopf. Eine Nachricht aus dem Rahmen füllt nur einen
  Vorschlag; ins Antwortfeld kommt er durch einen Knopf der App. **Eine Freigabe braucht das Häkchen „Ich gebe
  Prüfpunkt X frei“ auf der Seite der App.**
- **Antworten gehören zu ihrer Frage.** Jeder Halt und jede Rückfrage trägt eine laufende Nummer, die je Lauf an
  zufälliger Stelle beginnt; die Bestätigung zum Anlegen nennt ihren Plan. Abbrechen und „Größe anpassen“ gelten nur für
  den Stand, den die Seite zeigt.
- **Zweiter Start.** Starter und laufender Server weisen sich gegenseitig über den Schlüssel der Zustandsdatei aus
  (mit Einmalwert und Uhrzeit); der Schlüssel selbst wird nie gesendet.
- **Lebenszeit.** Ohne Lebenszeichen einer Seite endet der Server nach 12 Stunden (Browser legen Tabs schlafen), nie
  während ein Lauf arbeitet; die Seite sagt, wenn die App beendet ist.
- **Spuren für die Fehlersuche** im Ordner `~/.bam_app`: `server.log`, `start.log` (was der Server beim Start
  ausgibt), `setup.log` (Ausgabe der Einrichtung), `launcher.log`. Schlüsselwerte werden im Protokoll unkenntlich
  gemacht.
- **Schlüsselnamen** gehören zu ihrem Dienst (`REQUESTY_API_KEY` nur an Requesty, `MISTRAL_API_KEY` nur an Mistral,
  `BAM_APP_CUSTOM_API_KEY` für eigene Endpunkte), müssen auf `_API_KEY` enden, und aus der Umgebung liest die App nur
  ihre eigenen Namen; alles andere nur aus dem Schlüsselspeicher. Persönliche Modelle je Stufe gelten nur, wenn die
  Liste des Fachbereichs nicht verbindlich ist.
- **Vorführmodus** (`serve --replay … --offline`): abgespielte Ergebnisse statt eines KI-Anbieters, auf jeder Seite
  gekennzeichnet. openBIS bleibt dabei echt.

### 15.5 Was dieser Schritt nicht enthält

Seite „Fachbereich“ (Baustufe 3), englische Texte (die Seiten sind dafür vorbereitet, geliefert wird Deutsch),
Installation von Vibe durch die App.

Abhängigkeiten zusätzlich zu Abschnitt 14: `tomli-w` (Einstellungen schreiben), `httpx` nur für Tests.
