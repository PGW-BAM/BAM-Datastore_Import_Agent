# App-Kern 1c: Echte KI-Anbieter Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Vier austauschbare KI-Anbieter hinter der Schnittstelle aus Plan 1a: Claude-CLI, Mistral-Vibe-CLI, Anthropic-API und ein OpenAI-kompatibler Endpunkt (Mistral, interner Endpunkt), dazu Modellwahl nach Stufe und der Befehl `doctor`.

**Architecture:** Jeder Adapter bekommt einen `Task` (Arbeitsordner mit `in/`, `out/`, `AUFGABE.md`) und liefert ein `RunResult`. Die CLIs arbeiten selbst im Ordner und dürfen nur Dateiwerkzeuge benutzen. Die API-Adapter führen eine eigene Schleife mit vier Dateiwerkzeugen aus `file_tools.py`, die jeden Pfad auf den Arbeitsordner begrenzen. Kein Adapter sieht openBIS-Zugangsdaten.

**Tech Stack:** Python ≥ 3.11, `anthropic`, `openai`, optional `keyring`. Tests laufen ohne Netz, ohne Konten und ohne die SDKs: CLIs gegen ein Stellvertreter-Programm, APIs gegen gefälschte Clients.

Voraussetzung: Pläne 1a und 1b sind umgesetzt. Spezifikation: Abschnitte 5.1, 6 und 12.

## Gemessen am 2026-11-24 auf dem Entwicklungsrechner

Diese Befunde ersetzen die Annahmen aus Abschnitt 12 der Spezifikation. Der Code unten baut darauf.

| Was | Befund |
|---|---|
| `claude --version` | `2.1.197 (Claude Code)` |
| `claude auth status` | gibt JSON aus: `{"loggedIn": false, "authMethod": "none", "apiProvider": "firstParty"}`; Exit-Code 1, wenn nicht angemeldet |
| `claude -p --output-format json`, nicht angemeldet | Exit-Code 1; JSON mit `"is_error": true`, `"subtype": "success"`, `"result": "Not logged in · Please run /login"`, `"total_cost_usd": 0`. Fehler erkennt man also an `is_error`, nicht an `subtype` |
| Felder der Claude-Ausgabe | `type`, `subtype`, `is_error`, `result`, `num_turns`, `total_cost_usd`, `usage`, `permission_denials`, `terminal_reason`, `session_id` |
| Claude-Lauf mit Erfolg | **nicht gemessen**, weil die CLI nicht angemeldet ist (Task 8) |
| `vibe --version` | `vibe 2.26.1`; Schalter `--prompt-file`, `--output`, `--output-dir`, `--workdir`, `--trust`, `--agent`, `--enabled-tools`, `--disabled-tools`, `--max-turns`, `--max-price`, `--time-limit` vorhanden; kein `--model` |
| Vibe mit `--auto-approve` | Exit-Code 2: Der Agent `auto-approve` steht in der Konfiguration des Rechners unter `disabled_agents`. Die App benutzt ihn nie |
| Vibe mit `--agent accept-edits --enabled-tools read_file --enabled-tools write_file --trust` | Exit-Code 0, Datei geschrieben; ein Shell-Aufruf des Modells wurde abgelehnt („Tool execution denied by approval policy“) |
| `export.json` unter `--output-dir` | `outcome` (`finished`, `infrastructure_failure`), `stop_reason`, `error.message`, `cost_usd`, `usage`, `steps`, `exit_code`, `vibe_version`, `limits` |
| Kosten des Vibe-Probelaufs | 0,05 USD, 35 000 Eingabe-Token für eine Aufgabe mit einem Wort |
| Namen der Dateiwerkzeuge in Vibe | `read_file`, `write_file`, `edit`, `grep` (aus dem installierten Paket) |

## Dateien

| Datei | Aufgabe |
|---|---|
| `app/bam_app/providers/models.yaml`, `models.py` | Modell, Denkaufwand und Preis je Anbieter und Stufe |
| `app/bam_app/providers/file_tools.py` | vier Dateiwerkzeuge, begrenzt auf den Arbeitsordner |
| `app/bam_app/providers/claude_cli.py` | Adapter für `claude -p` |
| `app/bam_app/providers/vibe_cli.py` | Adapter für `vibe -p` |
| `app/bam_app/providers/api_anthropic.py` | Adapter für die Messages API |
| `app/bam_app/providers/api_openai.py` | Adapter für Chat Completions, `base_url` frei |
| `app/bam_app/settings.py` | Einstellungen der Person, API-Schlüssel |
| `app/bam_app/providers/registry.py` | Anbieter nach Kennung bauen, alle prüfen |
| `app/bam_app/__main__.py` (ändern) | `run --provider`, neuer Befehl `doctor` |
| `app/pyproject.toml` (ändern) | Paketdaten, Extras |
| `app/tests/test_models.py`, `test_file_tools.py`, `test_claude_cli.py`, `test_vibe_cli.py`, `test_api_anthropic.py`, `test_api_openai.py`, `test_registry.py` | Tests |

---

### Task 1: Modelle je Anbieter und Stufe

**Files:**
- Create: `app/bam_app/providers/models.yaml`, `app/bam_app/providers/models.py`
- Modify: `app/pyproject.toml`
- Test: `app/tests/test_models.py`

- [ ] **Step 1: Test schreiben**

```python
from bam_app.providers import models


def test_default_models_per_tier():
    table = models.load()
    assert models.model_for("api_anthropic", "leicht", table=table) == "claude-haiku-5-5"
    assert models.model_for("claude_cli", "mittel", table=table) == "claude-sonnet-5-5"
    assert models.model_for("api_anthropic", "schwer", table=table) == "claude-opus-5-5"
    assert models.model_for("api_openai", "schwer", table=table) == "mistral-large-4-0"
    assert models.model_for("vibe_cli", "schwer", table=table) is None      # Vibe uses its own configured model


def test_profile_overrides_one_tier_of_one_provider():
    table = models.load()
    overrides = {"api_anthropic": {"schwer": "claude-fable-5-2"}}
    assert models.model_for("api_anthropic", "schwer", overrides, table) == "claude-fable-5-2"
    assert models.model_for("api_anthropic", "mittel", overrides, table) == "claude-sonnet-5-5"
    assert models.model_for("claude_cli", "schwer", overrides, table) == "claude-opus-5-5"


def test_effort_and_cost():
    table = models.load()
    assert [models.effort(t, table) for t in ("leicht", "mittel", "schwer")] == ["low", "medium", "high"]
    assert models.cost("claude-opus-5-5", 1_000_000, 100_000, table) == 6.0
    assert models.cost("unbekanntes-modell", 1_000_000, 100_000, table) is None
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_models.py -q`
Expected: FAIL mit `ImportError: cannot import name 'models'`

- [ ] **Step 3: Implementieren**

`app/bam_app/providers/models.yaml`:

```yaml
# Model per provider family and tier (spec section 5.1). The division profile can override single entries
# under llm.models.<provider id>.<tier>. Check the ids against the provider's model list: python -m bam_app doctor

anthropic:                # api_anthropic and claude_cli
  leicht: claude-haiku-5-5
  mittel: claude-sonnet-5-5
  schwer: claude-opus-5-5

mistral:                  # api_openai (default base_url https://api.mistral.ai/v1)
  leicht: mistral-small-latest
  mittel: mistral-large-4-0
  schwer: mistral-large-4-0

vibe: {}                  # vibe_cli: the model configured in Vibe itself; an entry here is set as VIBE_ACTIVE_MODEL

effort:                   # api_anthropic: output_config.effort
  leicht: low
  mittel: medium
  schwer: high

prices:                   # USD per million tokens [input, output]; only used for the cost limit of API providers
  claude-haiku-5-5: [0.10, 0.50]
  claude-sonnet-5-5: [2.00, 10.00]
  claude-opus-5-5: [4.00, 20.00]
  claude-fable-5-2: [8.00, 40.00]
```

`app/bam_app/providers/models.py`:

```python
"""Which model a provider uses for a tier, how hard it thinks, and what a run cost."""

from __future__ import annotations

from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parent / "models.yaml"
FAMILY = {"api_anthropic": "anthropic", "claude_cli": "anthropic", "api_openai": "mistral", "vibe_cli": "vibe"}


def load(path: Path = FILE) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def model_for(provider_id: str, tier: str, overrides: dict | None = None, table: dict | None = None) -> str | None:
    """overrides: llm.models of the division profile, {provider id: {tier: model}}."""
    table = table or load()
    override = ((overrides or {}).get(provider_id) or {}).get(tier)
    return override or (table.get(FAMILY[provider_id]) or {}).get(tier)


def effort(tier: str, table: dict | None = None) -> str:
    return (table or load())["effort"][tier]


def cost(model: str, input_tokens: int, output_tokens: int, table: dict | None = None) -> float | None:
    """USD, or None when the price of the model is not known (then only turns and time limit a run)."""
    price = ((table or load()).get("prices") or {}).get(model)
    if not price:
        return None
    return round(input_tokens / 1e6 * price[0] + output_tokens / 1e6 * price[1], 4)
```

In `app/pyproject.toml` die Paketdaten und Extras ersetzen:

```toml
[project.optional-dependencies]
openbis = ["pybis==1.37.4"]
standard = ["bam-masterdata"]
anthropic = ["anthropic>=1.0"]
openai = ["openai>=1.40"]
keys = ["keyring>=24"]
dev = ["pytest>=8"]

[tool.setuptools.package-data]
bam_app = ["prompts/*.md", "providers/*.yaml"]
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_models.py -q`
Expected: `3 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/models.yaml app/bam_app/providers/models.py app/pyproject.toml app/tests/test_models.py
git commit -m "app: models, effort and prices per provider and tier"
```

---

### Task 2: `file_tools.py`, Dateiwerkzeuge für die API-Adapter

**Files:**
- Create: `app/bam_app/providers/file_tools.py`
- Test: `app/tests/test_file_tools.py`

- [ ] **Step 1: Test schreiben**

```python
import os

import pytest

from bam_app.providers import file_tools
from bam_app.providers.base import Task


@pytest.fixture
def task(tmp_path):
    work = tmp_path / "work"
    (work / "in" / "sub").mkdir(parents=True)
    (work / "out").mkdir()
    (work / "AUFGABE.md").write_text("# Aufgabe: prd\n\nSchreiben Sie out/prd.md.\n", encoding="utf-8")
    (work / "in" / "prd.md").write_text("\n".join(f"Zeile {i}" for i in range(1, 1001)) + "\n", encoding="utf-8")
    (work / "in" / "sub" / "catalog.json").write_text('{\n "code": "SAMPLE.BATCH",\n "x": 1\n}\n', encoding="utf-8")
    (tmp_path / "geheim.txt").write_text("nicht lesen", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md", "sub/ablauf.md"),
                tier="mittel", max_turns=30, max_cost=2.0, time_limit=900)


def run(task, name, **args):
    return file_tools.execute(task, name, args)


def test_list_read_search(task):
    text, err = run(task, "liste")
    assert not err and "in/prd.md (1000 Zeilen)" in text and "in/sub/catalog.json (4 Zeilen)" in text and "AUFGABE.md" in text
    text, err = run(task, "lies", pfad="in/prd.md", ab=998)
    assert not err and text.splitlines()[:3] == ["998: Zeile 998", "999: Zeile 999", "1000: Zeile 1000"]
    text, err = run(task, "lies", pfad="in/prd.md")
    assert "400: Zeile 400" in text and "401: Zeile 401" not in text and "Zeilen 1 bis 400 von 1000" in text
    text, err = run(task, "suche", muster=r"SAMPLE\.\w+")
    assert not err and text.startswith('in/sub/catalog.json:2:  "code": "SAMPLE.BATCH",')
    text, err = run(task, "suche", muster="gibt es nicht")
    assert not err and text == "Keine Treffer."


def test_write_only_the_named_files_under_out(task):
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="# PRD\n")
    assert not err and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n"
    assert not run(task, "schreibe", pfad="out/sub/ablauf.md", inhalt="x")[1]
    for bad in ("out/anderes.md", "prd.md", "in/prd.md", "AUFGABE.md"):
        text, err = run(task, "schreibe", pfad=bad, inhalt="x")
        assert err and "Erlaubt sind nur: out/prd.md, out/sub/ablauf.md" in text, bad
    assert (task.inp / "prd.md").read_text(encoding="utf-8").startswith("Zeile 1")


@pytest.mark.parametrize("bad", ["../geheim.txt", "in/../../geheim.txt", "/etc/passwd", "C:/Windows/win.ini", "\\\\server\\share\\x", ""])
def test_nothing_outside_the_work_folder(task, bad):
    for name in ("lies", "suche"):
        args = {"pfad": bad, "muster": "x"} if name == "suche" else {"pfad": bad}
        text, err = file_tools.execute(task, name, args)
        assert err and "nicht lesen" not in text, (name, bad)
    assert file_tools.execute(task, "schreibe", {"pfad": bad, "inhalt": "x"})[1]


def test_link_out_of_the_folder_is_refused(task, tmp_path):
    link = task.inp / "link.txt"
    try:
        os.symlink(tmp_path / "geheim.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not permitted on this machine")
    text, err = run(task, "lies", pfad="in/link.txt")
    assert err and "nicht lesen" not in text


def test_bad_calls_come_back_as_errors_not_exceptions(task):
    assert run(task, "lies")[1]                                   # required argument missing
    assert run(task, "lies", pfad="in/prd.md", ab="eins")[1]      # wrong type
    assert run(task, "lies", pfad="in/fehlt.md")[1]
    assert run(task, "suche", muster="(")[1]                      # not a regular expression
    assert run(task, "loesche", pfad="in/prd.md")[1]              # no such tool
    assert run(task, "schreibe", pfad="out/prd.md", inhalt="x", extra=1)[1]


def test_schemas_and_kickoff(task):
    assert [s["name"] for s in file_tools.SCHEMAS] == ["liste", "lies", "suche", "schreibe"]
    assert all(s["parameters"]["additionalProperties"] is False for s in file_tools.SCHEMAS)
    assert "Schreiben Sie out/prd.md." in file_tools.kickoff(task) and "Dateiwerkzeug" in file_tools.SYSTEM
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_file_tools.py -q`
Expected: FAIL mit `ImportError: cannot import name 'file_tools'`

- [ ] **Step 3: Implementieren**

```python
"""Four file tools for API providers. Every path is confined to the work folder of the task.

CLI providers bring their own file tools; an API model gets these. The model can read in/ and AUFGABE.md,
search them, and write the files the task names under out/. Nothing else, no shell, no network.
"""

from __future__ import annotations

import re
from pathlib import Path

import jsonschema

from .base import Task

READ_LINES = 400       # default and maximum per call
LINE_CHARS = 2000
MAX_HITS = 100

SYSTEM = ("Sie bearbeiten eine klar umrissene Aufgabe in einem Arbeitsordner. Sie haben vier Dateiwerkzeuge: liste, lies, "
          "suche, schreibe. Lesen dürfen Sie alles im Ordner, schreiben nur die in der Aufgabe genannten Dateien unter out/. "
          "Große Dateien durchsuchen Sie mit suche und lesen dann gezielt Ausschnitte. Sie können keine Befehle ausführen und "
          "nicht ins Netz. Wenn alle verlangten Dateien geschrieben sind, antworten Sie mit einem Satz und rufen kein "
          "Dateiwerkzeug mehr auf.")


def _schema(properties: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


SCHEMAS = [
    {"name": "liste", "description": "Alle Dateien im Arbeitsordner mit ihrer Zeilenzahl.", "parameters": _schema({}, [])},
    {"name": "lies", "description": f"Zeilen einer Datei mit Zeilennummern, höchstens {READ_LINES} je Aufruf.",
     "parameters": _schema({"pfad": {"type": "string", "description": "z. B. in/prd.md"},
                            "ab": {"type": "integer", "minimum": 1, "description": "erste Zeile, Standard 1"},
                            "zeilen": {"type": "integer", "minimum": 1, "maximum": READ_LINES}}, ["pfad"])},
    {"name": "suche", "description": f"Regulären Ausdruck in einer Datei oder einem Ordner suchen, höchstens {MAX_HITS} Treffer.",
     "parameters": _schema({"muster": {"type": "string"},
                            "pfad": {"type": "string", "description": "Datei oder Ordner, Standard: in"}}, ["muster"])},
    {"name": "schreibe", "description": "Eine der verlangten Dateien unter out/ vollständig schreiben (überschreibt).",
     "parameters": _schema({"pfad": {"type": "string", "description": "z. B. out/prd.md"},
                            "inhalt": {"type": "string"}}, ["pfad", "inhalt"])},
]
_BY_NAME = {s["name"]: s for s in SCHEMAS}


class ToolError(Exception):
    pass


def kickoff(task: Task) -> str:
    """First user message: the instruction itself, so the model need not fetch it."""
    return task.instructions.read_text(encoding="utf-8")


def _inside(task: Task, rel: str) -> Path:
    if not rel or rel.startswith(("/", "\\")) or ":" in rel or Path(rel).is_absolute():
        raise ToolError(f"Pfad „{rel}“: nur Pfade im Arbeitsordner, z. B. in/prd.md")
    root = task.workdir.resolve()
    path = (root / rel).resolve()          # resolve() also follows links, so a link out of the folder is caught
    if path != root and root not in path.parents:
        raise ToolError(f"Pfad „{rel}“ liegt außerhalb des Arbeitsordners.")
    return path


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _liste(task: Task) -> str:
    root = task.workdir.resolve()
    rows = [f"{p.relative_to(root).as_posix()} ({len(_lines(p))} Zeilen)" for p in _files(root)]
    return "\n".join(rows) or "Der Ordner ist leer."


def _lies(task: Task, pfad: str, ab: int = 1, zeilen: int = READ_LINES) -> str:
    path = _inside(task, pfad)
    if not path.is_file():
        raise ToolError(f"Datei „{pfad}“ gibt es nicht. Vorhandene Dateien zeigt das Werkzeug liste.")
    lines = _lines(path)
    end = min(ab - 1 + min(zeilen, READ_LINES), len(lines))
    body = [f"{i}: {lines[i - 1][:LINE_CHARS]}" for i in range(ab, end + 1)]
    return "\n".join(body + [f"(Zeilen {ab} bis {end} von {len(lines)})"])


def _suche(task: Task, muster: str, pfad: str = "in") -> str:
    try:
        rx = re.compile(muster)
    except re.error as e:
        raise ToolError(f"„{muster}“ ist kein gültiger regulärer Ausdruck: {e}") from None
    start, root = _inside(task, pfad), task.workdir.resolve()
    if not start.exists():
        raise ToolError(f"„{pfad}“ gibt es nicht.")
    hits = []
    for path in ([start] if start.is_file() else _files(start)):
        for n, line in enumerate(_lines(path), 1):
            if rx.search(line):
                hits.append(f"{path.relative_to(root).as_posix()}:{n}: {line[:LINE_CHARS]}")
                if len(hits) == MAX_HITS:
                    return "\n".join(hits + [f"(nur die ersten {MAX_HITS} Treffer; Muster enger fassen)"])
    return "\n".join(hits) or "Keine Treffer."


def _schreibe(task: Task, pfad: str, inhalt: str) -> str:
    allowed = [f"out/{w}" for w in task.writable]
    if pfad.replace("\\", "/") not in allowed:
        raise ToolError(f"„{pfad}“ darf nicht geschrieben werden. Erlaubt sind nur: {', '.join(allowed)}")
    path = _inside(task, pfad)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(inhalt, encoding="utf-8")
    return f"{pfad} geschrieben ({len(inhalt.splitlines())} Zeilen)."


_RUN = {"liste": _liste, "lies": _lies, "suche": _suche, "schreibe": _schreibe}


def execute(task: Task, name: str, args: dict) -> tuple[str, bool]:
    """Run one tool call. Returns (text for the model, is_error). Never raises: the model gets the reason."""
    if name not in _RUN:
        return f"Das Werkzeug „{name}“ gibt es nicht. Vorhanden: {', '.join(_RUN)}", True
    problems = sorted(e.message for e in jsonschema.Draft202012Validator(_BY_NAME[name]["parameters"]).iter_errors(args))
    if problems:      # also catches an input that was cut off while streaming
        return "Der Aufruf passt nicht zum Werkzeug: " + "; ".join(problems), True
    try:
        return _RUN[name](task, **args), False
    except ToolError as e:
        return str(e), True
    except OSError as e:
        return f"Dateifehler: {e}", True
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_file_tools.py -q`
Expected: `11 passed` (auf Rechnern ohne Recht für symbolische Verknüpfungen `10 passed, 1 skipped`)

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/file_tools.py app/tests/test_file_tools.py
git commit -m "app: file tools for API providers, confined to the task folder"
```

---

### Nacharbeit zu Task 1 und 2 (nach Grenztests und Qualitätsprüfung)

Die Grenztests zu `file_tools.py` zeigten Lücken im Code von Task 2 (Auflisten und Suchen durch Verknüpfungen, Lesen
und Schreiben durch harte Links). Das Modul wurde ersetzt und nach der Qualitätsprüfung ergänzt (Commits `8ed785e`,
`3b0fa2c`), `models.py` gehärtet (`7f17024`). **Maßgeblich sind die Dateien im Repository, nicht die Codeblöcke oben.**

| Befund | Jetzt |
|---|---|
| `liste` und `suche` liefen durch Verknüpfungen, `lies` und `schreibe` durch harte Links | Ein Pfad wird zuerst an seinen Teilen beurteilt; kein Teil des Weges darf eine Verknüpfung sein; nur gewöhnliche Dateien ohne zweiten Namen; Schreiben ersetzt den Eintrag über eine Zwischendatei |
| Ein Suchmuster konnte den ganzen Prozess minutenlang anhalten | Die Suche läuft in einem eigenen Prozess und wird nach `SEARCH_SECONDS` beendet (kostet etwa eine halbe Sekunde je Aufruf) |
| Zeilen wurden ohne Hinweis bei 2000 Zeichen gekürzt; keine Obergrenze je Aufruf | Hinweis mit Fortsetzung (`spalte`), `MAX_RESULT_CHARS`, höchstens 500 Dateien in `liste` |
| Modellnamen aus dem Profil gingen ungeprüft in die Kommandozeile der CLI | `models.model_for` lässt nur zu, was wie ein Modellname aussieht; `load()` prüft die Tabelle; `cost` wirft nie |

Neue Schnittstelle: `lies` kennt das Argument `spalte`; `models.model_for`, `models.effort` und `models.load` werfen
`ValueError` mit deutschem Text (die Adapter müssen das in `probe()` und `run()` abfangen).

### Zusätze zu Task 3 bis 6 (gelten zusätzlich zu den Codeblöcken dort)

**Task 3 und 4 (CLI-Adapter):**
- Ein gemeinsamer Helfer `run_cli` in `providers/base.py` startet die CLI: Ausgabe in Dateien statt Pipes (sonst greift
  die Zeitgrenze unter Windows nicht, wenn ein Kindprozess die Pipe offen hält), beim Überschreiten der Zeit wird der
  ganze Prozessbaum beendet, die Eingabe kommt aus einer Datei oder ist geschlossen, und der Helfer wirft nie.
- `probe()` wirft nie (auch nicht bei einer Tabelle der Modelle, die nicht lädt, oder einer CLI, die hängt).
- Der Bericht von Vibe (`vibe/export.json`) liegt in einem Ordner, in den das Modell schreiben kann. Kosten und Ergebnis
  daraus sind eine Angabe, keine Tatsache; über Erfolg entscheidet die Prüfung der App.
- Von Hand zu klären (Task 8): Darf das Lese-Werkzeug der Claude-CLI Dateien außerhalb des Arbeitsordners lesen? Wenn
  ja, kann ein Modell beliebige Dateien des Rechners an den Anbieter senden; dann braucht der Aufruf eine Einstellung,
  die das Lesen auf den Arbeitsordner begrenzt, oder der Anbieter bleibt für vertrauliche Arbeit gesperrt.

**Task 5 und 6 (API-Adapter):**
- Kosten mit Zwischenspeicher: `usage.input_tokens` enthält die Token aus `cache_creation_input_tokens` und
  `cache_read_input_tokens` nicht. Alle drei zählen als Eingabe (zum vollen Preis: lieber zu hoch als zu niedrig,
  sonst greift die Kostengrenze nicht). Gerechnet wird mit dem Modell, das geantwortet hat (`response.model`).
- Angaben des Servers können fehlen oder eine andere Form haben: Token-Zahlen, die `None` sind, zählen als 0; die
  Eingabe eines Werkzeugaufrufs wird unverändert an `file_tools.execute` gereicht (das prüft sie), auch wenn sie kein
  Objekt ist; fürs Protokoll wird `pfad` nur gelesen, wenn die Eingabe ein Objekt ist.
- Der API-Schlüssel steht nie in einem Protokoll, einer Fehlermeldung oder `anbieter.json`.

---

### Task 3: Adapter `claude_cli.py`

**Files:**
- Create: `app/bam_app/providers/claude_cli.py`
- Modify: `app/bam_app/providers/base.py` (`write_log`)
- Test: `app/tests/test_claude_cli.py`, `app/tests/test_write_log.py`, `app/tests/stubs.py`

- [ ] **Step 0: `write_log` in `providers/base.py` (für alle Adapter)**

Der Anbieter hatte den Arbeitsordner für sich. Schreibt ein Adapter danach sein Protokoll unter einem festen Namen,
darf dort keine Verknüpfung liegen, durch die die App an eine andere Stelle schreibt (dieselbe Lücke hat die
Qualitätsprüfung in der Aufgabenmaschine gefunden). Alle Adapter schreiben ihr Protokoll deshalb über `write_log`.

`app/tests/test_write_log.py`:

```python
import os

import pytest

from bam_app.providers.base import Task, write_log


def make(tmp_path):
    work = tmp_path / "work"
    (work / "out").mkdir(parents=True)
    (work / "AUFGABE.md").write_text("x", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md",), tier="mittel",
                max_turns=30, max_cost=2.0, time_limit=60)


def test_writes_and_replaces(tmp_path):
    task = make(tmp_path)
    assert write_log(task, "eins").read_text(encoding="utf-8") == "eins"
    assert write_log(task, "zwei") == task.workdir / "anbieter.json"
    assert (task.workdir / "anbieter.json").read_text(encoding="utf-8") == "zwei"


def test_a_folder_under_the_name_is_replaced(tmp_path):
    task = make(tmp_path)
    (task.workdir / "anbieter.json" / "sub").mkdir(parents=True)
    assert write_log(task, "ok").read_text(encoding="utf-8") == "ok"


def test_hard_link_is_not_written_through(tmp_path):
    task = make(tmp_path)
    outside = tmp_path / "fremd.txt"
    outside.write_text("unberührt", encoding="utf-8")
    try:
        os.link(outside, task.workdir / "anbieter.json")
    except OSError:
        pytest.skip("hard links are not available here")
    write_log(task, "protokoll")
    assert outside.read_text(encoding="utf-8") == "unberührt"
    assert (task.workdir / "anbieter.json").read_text(encoding="utf-8") == "protokoll"


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions")
def test_junction_is_removed_not_followed(tmp_path):
    import _winapi

    task = make(tmp_path)
    outside = tmp_path / "fremd"
    outside.mkdir()
    (outside / "bleibt.txt").write_text("unberührt", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(task.workdir / "anbieter.json"))
    write_log(task, "protokoll")
    assert sorted(os.listdir(outside)) == ["bleibt.txt"]
    assert (task.workdir / "anbieter.json").is_file()
```

Run: `python -m pytest app/tests/test_write_log.py -q`
Expected: FAIL mit `ImportError: cannot import name 'write_log'`

In `app/bam_app/providers/base.py` die Importe `import os` und `import shutil` ergänzen und am Ende anfügen:

```python
def write_log(task: Task, text: str, name: str = "anbieter.json") -> Path:
    """Write an adapter's log into the work folder of the task.

    The provider process had the folder to itself. Whatever it left under the log's name is removed first, a link
    unfollowed, and the file is created anew: a link there must not make the app write somewhere else.
    """
    path = task.workdir / name
    if os.path.lexists(path):
        try:
            os.unlink(path)            # a file, a hard link, a symbolic link, a junction
        except OSError:
            shutil.rmtree(path)        # a real folder
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)
    return path
```

Run: `python -m pytest app/tests/test_write_log.py -q`
Expected: `4 passed` (unter Linux `3 passed, 1 skipped`)

- [ ] **Step 1: Stellvertreter-Programm und Test schreiben**

`app/tests/stubs.py`:

```python
"""Stand-ins for the claude and vibe executables: a small Python program that records how it was called
and behaves as scenario.json next to it says."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bam_app.providers.base import Task

STUB = r'''
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
sc = json.loads((here / "scenario.json").read_text(encoding="utf-8"))
args = sys.argv[1:]
if args[:1] == ["--version"]:
    print(sc.get("version", "2.1.197 (Claude Code)")); sys.exit(0)
if args[:2] == ["auth", "status"]:
    ok = sc.get("logged_in", True)
    print(json.dumps({"loggedIn": ok, "authMethod": "claude.ai" if ok else "none"})); sys.exit(0 if ok else 1)
(here / "record.json").write_text(json.dumps({
    "args": args, "cwd": os.getcwd(), "stdin": "" if sys.stdin.isatty() else sys.stdin.read(),
    "env": {k: os.environ.get(k) for k in sc.get("env_probe", [])}}), encoding="utf-8")
for rel, text in sc.get("write", {}).items():
    p = pathlib.Path(rel); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8")
if "--output-dir" in args and "export" in sc:
    d = pathlib.Path(args[args.index("--output-dir") + 1]); d.mkdir(parents=True, exist_ok=True)
    (d / "export.json").write_text(json.dumps(sc["export"]), encoding="utf-8")
time.sleep(sc.get("sleep", 0))
sys.stderr.write(sc.get("stderr", ""))
print(sc["stdout"] if "stdout" in sc else json.dumps(sc.get("result", {})))
sys.exit(sc.get("exit", 0))
'''


def make(tmp_path: Path, **scenario) -> tuple[list[str], Path]:
    """Returns (command, folder). folder/record.json shows how the stub was called."""
    folder = tmp_path / "stub"
    folder.mkdir(exist_ok=True)
    (folder / "stub.py").write_text(STUB, encoding="utf-8")
    (folder / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
    return [sys.executable, str(folder / "stub.py")], folder


def record(folder: Path) -> dict:
    return json.loads((folder / "record.json").read_text(encoding="utf-8"))


def task(tmp_path: Path, tier: str = "mittel", time_limit: int = 60, max_cost: float | None = 2.0) -> Task:
    work = tmp_path / "work"
    (work / "in").mkdir(parents=True, exist_ok=True)
    (work / "out").mkdir(exist_ok=True)
    (work / "AUFGABE.md").write_text("# Aufgabe: prd\n\nSchreiben Sie out/prd.md.\n", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md",), tier=tier,
                max_turns=30, max_cost=max_cost, time_limit=time_limit)
```

`app/tests/test_claude_cli.py`:

```python
import stubs

from bam_app.providers.base import ProviderError
from bam_app.providers.claude_cli import ClaudeCli

OK = {"type": "result", "subtype": "success", "is_error": False, "result": "fertig", "total_cost_usd": 0.02, "num_turns": 3}
ENV = ["OPENBIS_TOKEN", "ANTHROPIC_API_KEY", "PATH"]


def test_successful_run(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cmd, folder = stubs.make(tmp_path, result=OK, write={"out/prd.md": "# PRD\n"}, env_probe=ENV)
    task = stubs.task(tmp_path)
    r = ClaudeCli(command=cmd).run(task)
    assert r.ok and r.cost == 0.02 and (task.out / "prd.md").is_file() and r.log.is_file()
    rec = stubs.record(folder)
    a = rec["args"]
    assert a[0] == "-p" and a[a.index("--output-format") + 1] == "json"
    assert a[a.index("--tools") + 1] == "Read,Write,Edit,Glob,Grep"
    assert a[a.index("--permission-mode") + 1] == "acceptEdits"
    assert a[a.index("--max-turns") + 1] == "30" and a[a.index("--max-budget-usd") + 1] == "2.0"
    assert a[a.index("--model") + 1] == "claude-sonnet-5-5"
    assert "Bash" not in " ".join(a) and "bypassPermissions" not in a
    assert rec["cwd"].lower() == str(task.workdir).lower() and "AUFGABE.md" in rec["stdin"]
    assert rec["env"]["OPENBIS_TOKEN"] is None and rec["env"]["ANTHROPIC_API_KEY"] is None and rec["env"]["PATH"]


def test_with_an_api_key_account_the_key_is_passed_on(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cmd, folder = stubs.make(tmp_path, result=OK, env_probe=ENV)
    ClaudeCli(command=cmd, personal_account=False).run(stubs.task(tmp_path))
    env = stubs.record(folder)["env"]
    assert env["ANTHROPIC_API_KEY"] == "sk-test" and env["OPENBIS_TOKEN"] is None


def test_tier_and_profile_choose_the_model(tmp_path):
    cmd, folder = stubs.make(tmp_path, result=OK)
    ClaudeCli(command=cmd, overrides={"claude_cli": {"schwer": "claude-fable-5-2"}}).run(stubs.task(tmp_path, tier="schwer"))
    a = stubs.record(folder)["args"]
    assert a[a.index("--model") + 1] == "claude-fable-5-2"


def test_not_logged_in_as_measured(tmp_path):
    cmd, _ = stubs.make(tmp_path, exit=1, result={"type": "result", "subtype": "success", "is_error": True,
                                                  "result": "Not logged in · Please run /login", "total_cost_usd": 0})
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.NOT_LOGGED_IN and "claude auth login" in r.message


def test_limits_and_other_failures(tmp_path):
    for subtype in ("error_max_turns", "error_max_budget_usd"):
        cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": subtype, "is_error": True, "result": "", "total_cost_usd": 1.5})
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.error is ProviderError.LIMIT and r.cost == 1.5, subtype
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "error_during_execution", "is_error": True, "result": "kaputt"})
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "kaputt" in r.message
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="error: unknown option '--foo'", stderr="usage")
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "unknown option" in r.message


def test_time_limit(tmp_path):
    cmd, _ = stubs.make(tmp_path, result=OK, sleep=5)
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path, time_limit=1))
    assert not r.ok and r.error is ProviderError.TIMEOUT


def test_probe(tmp_path, monkeypatch):
    cmd, _ = stubs.make(tmp_path)
    p = ClaudeCli(command=cmd).probe()
    assert p.ready and p.state == "bereit" and p.version == "2.1.197"
    cmd, _ = stubs.make(tmp_path, logged_in=False)
    p = ClaudeCli(command=cmd).probe()
    assert not p.ready and p.state == "nicht angemeldet" and "claude auth login" in p.detail
    monkeypatch.setattr("bam_app.providers.claude_cli.shutil.which", lambda name: None)
    p = ClaudeCli().probe()
    assert not p.ready and p.state == "nicht installiert"
    assert ClaudeCli().run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_claude_cli.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.providers.claude_cli'`

- [ ] **Step 3: Implementieren**

```python
"""Provider: the person's own Claude Code CLI in headless mode (claude -p).

The CLI works in the task folder with file tools only: no shell, no network tools. The app never touches the
login; signing in is done by the person with `claude auth login`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Callable

from . import models
from .base import Probe, ProviderError, RunResult, Task, scrub_env, write_log

TOOLS = "Read,Write,Edit,Glob,Grep"
KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
PROMPT = ("Lies die Datei AUFGABE.md in diesem Ordner und erledige genau diese Aufgabe. Lies nur Dateien in diesem Ordner "
          "und schreibe nur die dort genannten Dateien unter out/. Antworte am Ende mit einem Satz.")
LIMIT_SUBTYPES = ("error_max_turns", "error_max_budget_usd")


class ClaudeCli:
    id = "claude_cli"

    def __init__(self, overrides: dict | None = None, personal_account: bool = True, command: list[str] | None = None,
                 isolate: bool = False):
        self.overrides = overrides
        self.personal_account = personal_account   # True: subscription login, API keys are kept away from the CLI
        self.command = command
        self.isolate = isolate                     # see plan 1c task 8: skip the person's own hooks, plugins, skills

    def _cmd(self) -> list[str] | None:
        if self.command:
            return self.command
        exe = shutil.which("claude")
        return [exe] if exe else None

    def _env(self) -> dict:
        return scrub_env(dict(os.environ), self.personal_account, KEY_VARS)

    def probe(self) -> Probe:
        cmd = self._cmd()
        if cmd is None:
            return Probe(False, "nicht installiert", "Claude Code installieren: https://claude.com/claude-code")
        out = subprocess.run(cmd + ["--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        version = (re.search(r"\d+\.\d+\.\d+", out.stdout) or [""])[0]
        st = subprocess.run(cmd + ["auth", "status"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=60, env=self._env())
        try:
            status = json.loads(st.stdout)
        except json.JSONDecodeError:
            status = {}
        if not status.get("loggedIn"):
            return Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login", version)
        return Probe(True, "bereit", f"angemeldet über {status.get('authMethod', 'unbekannt')}", version)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        cmd = self._cmd()
        if cmd is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Claude Code ist nicht installiert.")
        args = cmd + ["-p", "--output-format", "json", "--tools", TOOLS, "--permission-mode", "acceptEdits",
                      "--max-turns", str(task.max_turns), "--no-session-persistence",
                      "--model", models.model_for(self.id, task.tier, self.overrides)]
        if task.max_cost:
            args += ["--max-budget-usd", str(task.max_cost)]
        if self.isolate:
            args += ["--setting-sources", "project", "--disable-slash-commands"]
        try:
            proc = subprocess.run(args, input=PROMPT, cwd=task.workdir, env=self._env(), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=task.time_limit)
        except subprocess.TimeoutExpired:
            return RunResult(False, ProviderError.TIMEOUT, f"Claude hat die Zeitgrenze von {task.time_limit} Sekunden überschritten.")
        log = write_log(task, proc.stdout)
        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            head = (proc.stdout or proc.stderr).strip()[:400]
            return RunResult(False, ProviderError.OTHER, f"Claude hat keine auswertbare Antwort geliefert: {head}", log=log)
        cost, text = data.get("total_cost_usd"), str(data.get("result") or "")
        if proc.returncode == 0 and not data.get("is_error"):
            return RunResult(True, cost=cost, log=log)
        if "Not logged in" in text:
            return RunResult(False, ProviderError.NOT_LOGGED_IN, "Claude ist nicht angemeldet. Im Terminal: claude auth login", cost, log)
        if data.get("subtype") in LIMIT_SUBTYPES:
            return RunResult(False, ProviderError.LIMIT, "Claude hat die Grenze für Runden oder Kosten erreicht.", cost, log)
        return RunResult(False, ProviderError.OTHER, f"Claude meldet einen Fehler: {text[:400]}", cost, log)
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_claude_cli.py -q`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/claude_cli.py app/bam_app/providers/base.py app/tests/stubs.py app/tests/test_claude_cli.py app/tests/test_write_log.py
git commit -m "app: provider for the Claude Code CLI in headless mode"
```

---

### Task 4: Adapter `vibe_cli.py`

**Files:**
- Create: `app/bam_app/providers/vibe_cli.py`
- Test: `app/tests/test_vibe_cli.py`

- [ ] **Step 1: Test schreiben**

```python
import stubs

from bam_app.providers.base import ProviderError
from bam_app.providers.vibe_cli import VibeCli

DONE = {"outcome": "finished", "stop_reason": None, "error": None, "cost_usd": 0.05, "exit_code": 0, "vibe_version": "2.26.1"}
ENV = ["OPENBIS_TOKEN", "MISTRAL_API_KEY", "VIBE_ACTIVE_MODEL"]


def test_successful_run_as_measured(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("MISTRAL_API_KEY", "key")
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", write={"out/prd.md": "# PRD\n"}, env_probe=ENV,
                             version="vibe 2.26.1")
    task = stubs.task(tmp_path)
    r = VibeCli(command=cmd).run(task)
    assert r.ok and r.cost == 0.05 and (task.out / "prd.md").is_file() and r.log.name == "export.json"
    rec = stubs.record(folder)
    a = rec["args"]
    assert a[a.index("--prompt-file") + 1] == "AUFGABE.md" and a[a.index("--output") + 1] == "json"
    assert a[a.index("--agent") + 1] == "accept-edits" and "--trust" in a
    assert [a[i + 1] for i, x in enumerate(a) if x == "--enabled-tools"] == ["read_file", "write_file", "edit", "grep"]
    assert a[a.index("--workdir") + 1] == str(task.workdir)
    assert a[a.index("--max-turns") + 1] == "30" and a[a.index("--max-price") + 1] == "2.0" and a[a.index("--time-limit") + 1] == "60"
    assert "--auto-approve" not in a and "--yolo" not in a          # disabled on purpose on BAM machines
    assert rec["env"] == {"OPENBIS_TOKEN": None, "MISTRAL_API_KEY": None, "VIBE_ACTIVE_MODEL": None}


def test_model_from_the_profile_goes_in_as_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "key")
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", env_probe=ENV)
    VibeCli(command=cmd, personal_account=False, overrides={"vibe_cli": {"mittel": "large"}}).run(stubs.task(tmp_path))
    assert stubs.record(folder)["env"] == {"OPENBIS_TOKEN": None, "MISTRAL_API_KEY": "key", "VIBE_ACTIVE_MODEL": "large"}


def test_stopped_by_a_limit(tmp_path):
    for reason, error in (("max_price", ProviderError.LIMIT), ("max_turns", ProviderError.LIMIT), ("time_limit", ProviderError.TIMEOUT)):
        cmd, _ = stubs.make(tmp_path, exit=3, stdout="", export={"outcome": "stopped", "stop_reason": reason, "cost_usd": 0.3})
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is error and r.cost == 0.3, reason


def test_infrastructure_failure_as_measured(tmp_path):
    msg = "Agent 'auto-approve' is in 'disabled_agents' ['auto-approve']."
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="", stderr=f"Error: {msg}",
                        export={"outcome": "infrastructure_failure", "error": {"message": msg}, "cost_usd": None})
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "disabled_agents" in r.message


def test_missing_login_and_missing_export(tmp_path):
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="", export={"outcome": "infrastructure_failure",
                                                           "error": {"message": "401 Unauthorized: invalid API key"}})
    assert VibeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.NOT_LOGGED_IN
    cmd, _ = stubs.make(tmp_path, exit=1, stdout="", stderr="usage: vibe [-h]")
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "usage" in r.message


def test_outer_time_limit(tmp_path):
    cmd, _ = stubs.make(tmp_path, export=DONE, stdout="[]", sleep=40)
    r = VibeCli(command=cmd, grace=1).run(stubs.task(tmp_path, time_limit=1))
    assert r.error is ProviderError.TIMEOUT


def test_probe(tmp_path, monkeypatch):
    cmd, _ = stubs.make(tmp_path, version="vibe 2.26.1")
    p = VibeCli(command=cmd).probe()
    assert p.ready and p.version == "2.26.1" and "ersten Lauf" in p.detail
    cmd, _ = stubs.make(tmp_path, version="vibe 2.10.0")
    p = VibeCli(command=cmd).probe()
    assert not p.ready and p.state == "Version zu alt" and "2.26" in p.detail
    monkeypatch.setattr("bam_app.providers.vibe_cli.shutil.which", lambda name: None)
    assert VibeCli().probe().state == "nicht installiert"
    assert VibeCli().run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_vibe_cli.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.providers.vibe_cli'`

- [ ] **Step 3: Implementieren**

```python
"""Provider: the person's own Mistral Vibe CLI in programmatic mode.

Measured on 2026-11-24 with vibe 2.26.1: the built-in agent accept-edits writes files without asking and refuses
shell calls; --enabled-tools limits the model to the four file tools; export.json under --output-dir carries
outcome, stop reason, error and cost. The agent auto-approve is disabled on purpose on BAM machines and is never used.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Callable

from . import models
from .base import Probe, ProviderError, RunResult, Task, scrub_env, write_log

TOOLS = ("read_file", "write_file", "edit", "grep")
KEY_VARS = ("MISTRAL_API_KEY",)
MIN_VERSION = (2, 26)
LOGIN_WORDS = ("401", "unauthorized", "api key", "not logged in", "authentication")


class VibeCli:
    id = "vibe_cli"

    def __init__(self, overrides: dict | None = None, personal_account: bool = True, command: list[str] | None = None,
                 grace: int = 30):
        self.overrides = overrides
        self.personal_account = personal_account
        self.command = command
        self.grace = grace          # seconds on top of Vibe's own --time-limit before the app stops the process

    def _cmd(self) -> list[str] | None:
        if self.command:
            return self.command
        exe = shutil.which("vibe")
        return [exe] if exe else None

    def probe(self) -> Probe:
        cmd = self._cmd()
        if cmd is None:
            return Probe(False, "nicht installiert", "Mistral Vibe installieren: uv tool install mistral-vibe")
        out = subprocess.run(cmd + ["--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out.stdout)
        version = m.group(0) if m else ""
        if not m or (int(m.group(1)), int(m.group(2))) < MIN_VERSION:
            need = ".".join(map(str, MIN_VERSION))
            return Probe(False, "Version zu alt", f"Die App braucht Vibe ab {need}. Aktualisieren: vibe update", version)
        return Probe(True, "bereit", "Die Anmeldung zeigt sich erst beim ersten Lauf (vibe --setup richtet sie ein).", version)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        cmd = self._cmd()
        if cmd is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Mistral Vibe ist nicht installiert.")
        logdir = task.workdir / "vibe"
        shutil.rmtree(logdir, ignore_errors=True)    # never read the report of an earlier run
        args = cmd + ["--prompt-file", task.instructions.name, "--output", "json", "--workdir", str(task.workdir),
                      "--output-dir", str(logdir), "--agent", "accept-edits", "--trust",
                      "--max-turns", str(task.max_turns), "--time-limit", str(task.time_limit)]
        for tool in TOOLS:
            args += ["--enabled-tools", tool]
        if task.max_cost:
            args += ["--max-price", str(task.max_cost)]
        env = scrub_env(dict(os.environ), self.personal_account, KEY_VARS)
        env["PYTHONIOENCODING"] = "utf-8"
        model = models.model_for(self.id, task.tier, self.overrides)
        if model:
            env["VIBE_ACTIVE_MODEL"] = model
        try:
            proc = subprocess.run(args, cwd=task.workdir, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=task.time_limit + self.grace)
        except subprocess.TimeoutExpired:
            return RunResult(False, ProviderError.TIMEOUT, f"Vibe hat die Zeitgrenze von {task.time_limit} Sekunden überschritten.")
        write_log(task, proc.stdout)
        log = logdir / "export.json"
        try:
            export = json.loads(log.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            head = (proc.stderr or proc.stdout).strip()[:400]
            return RunResult(False, ProviderError.OTHER, f"Vibe hat ohne Bericht aufgehört (Exit-Code {proc.returncode}): {head}")
        cost = export.get("cost_usd")
        if proc.returncode == 0 and export.get("outcome") == "finished":
            return RunResult(True, cost=cost, log=log)
        reason = str(export.get("stop_reason") or "")
        message = str((export.get("error") or {}).get("message") or proc.stderr.strip())[:400]
        if proc.returncode == 3:
            kind = ProviderError.TIMEOUT if "time" in reason else ProviderError.LIMIT
            return RunResult(False, kind, f"Vibe hat eine Grenze erreicht ({reason or 'ohne Angabe'}).", cost, log)
        if any(w in message.lower() for w in LOGIN_WORDS):
            return RunResult(False, ProviderError.NOT_LOGGED_IN, "Vibe ist nicht angemeldet. Im Terminal: vibe --setup", cost, log)
        return RunResult(False, ProviderError.OTHER, f"Vibe meldet einen Fehler: {message}", cost, log)
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_vibe_cli.py -q`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/vibe_cli.py app/tests/test_vibe_cli.py
git commit -m "app: provider for the Mistral Vibe CLI in programmatic mode"
```

---

### Task 5: Adapter `api_anthropic.py`

Die Schleife ist von Hand geschrieben und nutzt nicht den Tool Runner des SDK: Die App muss je Runde Zeit, Kosten und Rundenzahl gegen die Grenzen der Aufgabe prüfen und denselben Ablauf wie der OpenAI-kompatible Adapter haben. Managed Agents kommen nicht in Frage, weil die Dateien lokal im Arbeitsordner liegen und dort bleiben sollen.

Festlegungen nach der aktuellen API:

- Antworten werden gestreamt (`client.messages.stream(...)` und `get_final_message()`), weil ein `schreibe`-Aufruf eine ganze Datei enthält. `max_tokens` ist 64000.
- Denken ist adaptiv (`thinking={"type": "adaptive"}`), die Tiefe steuert `output_config={"effort": …}` je Stufe. `budget_tokens`, `temperature` und erzwungene Werkzeugwahl werden nicht gesendet; die aktuellen Modelle lehnen sie ab.
- Die Werkzeuge tragen `eager_input_streaming: true`. Dafür prüft `file_tools.execute` jede Eingabe gegen ihr Schema, und bei `stop_reason` `max_tokens` oder `refusal` wird kein Werkzeug ausgeführt.
- Lehnt ein Modell aus Sicherheitsgründen ab, lässt die App die Anfrage serverseitig auf einem Ausweichmodell wiederholen (`fallbacks="default"`, Beta `server-side-fallback-2026-07-01`). Das gilt für Opus, Sonnet und Fable, nicht für Haiku, und nicht bei eigenem `base_url`.
- `cache_control={"type": "ephemeral"}` lässt die API den wachsenden Verlauf zwischenspeichern.

**Files:**
- Create: `app/bam_app/providers/api_anthropic.py`
- Test: `app/tests/test_api_anthropic.py`

- [ ] **Step 1: Test schreiben**

```python
from types import SimpleNamespace as NS

import pytest
import stubs

from bam_app.providers import api_anthropic
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.base import ProviderError


def use(name, args, uid="tu_1"):
    return NS(type="tool_use", id=uid, name=name, input=args)


def text(t="fertig"):
    return NS(type="text", text=t)


def reply(content, stop="end_turn", inp=1000, out=100):
    return NS(content=content, stop_reason=stop, usage=NS(input_tokens=inp, output_tokens=out), stop_details=None)


class Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response


class Client:
    """Fake anthropic.Anthropic: plays the given responses and records every request."""

    def __init__(self, *responses, known=True):
        self.responses, self.requests, self.known = list(responses), [], known
        self.messages = NS(stream=lambda **kw: self._next("plain", kw))
        self.beta = NS(messages=NS(stream=lambda **kw: self._next("beta", kw)))
        self.models = NS(retrieve=self._retrieve)

    def with_options(self, **kw):
        self.options = kw
        return self

    def _next(self, path, kw):
        self.requests.append({**kw, "path": path, "messages": list(kw["messages"])})
        return Stream(self.responses.pop(0))

    def _retrieve(self, model):
        if not self.known:
            raise api_anthropic.anthropic.NotFoundError("unknown")
        return NS(id=model)


@pytest.fixture(autouse=True)
def sdk(monkeypatch):
    """The adapter imports the anthropic package lazily. Tests put a stand-in with the error classes in its place."""

    class E(Exception):
        pass

    names = ("AuthenticationError", "PermissionDeniedError", "NotFoundError", "RateLimitError", "APITimeoutError",
             "APIConnectionError", "APIStatusError")
    fake = NS(**{n: type(n, (E,), {}) for n in names})
    monkeypatch.setattr(api_anthropic, "anthropic", fake)
    return fake


def test_tool_loop_writes_the_file(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([use("lies", {"pfad": "AUFGABE.md"})], "tool_use"),
                    reply([text("ich schreibe"), use("schreibe", {"pfad": "out/prd.md", "inhalt": "# PRD\n"}, "tu_2")], "tool_use"),
                    reply([text()]))
    r = ApiAnthropic(client=client).run(task)
    assert r.ok and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n" and r.log.is_file()
    assert r.cost == pytest.approx(3 * (1000 / 1e6 * 2.0 + 100 / 1e6 * 10.0))
    first = client.requests[0]
    assert first["model"] == "claude-sonnet-5-5" and first["max_tokens"] == 64000 and first["path"] == "beta"
    assert first["thinking"] == {"type": "adaptive"} and first["output_config"] == {"effort": "medium"}
    assert first["fallbacks"] == "default" and first["betas"] == ["server-side-fallback-2026-07-01"]
    assert first["cache_control"] == {"type": "ephemeral"} and "Dateiwerkzeug" in first["system"]
    assert [t["name"] for t in first["tools"]] == ["liste", "lies", "suche", "schreibe"]
    assert all(t["eager_input_streaming"] is True and "input_schema" in t for t in first["tools"])
    assert not {"temperature", "tool_choice"} & first.keys()
    assert first["messages"][0]["content"].startswith("# Aufgabe: prd")
    second = client.requests[1]["messages"]
    assert second[1]["role"] == "assistant" and second[2]["content"][0]["type"] == "tool_result"
    assert second[2]["content"][0]["tool_use_id"] == "tu_1" and "Schreiben Sie out/prd.md." in second[2]["content"][0]["content"]


def test_haiku_gets_no_fallback_and_low_effort(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path, tier="leicht"))
    first = client.requests[0]
    assert first["model"] == "claude-haiku-5-5" and first["path"] == "plain" and "fallbacks" not in first
    assert first["output_config"] == {"effort": "low"}


def test_a_refused_tool_call_goes_back_as_an_error(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([use("schreibe", {"pfad": "out/geheim.md", "inhalt": "x"}), use("lies", {"pfad": "../x"}, "tu_2")], "tool_use"),
                    reply([text()]))
    assert ApiAnthropic(client=client).run(task).ok
    results = client.requests[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"] and all(r["is_error"] for r in results)
    assert not (task.out / "geheim.md").exists()


def test_limits(tmp_path):
    endless = [reply([use("liste", {})], "tool_use") for _ in range(40)]
    r = ApiAnthropic(client=Client(*endless)).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "Runden" in r.message
    costly = [reply([use("liste", {})], "tool_use", inp=900_000, out=10_000) for _ in range(5)]
    r = ApiAnthropic(client=Client(*costly)).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and r.cost > 2.0
    r = ApiAnthropic(client=Client(reply([text()]))).run(stubs.task(tmp_path, time_limit=0))
    assert r.error is ProviderError.TIMEOUT


def test_cut_off_and_refused_answers_run_no_tools(tmp_path):
    task = stubs.task(tmp_path)
    cut = reply([use("schreibe", {"pfad": "out/prd.md", "inhalt": "halb"})], "max_tokens")
    r = ApiAnthropic(client=Client(cut)).run(task)
    assert r.error is ProviderError.LIMIT and not (task.out / "prd.md").exists()
    refused = reply([use("schreibe", {"pfad": "out/prd.md", "inhalt": "x"})], "refusal")
    r = ApiAnthropic(client=Client(refused)).run(task)
    assert r.error is ProviderError.OTHER and "abgelehnt" in r.message and not (task.out / "prd.md").exists()


def test_after_a_fallback_only_text_before_the_switch_is_sent_back(tmp_path):
    switch = NS(type="fallback")
    content = [NS(type="thinking", thinking=""), text("vorher"), use("liste", {}, "alt"), switch, use("liste", {}, "neu")]
    client = Client(reply(content, "tool_use"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok
    sent = client.requests[1]["messages"]
    assert [b.type for b in sent[1]["content"]] == ["text", "fallback", "tool_use"]
    assert [r["tool_use_id"] for r in sent[2]["content"]] == ["neu"]


def test_unreadable_tool_input_repeats_the_request(tmp_path):
    client = Client(ValueError("partial json"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok and len(client.requests) == 2
    assert client.requests[0]["messages"] == client.requests[1]["messages"]


def test_api_errors_become_plain_reasons(tmp_path, sdk):
    for exc, kind in ((sdk.AuthenticationError("x"), ProviderError.NOT_LOGGED_IN), (sdk.PermissionDeniedError("x"), ProviderError.NOT_LOGGED_IN),
                      (sdk.RateLimitError("x"), ProviderError.LIMIT), (sdk.APITimeoutError("x"), ProviderError.TIMEOUT),
                      (sdk.APIConnectionError("x"), ProviderError.OTHER), (sdk.APIStatusError("x"), ProviderError.OTHER)):
        assert ApiAnthropic(client=Client(exc)).run(stubs.task(tmp_path)).error is kind, type(exc).__name__


def test_custom_endpoint_gets_the_plain_request(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client, base_url="https://llm.intern.example").run(stubs.task(tmp_path))
    first = client.requests[0]
    assert first["path"] == "plain" and "fallbacks" not in first and "eager_input_streaming" not in first["tools"][0]


def test_probe(sdk):
    assert ApiAnthropic(client=Client()).probe().ready
    p = ApiAnthropic(client=Client(known=False)).probe()
    assert not p.ready and "claude-haiku-5-5" in p.detail
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_api_anthropic.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.providers.api_anthropic'`

- [ ] **Step 3: Implementieren**

```python
"""Provider: Anthropic Messages API with an own tool loop over the four file tools.

Hand-written loop instead of the SDK's tool runner: after every turn the app checks turns, cost and time against
the limits of the task, and the flow is the same as in the OpenAI-compatible provider.
"""

from __future__ import annotations

import json
import time
from typing import Callable

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, write_log

try:
    import anthropic
except ImportError:  # the package is only needed when this provider is used
    anthropic = None

MAX_TOKENS = 64000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_FALLBACK = ("claude-haiku",)     # no server-side fallback for these models


def _echo(content: list) -> list:
    """What goes back to the API as the assistant turn. After a mid-output fallback the blocks of the model that
    declined are dropped, except text: thinking and tool_use before the last fallback block are not replayed."""
    last = max((i for i, b in enumerate(content) if b.type == "fallback"), default=None)
    if last is None:
        return list(content)
    return [b for i, b in enumerate(content) if i >= last or b.type == "text"]


class ApiAnthropic:
    id = "api_anthropic"

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str | None = None):
        self.overrides, self.client, self.api_key, self.base_url = overrides, client, api_key, base_url
        self.table = models.load()

    def _client(self):
        if self.client is None:
            kw = {k: v for k, v in (("api_key", self.api_key), ("base_url", self.base_url)) if v}
            self.client = anthropic.Anthropic(**kw)   # without arguments: key or profile from the environment
        return self.client

    def probe(self) -> Probe:
        if anthropic is None:
            return Probe(False, "nicht installiert", "python -m pip install anthropic")
        missing = []
        try:
            for tier in ("leicht", "mittel", "schwer"):
                model = models.model_for(self.id, tier, self.overrides, self.table)
                try:
                    self._client().models.retrieve(model)
                except anthropic.NotFoundError:
                    missing.append(model)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            return Probe(False, "nicht angemeldet", "API-Schlüssel fehlt oder ist ungültig (ANTHROPIC_API_KEY).")
        except anthropic.APIConnectionError as e:
            return Probe(False, "nicht erreichbar", str(e))
        if missing:
            return Probe(False, "Modell unbekannt", "Diese Modelle kennt die API nicht: " + ", ".join(sorted(set(missing))))
        return Probe(True, "bereit")

    def _request(self, model: str, tier: str, messages: list, remaining: float):
        direct = self.base_url is None                      # a proxy may reject the newer fields
        tools = [{"name": s["name"], "description": s["description"], "input_schema": s["parameters"],
                  **({"eager_input_streaming": True} if direct else {})} for s in file_tools.SCHEMAS]
        kw = dict(model=model, max_tokens=MAX_TOKENS, system=file_tools.SYSTEM, tools=tools, messages=messages,
                  thinking={"type": "adaptive"}, output_config={"effort": models.effort(tier, self.table)},
                  cache_control={"type": "ephemeral"})
        client = self._client().with_options(timeout=remaining)
        if direct and not model.startswith(NO_FALLBACK):
            return client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kw)
        return client.messages.stream(**kw)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if anthropic is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Das Paket anthropic fehlt: python -m pip install anthropic")
        model = models.model_for(self.id, task.tier, self.overrides, self.table)
        messages: list = [{"role": "user", "content": file_tools.kickoff(task)}]
        deadline, tokens_in, tokens_out, calls_log = time.monotonic() + task.time_limit, 0, 0, []
        log = task.workdir / "anbieter.json"

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            cost = models.cost(model, tokens_in, tokens_out, self.table)
            write_log(task, json.dumps({"model": model, "input_tokens": tokens_in, "output_tokens": tokens_out,
                                       "cost_usd": cost, "calls": calls_log, "message": message}, ensure_ascii=False, indent=1))
            return RunResult(ok, error, message, cost, log)

        for _turn in range(task.max_turns):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return done(False, ProviderError.TIMEOUT, f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht.")
            try:
                with self._request(model, task.tier, messages, remaining) as stream:
                    response = stream.get_final_message()
            except ValueError:
                continue    # a tool input could not be parsed while streaming: ask again, the turn counts
            except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
                return done(False, ProviderError.NOT_LOGGED_IN, "Der API-Schlüssel fehlt oder ist ungültig.")
            except anthropic.RateLimitError:
                return done(False, ProviderError.LIMIT, "Das Kontingent oder die Anfragegrenze der API ist erreicht.")
            except anthropic.APITimeoutError:
                return done(False, ProviderError.TIMEOUT, "Die API hat nicht rechtzeitig geantwortet.")
            except anthropic.APIConnectionError as e:
                return done(False, ProviderError.OTHER, f"Keine Verbindung zur API: {e}")
            except anthropic.APIStatusError as e:
                return done(False, ProviderError.OTHER, f"Die API meldet einen Fehler: {e}")
            tokens_in += response.usage.input_tokens
            tokens_out += response.usage.output_tokens
            if response.stop_reason == "refusal":
                return done(False, ProviderError.OTHER, "Der Anbieter hat die Aufgabe aus Sicherheitsgründen abgelehnt.")
            content = _echo(response.content)
            calls = [b for b in content if b.type == "tool_use"]
            if response.stop_reason == "max_tokens" and calls:
                return done(False, ProviderError.LIMIT, "Die Antwort wurde abgeschnitten, bevor eine Datei fertig war.")
            if response.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": content})
                continue
            if not calls:
                return done(True)
            messages.append({"role": "assistant", "content": content})
            results = []
            for call in calls:
                text, is_error = file_tools.execute(task, call.name, call.input)
                calls_log.append({"tool": call.name, "pfad": (call.input or {}).get("pfad"), "fehler": is_error})
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": text,
                                **({"is_error": True} if is_error else {})})
            messages.append({"role": "user", "content": results})     # all results of a turn in one message
            cost = models.cost(model, tokens_in, tokens_out, self.table)
            if task.max_cost and cost is not None and cost > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten.")
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_api_anthropic.py -q`
Expected: `10 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/api_anthropic.py app/tests/test_api_anthropic.py
git commit -m "app: provider for the Anthropic Messages API with its own file tool loop"
```

---

### Task 6: Adapter `api_openai.py`

**Files:**
- Create: `app/bam_app/providers/api_openai.py`
- Test: `app/tests/test_api_openai.py`

- [ ] **Step 1: Test schreiben**

```python
import json
from types import SimpleNamespace as NS

import pytest
import stubs

from bam_app.providers import api_openai
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import ProviderError


def call(name, args, cid="c1"):
    return NS(id=cid, function=NS(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


def reply(calls=None, content="fertig", finish=None, inp=1000, out=100):
    finish = finish or ("tool_calls" if calls else "stop")
    return NS(choices=[NS(message=NS(content=content, tool_calls=calls), finish_reason=finish)],
              usage=NS(prompt_tokens=inp, completion_tokens=out))


class Client:
    def __init__(self, *responses, model_ids=("mistral-small-latest", "mistral-large-4-0")):
        self.responses, self.requests = list(responses), []
        self.chat = NS(completions=NS(create=self._create))
        self.models = NS(list=lambda: NS(data=[NS(id=m) for m in model_ids]))

    def with_options(self, **kw):
        return self

    def _create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def sdk(monkeypatch):
    class E(Exception):
        pass

    names = ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "APITimeoutError", "APIConnectionError", "APIStatusError")
    fake = NS(**{n: type(n, (E,), {}) for n in names})
    monkeypatch.setattr(api_openai, "openai", fake)
    return fake


def test_tool_loop_writes_the_file(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([call("suche", {"muster": "out/"})]),
                    reply([call("schreibe", {"pfad": "out/prd.md", "inhalt": "# PRD\n"}, "c2")], content=None),
                    reply())
    r = ApiOpenAI(client=client).run(task)
    assert r.ok and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n" and r.cost is None
    first = client.requests[0]
    assert first["model"] == "mistral-large-4-0" and first["tool_choice"] == "auto"
    assert first["messages"][0]["role"] == "system" and first["messages"][1]["content"].startswith("# Aufgabe: prd")
    assert first["tools"][3] == {"type": "function", "function": {"name": "schreibe", "description": first["tools"][3]["function"]["description"],
                                                                    "parameters": first["tools"][3]["function"]["parameters"]}}
    second = client.requests[1]["messages"]
    assert second[2]["role"] == "assistant" and second[2]["tool_calls"][0] == {"id": "c1", "type": "function", "function": {"name": "suche", "arguments": '{"muster": "out/"}'}}
    assert second[3]["role"] == "tool" and second[3]["tool_call_id"] == "c1" and second[3]["name"] == "suche"
    assert client.requests[2]["messages"][4]["content"] == ""          # an assistant turn without text goes back as ""


def test_broken_arguments_and_refused_paths_go_back_as_errors(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([call("schreibe", '{"pfad": "out/prd.md", "inhalt": "abgeschn'), call("lies", {"pfad": "../x"}, "c2")]), reply())
    assert ApiOpenAI(client=client).run(task).ok
    tool_msgs = [m for m in client.requests[1]["messages"] if m["role"] == "tool"]
    assert "INVALID_JSON" in tool_msgs[0]["content"] and "außerhalb" in tool_msgs[1]["content"]
    assert not (task.out / "prd.md").exists()


def test_limits(tmp_path):
    r = ApiOpenAI(client=Client(*[reply([call("liste", {})]) for _ in range(40)])).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "Runden" in r.message
    r = ApiOpenAI(client=Client(reply([call("schreibe", {"pfad": "out/prd.md", "inhalt": "x"})], finish="length"))).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "abgeschnitten" in r.message
    assert ApiOpenAI(client=Client(reply())).run(stubs.task(tmp_path, time_limit=0)).error is ProviderError.TIMEOUT


def test_api_errors(tmp_path, sdk):
    for exc, kind in ((sdk.AuthenticationError("x"), ProviderError.NOT_LOGGED_IN), (sdk.RateLimitError("x"), ProviderError.LIMIT),
                      (sdk.APITimeoutError("x"), ProviderError.TIMEOUT), (sdk.APIConnectionError("x"), ProviderError.OTHER),
                      (sdk.APIStatusError("x"), ProviderError.OTHER)):
        assert ApiOpenAI(client=Client(exc)).run(stubs.task(tmp_path)).error is kind, type(exc).__name__


def test_extra_request_fields_per_tier(tmp_path):
    client = Client(reply())
    ApiOpenAI(client=client, extra={"schwer": {"extra_body": {"reasoning_effort": "high"}}}).run(stubs.task(tmp_path, tier="schwer"))
    assert client.requests[0]["extra_body"] == {"reasoning_effort": "high"}
    client = Client(reply())
    ApiOpenAI(client=client, extra={"schwer": {"extra_body": {"reasoning_effort": "high"}}}).run(stubs.task(tmp_path))
    assert "extra_body" not in client.requests[0]


def test_probe_checks_the_model_list_of_the_endpoint(sdk):
    assert ApiOpenAI(client=Client()).probe().ready
    p = ApiOpenAI(client=Client(model_ids=("mistral-large-4-0",))).probe()
    assert not p.ready and p.state == "Modell unbekannt" and "mistral-small-latest" in p.detail
    p = ApiOpenAI(client=Client(), overrides={"api_openai": {"leicht": "gibt-es-nicht"}}).probe()
    assert "gibt-es-nicht" in p.detail
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_api_openai.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.providers.api_openai'`

- [ ] **Step 3: Implementieren**

```python
"""Provider: any endpoint that speaks OpenAI's Chat Completions with tool calls.

Default is Mistral (https://api.mistral.ai/v1). A BAM-internal endpoint works the same way: set base_url and the
model names in the division profile.
"""

from __future__ import annotations

import json
import time
from typing import Callable

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, write_log

try:
    import openai
except ImportError:  # the package is only needed when this provider is used
    openai = None

MISTRAL = "https://api.mistral.ai/v1"


class ApiOpenAI:
    id = "api_openai"

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str = MISTRAL,
                 extra: dict | None = None):
        self.overrides, self.client, self.api_key, self.base_url = overrides, client, api_key, base_url
        self.extra = extra or {}       # {tier: additional request fields}, e.g. {"schwer": {"extra_body": {...}}}
        self.table = models.load()

    def _client(self):
        if self.client is None:
            self.client = openai.OpenAI(api_key=self.api_key, base_url=self.base_url)
        return self.client

    def probe(self) -> Probe:
        if openai is None:
            return Probe(False, "nicht installiert", "python -m pip install openai")
        try:
            known = {m.id for m in self._client().models.list().data}
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            return Probe(False, "nicht angemeldet", "API-Schlüssel fehlt oder ist ungültig.")
        except openai.APIConnectionError as e:
            return Probe(False, "nicht erreichbar", f"{self.base_url}: {e}")
        wanted = {models.model_for(self.id, t, self.overrides, self.table) for t in ("leicht", "mittel", "schwer")}
        missing = sorted(m for m in wanted if m not in known)
        if missing:
            return Probe(False, "Modell unbekannt", f"{self.base_url} kennt diese Modelle nicht: {', '.join(missing)}. "
                                                    "Im Fachbereichsprofil unter llm.models eintragen.")
        return Probe(True, "bereit", self.base_url)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if openai is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Das Paket openai fehlt: python -m pip install openai")
        model = models.model_for(self.id, task.tier, self.overrides, self.table)
        tools = [{"type": "function", "function": {"name": s["name"], "description": s["description"], "parameters": s["parameters"]}}
                 for s in file_tools.SCHEMAS]
        messages: list = [{"role": "system", "content": file_tools.SYSTEM}, {"role": "user", "content": file_tools.kickoff(task)}]
        deadline, tokens_in, tokens_out, calls_log = time.monotonic() + task.time_limit, 0, 0, []
        log = task.workdir / "anbieter.json"

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            cost = models.cost(model, tokens_in, tokens_out, self.table)
            write_log(task, json.dumps({"model": model, "base_url": self.base_url, "input_tokens": tokens_in,
                                       "output_tokens": tokens_out, "cost_usd": cost, "calls": calls_log, "message": message},
                                      ensure_ascii=False, indent=1))
            return RunResult(ok, error, message, cost, log)

        for _turn in range(task.max_turns):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return done(False, ProviderError.TIMEOUT, f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht.")
            try:
                resp = self._client().with_options(timeout=remaining).chat.completions.create(
                    model=model, messages=messages, tools=tools, tool_choice="auto", **self.extra.get(task.tier, {}))
            except (openai.AuthenticationError, openai.PermissionDeniedError):
                return done(False, ProviderError.NOT_LOGGED_IN, "Der API-Schlüssel fehlt oder ist ungültig.")
            except openai.RateLimitError:
                return done(False, ProviderError.LIMIT, "Das Kontingent oder die Anfragegrenze der API ist erreicht.")
            except openai.APITimeoutError:
                return done(False, ProviderError.TIMEOUT, "Die API hat nicht rechtzeitig geantwortet.")
            except openai.APIConnectionError as e:
                return done(False, ProviderError.OTHER, f"Keine Verbindung zu {self.base_url}: {e}")
            except openai.APIStatusError as e:
                return done(False, ProviderError.OTHER, f"Die API meldet einen Fehler: {e}")
            if resp.usage:
                tokens_in += resp.usage.prompt_tokens
                tokens_out += resp.usage.completion_tokens
            msg, finish = resp.choices[0].message, resp.choices[0].finish_reason
            calls = msg.tool_calls or []
            if finish == "length":
                return done(False, ProviderError.LIMIT, "Die Antwort wurde abgeschnitten, bevor eine Datei fertig war.")
            if not calls:
                return done(True)
            messages.append({"role": "assistant", "content": msg.content or "", "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in calls]})
            for c in calls:
                try:
                    args = json.loads(c.function.arguments or "{}")
                except json.JSONDecodeError:
                    text, is_error = json.dumps({"INVALID_JSON": c.function.arguments}), True
                else:
                    text, is_error = file_tools.execute(task, c.function.name, args if isinstance(args, dict) else {})
                calls_log.append({"tool": c.function.name, "fehler": is_error})
                messages.append({"role": "tool", "tool_call_id": c.id, "name": c.function.name, "content": text})
            cost = models.cost(model, tokens_in, tokens_out, self.table)
            if task.max_cost and cost is not None and cost > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten.")
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_api_openai.py -q`
Expected: `6 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers/api_openai.py app/tests/test_api_openai.py
git commit -m "app: provider for OpenAI-compatible endpoints (Mistral, internal)"
```

---

### Nacharbeit zu Task 3 bis 6 (nach den Qualitätsprüfungen)

**Maßgeblich sind die Dateien im Repository, nicht die Codeblöcke von Task 3 bis 6.**

CLI-Adapter (Commits `ed231c7`, `6436a65`, `452ef80`, `dc8f285`, `c3ec60b`):

| Befund | Jetzt |
|---|---|
| Strg+C kam erst nach der Zeitgrenze an, die CLI lief danach unbeobachtet weiter | `run_cli` wartet in kurzen Abschnitten und beendet den Prozessbaum auf jedem Weg hinaus; unter Windows liegt das Programm in einer Jobgruppe, die beim Ende alles mit beendet |
| Die CLIs bekamen die Schlüssel anderer Dienste aus der Umgebung | `scrub_env(env, personal_account, key_vars, keep)` entfernt alles, was wie ein Geheimnis heißt, bis auf die eigenen Anmeldevariablen der CLI |
| Programme als `.cmd`/`.bat` reichen ihre Argumente durch `cmd.exe` (ein Pfad mit `&` führte einen Befehl aus) | Vibe bekommt relative Pfade; `run_cli` startet eine `.cmd`-Datei nicht mit Argumenten, die `cmd.exe` anders lesen würde |
| Gefälschter Bericht von Vibe ließ den Adapter abstürzen | `as_cost` und das Lesen des Berichts werfen nie; Kosten über 10 000 USD gelten als unbekannt |
| „Nicht angemeldet“ wurde am Text des Modells erkannt | Grenze vor Anmeldung geprüft; die Wendung muss am Anfang stehen, ohne gezählte Runde |

API-Adapter (Commits `3c3aab8`, `6205b38`, `4f9dd40`, `586864f`):

| Befund | Jetzt |
|---|---|
| Eine unlesbare Antwort wurde kostenlos und bis zur Rundengrenze wiederholt | Höchstens zwei Wiederholungen in Folge; jede gescheiterte Runde wird vorsichtig hoch gezählt |
| Eine pausierte Runde übersprang die Kostenprüfung | Runden, Kosten und Zeit werden am Anfang jeder Runde geprüft |
| Nach dem Ausweichen auf ein anderes Modell galten die Kosten als unbekannt und die Grenze war aus | Preise für die Ausweichmodelle; alle Versuche aus `usage.iterations` zählen; ein Modell ohne Preis wird für die Grenze mit dem höchsten Preis der Tabelle gerechnet, ausgewiesen bleibt „unbekannt“ (`TaskResult.cost_unknown`) |
| Zwischenspeicher falsch bepreist | Schreiben zum 1,25-Fachen, Lesen zum 0,1-Fachen des Eingabepreises |
| Zeitgrenze galt nicht zwischen den Werkzeugaufrufen einer Runde; das SDK wiederholte von selbst | Prüfung vor jedem Aufruf; `max_retries=0` |
| Ohne eigenen Schlüssel hätte das OpenAI-SDK `OPENAI_API_KEY` an einen fremden Endpunkt geschickt | Ohne eigenen Schlüssel wird kein Client gebaut |
| `extra` aus den Einstellungen ging ungeprüft in die Anfrage | Nur `temperature`, `top_p`, `max_tokens`, `seed`, `extra_body` |

Beide API-Adapter haben `has_key` (wahr, wenn ein eigener Schlüssel gesetzt ist); der Schlüssel selbst ist von außen
nicht lesbar. Für Mistral steht kein Preis in `models.yaml`: Die Grenze rechnet dort mit dem höchsten Preis der
Tabelle und hält Läufe eher zu früh an, bis die echten Preise eingetragen sind (Task 8).

---

### Task 7: Einstellungen, Anbieter wählen, `doctor`

**Files:**
- Create: `app/bam_app/settings.py`, `app/bam_app/providers/registry.py`
- Modify: `app/bam_app/__main__.py`
- Test: `app/tests/test_registry.py`

- [ ] **Step 1: Test schreiben**

```python
import stubs

from bam_app import settings
from bam_app.__main__ import main
from bam_app.providers import registry
from bam_app.providers.base import Probe, RunResult


def test_settings_file_and_keys(tmp_path, monkeypatch):
    assert settings.load(tmp_path / "fehlt.toml") == {"provider": "claude_cli", "personal_account": True}
    path = tmp_path / "config.toml"
    path.write_text('provider = "api_openai"\npersonal_account = false\n\n[api_openai]\nbase_url = "https://llm.intern.example/v1"\n'
                    'key_env = "INTERN_KEY"\n', encoding="utf-8")
    cfg = settings.load(path)
    assert cfg["provider"] == "api_openai" and cfg["api_openai"]["base_url"].startswith("https://llm.intern")
    monkeypatch.setenv("INTERN_KEY", "abc")
    assert settings.api_key("INTERN_KEY") == "abc"
    monkeypatch.delenv("INTERN_KEY")
    monkeypatch.setattr(settings, "_keyring", lambda name: "aus dem Schlüsselspeicher" if name == "INTERN_KEY" else None)
    assert settings.api_key("INTERN_KEY") == "aus dem Schlüsselspeicher" and settings.api_key("ANDERER") is None


def test_registry_builds_every_provider_with_its_settings(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "m")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(settings, "_keyring", lambda name: None)
    cfg = {"provider": "vibe_cli", "personal_account": False, "api_openai": {"base_url": "https://x.example/v1", "key_env": "MISTRAL_API_KEY"}}
    overrides = {"claude_cli": {"schwer": "claude-fable-5-2"}}
    made = {pid: registry.make(pid, cfg, overrides) for pid in registry.IDS}
    assert [p.id for p in made.values()] == list(registry.IDS) == ["claude_cli", "vibe_cli", "api_anthropic", "api_openai"]
    assert made["claude_cli"].personal_account is False and made["claude_cli"].overrides == overrides
    assert made["api_openai"].base_url == "https://x.example/v1" and made["api_openai"].has_key
    assert not made["api_anthropic"].has_key           # no key in the environment: the SDK resolves its own credentials


def test_doctor_lists_every_provider(monkeypatch, capsys):
    class Fake:
        def __init__(self, pid, probe):
            self.id, self._probe = pid, probe

        def probe(self):
            return self._probe

    probes = {"claude_cli": Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login", "2.1.197"),
              "vibe_cli": Probe(True, "bereit", "", "2.26.1"), "api_anthropic": Probe(False, "nicht installiert", "pip"),
              "api_openai": Probe(True, "bereit", "https://api.mistral.ai/v1")}
    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None: Fake(pid, probes[pid]))
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "claude_cli" in out and "nicht angemeldet" in out and "claude auth login" in out
    assert "vibe_cli" in out and "bereit" in out and "2.26.1" in out


def test_doctor_try_runs_a_tiny_task(monkeypatch, capsys):
    class Writes:
        id = "vibe_cli"

        def probe(self):
            return Probe(True, "bereit")

        def run(self, task, on_event=None):
            (task.out / "wort.txt").write_text("ok", encoding="utf-8")
            return RunResult(ok=True, cost=0.05)

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None: Writes())
    assert main(["doctor", "--try", "vibe_cli"]) == 0
    assert "besteht" in capsys.readouterr().out

    class Lazy(Writes):
        def run(self, task, on_event=None):
            return RunResult(ok=True)

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None: Lazy())
    assert main(["doctor", "--try", "vibe_cli"]) == 1
    assert "nicht geschrieben" in capsys.readouterr().out


def test_run_refuses_a_provider_that_is_not_ready(root, monkeypatch, capsys):
    class NotReady:
        id = "claude_cli"

        def probe(self):
            return Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None: NotReady())
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "claude_cli", "--offline"]) == 2
    assert "claude auth login" in capsys.readouterr().out
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_registry.py -q`
Expected: FAIL mit `ImportError: cannot import name 'settings'`

- [ ] **Step 3: Implementieren**

`app/bam_app/settings.py`:

```python
"""Settings of the person (~/.bam_app/config.toml) and API keys. Keys never live in the work folder.

  provider = "claude_cli"            # claude_cli | vibe_cli | api_anthropic | api_openai
  personal_account = true            # CLI providers: use the personal login, keep API keys away from the CLI

  [api_openai]
  base_url = "https://api.mistral.ai/v1"
  key_env = "MISTRAL_API_KEY"        # name of the environment variable or keyring entry with the key

  [api_anthropic]
  key_env = "ANTHROPIC_API_KEY"
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

FILE = Path.home() / ".bam_app" / "config.toml"
DEFAULTS = {"provider": "claude_cli", "personal_account": True}


def load(path: Path = FILE) -> dict:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
    return {**DEFAULTS, **data}


def _keyring(name: str) -> str | None:
    try:
        import keyring
    except ImportError:
        return None
    return keyring.get_password("bam_app", name)


def api_key(name: str) -> str | None:
    """Environment variable first, then the operating system's key store (service "bam_app")."""
    return os.environ.get(name, "").strip() or _keyring(name)
```

`app/bam_app/providers/registry.py`:

```python
"""Build a provider from its id and the person's settings; probe all of them."""

from __future__ import annotations

from .. import settings
from .api_anthropic import ApiAnthropic
from .api_openai import MISTRAL, ApiOpenAI
from .base import Probe, Provider
from .claude_cli import ClaudeCli
from .vibe_cli import VibeCli

IDS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai")


def make(provider_id: str, cfg: dict, overrides: dict | None = None) -> Provider:
    """overrides: llm.models of the division profile."""
    personal = bool(cfg.get("personal_account", True))
    if provider_id == "claude_cli":
        return ClaudeCli(overrides=overrides, personal_account=personal, isolate=bool((cfg.get("claude_cli") or {}).get("isolate")))
    if provider_id == "vibe_cli":
        return VibeCli(overrides=overrides, personal_account=personal)
    if provider_id == "api_anthropic":
        own = cfg.get("api_anthropic") or {}
        return ApiAnthropic(overrides=overrides, api_key=settings.api_key(own.get("key_env", "ANTHROPIC_API_KEY")),
                            base_url=own.get("base_url"))
    if provider_id == "api_openai":
        own = cfg.get("api_openai") or {}
        return ApiOpenAI(overrides=overrides, api_key=settings.api_key(own.get("key_env", "MISTRAL_API_KEY")),
                         base_url=own.get("base_url", MISTRAL), extra=own.get("extra"))
    raise ValueError(f"Unbekannter KI-Anbieter „{provider_id}“. Möglich: {', '.join(IDS)}")


def probe_all(cfg: dict, overrides: dict | None = None) -> dict[str, Probe]:
    return {pid: make(pid, cfg, overrides).probe() for pid in IDS}
```

In `app/bam_app/__main__.py`:

Importe ergänzen:

```python
import tempfile

from . import settings
from .providers import registry
from .providers.base import Task
```

Nach der Funktion `_login` einfügen:

```python
def _doctor(try_id: str | None) -> int:
    cfg = settings.load()
    if try_id is None:
        print("KI-Anbieter (gewählt: " + cfg["provider"] + ")\n")
        for pid, p in registry.probe_all(cfg).items():
            print(f"  {pid:14} {p.state:18} {p.version:9} {p.detail}")
        print("\nProbelauf mit einer kleinen Aufgabe: python -m bam_app doctor --try <anbieter>")
        return 0
    provider = registry.make(try_id, cfg)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "in").mkdir()
        (work / "out").mkdir()
        (work / "in" / "eingabe.txt").write_text("hallo\n", encoding="utf-8")
        (work / "AUFGABE.md").write_text("# Aufgabe: Probelauf\n\nLesen Sie in/eingabe.txt und schreiben Sie die Datei "
                                         "out/wort.txt mit genau dem Inhalt: ok\n", encoding="utf-8")
        task = Task(id="probe", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("wort.txt",),
                    tier="leicht", max_turns=8, max_cost=0.5, time_limit=180)
        r = provider.run(task)
        wrote = (work / "out" / "wort.txt").is_file()
    if not r.ok:
        print(f"{try_id}: gescheitert ({r.error.value if r.error else 'ohne Angabe'}). {r.message}")
        return 1
    if not wrote:
        print(f"{try_id}: der Lauf endete ohne Fehler, aber out/wort.txt wurde nicht geschrieben.")
        return 1
    print(f"{try_id}: besteht den Probelauf" + (f" (Kosten etwa {r.cost:.2f} USD)" if r.cost else ""))
    return 0
```

Die Befehle ergänzen (bei den anderen `sub.add_parser`-Zeilen):

```python
    r.add_argument("--provider", choices=registry.IDS, help="KI-Anbieter (Standard: aus ~/.bam_app/config.toml)")
    d = sub.add_parser("doctor", help="KI-Anbieter prüfen")
    d.add_argument("--try", dest="try_id", choices=registry.IDS, help="Probelauf mit einer kleinen Aufgabe")
```

Die Option `--workspace` ist für `doctor` ohne Bedeutung. Direkt nach `a = ap.parse_args(argv)` einfügen:

```python
    if a.cmd == "doctor":
        return _doctor(a.try_id)
```

Im Zweig `run` den Block

```python
    if a.replay is None:
        print("Echte KI-Anbieter kommen mit Plan 1c. Bis dahin: --replay <Ordner mit fertigen Ergebnissen>.")
        return 2
```

ersetzen durch

```python
    division = ws.load(a.name)["cfg"].get("division", "")
    prof = profiles.for_division(ws, division)
    if a.replay is not None:
        provider = FakeProvider(replay(a.replay))
    else:
        cfg = settings.load()
        llm = prof.data.get("llm") if prof else None          # a profile is edited by hand: "llm" may be anything
        provider_id = a.provider or (llm.get("default") if isinstance(llm, dict) else None) or cfg["provider"]
        provider = registry.make(provider_id, cfg, profiles.model_overrides(prof))
        state = provider.probe()
        if not state.ready:
            print(f"Der KI-Anbieter {provider_id} ist nicht bereit: {state.state}. {state.detail}\n"
                  "Alle Anbieter prüfen: python -m bam_app doctor")
            return 2
```

Im selben Zweig die beiden Zeilen im Block `if not a.offline:`, die `division` und `prof` noch einmal bestimmen, löschen. Ebenso entfällt die Zeile `provider = FakeProvider(replay(a.replay))` vor dem Aufruf von `_locked(...)`: `provider` kommt jetzt aus dem Block oben, und `_run(ws, a, refresh, ask, provider)` bekommt ihn bereits als Parameter (seit der Nacharbeit zu Plan 1b).

Der Test `test_run_without_a_provider_explains_what_is_missing` aus Plan 1b passt nicht mehr und wird in `app/tests/test_cli.py` ersetzt durch:

```python
def test_run_with_an_unknown_provider_is_refused(root):
    import pytest

    with pytest.raises(SystemExit):
        main(["--workspace", str(root), "run", "synthese", "--provider", "gibt_es_nicht"])
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_registry.py app/tests/test_cli.py -q`
Expected: `35 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/settings.py app/bam_app/providers/registry.py app/bam_app/__main__.py app/tests/test_registry.py app/tests/test_cli.py
git commit -m "app: provider choice from settings and profile, doctor command"
```

---

### Nacharbeit nach der Gesamtprüfung von Plan 1c

Die Gesamtprüfung (alle sieben Tasks) ergab „bereit mit Nacharbeiten“. Behoben in `52b7880`, `8bf46ba` und `691cbaf`,
nachgeschärft in `04ec24d`; maßgeblich ist das Repository.

| Befund | Jetzt |
|---|---|
| Der Anthropic-Adapter baute ohne eigenen Schlüssel einen Client; das SDK nahm dann einen Schlüssel aus der Umgebung und sandte ihn an den eingestellten Endpunkt | Ohne eigenen Schlüssel wird kein Client gebaut; der Endpunkt wird immer ausdrücklich übergeben, `ANTHROPIC_BASE_URL` aus der Umgebung wirkt nicht |
| Der Endpunkt eines API-Anbieters war nicht Teil der Vorgabe des Fachbereichs | `llm.endpoints` im Profil; bei verbindlicher Liste gilt nur der Endpunkt aus dem Profil oder der übliche des Anbieters (`registry.endpoint`) |
| Vor dem ersten Lauf erschien nicht, was an den Anbieter geht (Spezifikation 6.3) | Einmal je Projekt, Anbieter und Endpunkt zeigt `run`, was wohin geht, und fragt nach Zustimmung (`state.data["disclosed"]`) |
| `key_env = "OPENBIS_TOKEN"` hätte das openBIS-Token als API-Schlüssel gesendet | `settings.api_key` lehnt solche Namen ab |
| Geheimnisse ohne die üblichen Namensteile erreichten die CLIs (`GH_PAT`, `NPM_AUTH`, `…_PRIVATE_KEY`, der eigene `key_env`) | Weitere Kennzeichen, geprüft an den Namensteilen zwischen Unterstrichen (`SESSIONNAME` oder `PWD` bleiben); die `key_env`-Namen der App werden den CLIs entzogen, außer es ist der eigene Schlüssel der CLI und die Person hat das API-Konto gewählt |
| Der Suchprozess der Dateiwerkzeuge überlebte ein hartes Ende der App; ein Ordner `bam_cli_*` blieb im Temp-Ordner | Der Suchprozess liegt in einer Jobgruppe; das Aufräumen wartet und wiederholt |
| Bereitschaftsprüfungen der API-Anbieter ohne Zeitgrenze; die Zeitgrenze eines Laufs konnte sich bei stockendem Strom fast verdoppeln | 20 Sekunden und keine Wiederholung für Prüfungen; Lesezeit je Anfrage höchstens 60 Sekunden |
| `.cmd`-Regel sah den Pfad des Programms selbst nicht an | Der Programmpfad wird so gelesen wie von `cmd.exe`: Mit Leerzeichen steht er in Anführungszeichen, dann sind nur `%`, `!` und `"` gefährlich; ohne Leerzeichen auch `&|<>^()`. Der Arbeitsordner wird nicht geprüft (ihn liest `cmd.exe` nie) |
| Kosten einer Aufgabe wurden gezählt, aber nie gezeigt | Hinweis nach jeder Aufgabe mit echtem Anbieter; „unvollständig“, wenn ein Preis fehlt |

Die Nachprüfung dieser Behebungen fand sechs weitere Punkte; behoben in `aaca108` und `903dc83`. Eine zweite Runde
bestätigte alle sechs („bereit“) und nannte zwei kleine Punkte, behoben in `f29a6b5` (`http` nur zu `localhost`,
`127.0.0.1` und `[::1]`, nicht zu Namen auf `.localhost`; drei Schalter von Claude Code gelten nicht als Geheimnis):

| Befund | Jetzt |
|---|---|
| Der Anthropic-Adapter blendete die Umgebung nur beim Bau des Clients aus; für jede Anfrage kopiert das SDK den Client (`with_options`) und liest `ANTHROPIC_AUTH_TOKEN` dabei erneut | `base.hidden_env` blendet die Namen des SDK bei jedem Bau und jeder Kopie aus, in beiden API-Adaptern (bei OpenAI auch `OPENAI_ORG_ID` und `OPENAI_PROJECT_ID`) |
| Bei verbindlicher Liste fiel ein fehlender, ungültiger oder widersprüchlicher Endpunkt im Profil still auf den öffentlichen Endpunkt zurück | `profiles.endpoint_rule` liest `llm.endpoints` aller Profile des Fachbereichs und scheitert geschlossen: unbrauchbarer Eintrag, unbekannter Anbieter oder Widerspruch beenden `run` mit Datei und Eintrag |
| Eine persönliche Adresse durfte `http` sein | `settings.safe_address`: `https`, `http` nur zum eigenen Rechner |
| Die `.cmd`-Regel hielt jedes Leerzeichen für eines, bei dem Python Anführungszeichen setzt | Nur das gewöhnliche Leerzeichen und der Tabulator zählen; andere Leer- und Steuerzeichen im Programmpfad werden abgelehnt |
| Weitere Geheimnisnamen erreichten die CLIs, einige harmlose Namen wurden entfernt | `-` zählt wie `_`; weitere Kennzeichen (`PASSPHRASE`, `CONNECTION_STRING`, `WEBHOOK`, …); `WT_SESSION`, `DBUS_SESSION_BUS_ADDRESS` und ähnliche bleiben. Werte werden weiterhin nie angesehen (`DATABASE_URL` bleibt) |
| Der Hinweis vor dem ersten Lauf nannte nicht alles | Er nennt auch Strukturen früherer Projekte und die Empfehlungen des Profils; bei den CLIs den üblichen Dienst und dass deren eigene Konfiguration das Ziel bestimmt; die Zustimmung gilt je Adresse samt Pfad |

Offen aus der Nachprüfung: Der OpenAI-kompatible Adapter streamt nicht, eine Anfrage kann die ganze Restzeit des Laufs
dauern. Eine gescheiterte Anfrage wird dort ohne `max_tokens` in den Einstellungen nur mit ihrer Eingabe gezählt.
Zwischen dem Start eines Programms und seiner Aufnahme in die Jobgruppe liegt ein sehr kurzes Fenster. Die Nachbauten
der SDKs in den Tests bilden das Verhalten der echten SDKs nach, wie es bekannt ist; gegen die echten Pakete ist nichts
gelaufen (Task 8, Step 6b).

Bewusst offen, zu entscheiden: Eine Aufgabe hat keine Gesamtgrenze. Die Kostengrenze gilt je Lauf; eine große
Strukturaufgabe kann aus bis zu 40 Teilläufen, einer Gegenprüfung und zwei Korrekturen bestehen, jeder mit der vollen
Grenze. Die Zeitgrenze der CLIs hat keinen eigenen Schalter bei Claude Code (dort beendet die App den Prozess).
`ProviderError.ABORTED` wird nie gemeldet: Ein Abbruch durch die Person beendet den Lauf als Unterbrechung.

---

### Task 8: Echte Läufe (von Hand, kosten jeweils wenige Cent)

Die Tests bis hier brauchen kein Konto. Dieser Task prüft die Adapter gegen die echten Programme und schließt, was am 2026-11-24 nicht messbar war.

- [ ] **Step 1: Alle Tests**

Run: `python -m pytest app/tests tools/tests -q`
Expected: alle grün.

- [ ] **Step 2: Überblick**

```bash
python -m pip install -e "app[anthropic,openai,keys]"
python -m bam_app doctor
```

Erwartet auf dem Entwicklungsrechner: `vibe_cli` bereit (2.26.1), `claude_cli` nicht angemeldet, die beiden API-Anbieter je nach Schlüssel.

- [ ] **Step 3: Vibe**

Run: `python -m bam_app doctor --try vibe_cli`
Expected: `vibe_cli: besteht den Probelauf (Kosten etwa 0.05 USD)`

- [ ] **Step 4: Claude-CLI anmelden und messen**

Die Person meldet sich selbst an: `claude auth login`. Danach:

```bash
python -m bam_app doctor --try claude_cli
```

Erwartet: `claude_cli: besteht den Probelauf`. Scheitert der Lauf, steht die Ausgabe der CLI in der Meldung. Die Felder eines erfolgreichen Laufs in die Tabelle „Gemessen“ oben nachtragen (aus `anbieter.json` eines Laufs).

- [ ] **Step 5: Claude-CLI ohne eigene Erweiterungen der Person**

Die CLI lädt sonst die Hooks, Plugins und Skills der Person mit in den Lauf. Prüfen, ob sie sich abschalten lassen, ohne die Anmeldung zu verlieren. In `~/.bam_app/config.toml` eintragen:

```toml
[claude_cli]
isolate = true
```

Run: `python -m bam_app doctor --try claude_cli`

- Besteht der Probelauf: `isolate = True` zur Voreinstellung machen (in `ClaudeCli.__init__` und in `registry.make` den Standard von `False` auf `True` setzen), den Test `test_successful_run` um `assert "--disable-slash-commands" in a` ergänzen und committen.
- Meldet der Lauf „nicht angemeldet“: Die Einstellung trennt auch die Anmeldung ab. Dann bleibt `isolate` aus, und in `PROMPT` den Satz ergänzen: „Nutze keine Skills, Plugins oder Unteragenten.“

- [ ] **Step 6: API-Anbieter**

Mit gesetztem Schlüssel (`ANTHROPIC_API_KEY` bzw. `MISTRAL_API_KEY`), soweit vorhanden:

```bash
python -m bam_app doctor --try api_anthropic
python -m bam_app doctor --try api_openai
```

Erwartet: jeweils „besteht den Probelauf“. Meldet `doctor` für Mistral „Modell unbekannt“, die Kennung in `providers/models.yaml` auf einen Namen aus der Modellliste des Endpunkts ändern (`mistral-small-latest` ist aus der Dokumentation abgeleitet, nicht gemessen). Lehnt die Anthropic-API ein Feld ab (`fallbacks`, `eager_input_streaming`, `cache_control`), steht der Feldname in der Fehlermeldung: das Feld in `_request` entfernen, den zugehörigen Test anpassen, hier vermerken.

- [ ] **Step 6b: Was der erste echte Lauf der API-Anbieter klären muss**

Die Tests laufen gegen nachgebaute Clients, die jeden Parameter annehmen. Gegen die echten SDKs und Dienste ist noch
nichts gelaufen. Beim ersten Lauf prüfen und hier eintragen:

Anthropic:
1. Nimmt die installierte Fassung von `anthropic` die Anfrage an (`beta.messages.stream` mit `betas` und `fallbacks`,
   `thinking`, `output_config`, `cache_control` auf oberster Ebene, `eager_input_streaming` je Werkzeug)? Eine
   Mindestfassung in `pyproject.toml` festlegen.
2. Geht die zweite Runde durch (zurückgeschickte Denk- und Werkzeugblöcke unverändert)?
3. Welche Zählfelder sind gefüllt: die beiden Felder des Zwischenspeichers, `usage.iterations`, `response.model`?
4. Wie sehen ein fehlender Schlüssel, eine zu lange Unterhaltung (HTTP 413 oder 400) und eine Zeitüberschreitung aus,
   und was liest die Person dann?
5. Stimmen die Preise in `models.yaml` mit der Preisliste (auch die der beiden Ausweichmodelle)?

OpenAI-kompatibel (Mistral, interner Endpunkt):
6. Sendet das SDK `OPENAI_ORG_ID` oder `OPENAI_PROJECT_ID` aus der Umgebung an den Endpunkt? Wenn ja, im Adapter
   unterbinden.
7. Nimmt der Endpunkt das Nachrichtenformat an (Antwort des Modells mit `tool_calls` und leerem Inhalt, je Aufruf eine
   `tool`-Nachricht, mehrere Aufrufe in einer Runde), und welche `finish_reason`-Werte kommen?
8. Enthält `models.list()` die Kennungen aus `models.yaml`? Die Mistral-Preise aus der Preisliste eintragen.
9. Hält die Zeitgrenze bei einem Server, der langsam antwortet (dieser Adapter streamt nicht)?

10. Liest die installierte Fassung des SDK beim Bau oder Kopieren eines Clients weitere Zugangsdaten aus der
    Umgebung oder aus Dateien (Profil, Datei mit Zugangsdaten), die `hidden_env` nicht kennt? Mit gesetztem
    `ANTHROPIC_AUTH_TOKEN` einen Lauf gegen einen eigenen Mitschnitt-Endpunkt auf `localhost` machen und die Kopfzeilen
    ansehen.

- [ ] **Step 7: Eine echte Aufgabe des Ablaufs**

In einem leeren Arbeitsordner ein Projekt anlegen und mit einem bereiten Anbieter bis zur ersten KI-Runde des Interviews laufen lassen:

```bash
python -m bam_app --workspace <leerer Ordner> new probe --title "Probe" --title-en "Probe" --division "FB 0.0" --instance https://playground.datastore.bam.de --space <eigener Home Space> --project PROBE
python -m bam_app --workspace <derselbe Ordner> run probe --provider vibe_cli
```

Erwartet: Nach der Beschreibung des Ablaufs stellt die App Fragen, die das Modell vorbereitet hat (`projects/probe/runde.json` besteht das Schema). Unter `projects/probe/.work/` liegen `AUFGABE.md`, `in/`, `out/runde.json` und das Protokoll des Anbieters.

- [ ] **Step 7b: Hält der Arbeitsordner bei den CLIs? (von Hand, je Frage ein Versuch)**

Die beiden CLIs bringen eigene Dateiwerkzeuge mit, die die App nicht kontrolliert. Was sie auf den Arbeitsordner
begrenzt, wurde am 2026-11-24 nicht gemessen: Gemessen wurde nur, dass Vibe eine Datei schreibt und einen Shell-Aufruf
ablehnt. **Bis diese Fragen beantwortet sind, gelten beide CLIs nicht als geeignet für vertrauliche Arbeit:** Was ein
Modell außerhalb des Ordners liest, geht an den Anbieter und kann über `out/` ins Projekt gelangen. Für die
API-Anbieter stellt sich die Frage nicht; deren Werkzeuge stammen von der App (`file_tools.py`).

Antworten hier eintragen; jede Antwort „ja, geht nach außen“ braucht eine Einstellung im Adapter oder eine Sperre des
Anbieters im Fachbereichsprofil.

Claude Code:
1. Liest `Read` mit `--tools Read,Write,Edit,Glob,Grep --permission-mode acceptEdits` eine Datei mit absolutem Pfad
   außerhalb des Arbeitsordners, ohne zu fragen? Ebenso `Glob`/`Grep` mit einem Pfad außerhalb und `..\..\x`.
2. Entfernt `--tools` wirklich Bash, WebFetch, WebSearch, Unteragenten und NotebookEdit? (Modell seine Werkzeuge
   aufzählen lassen, dann eine Adresse abrufen lassen.)
3. Werden die MCP-Server der Person trotz `--tools` geladen? Hilft `--strict-mcp-config`?
4. Laufen die Hooks der Person, mit und ohne `--setting-sources project`? Bleibt die Anmeldung dabei erhalten (Step 5)?
5. Erweitern Regeln oder zusätzliche Ordner aus den Einstellungen der Person den Zugriff in diesem Modus?
6. Kann das Modell mit `acceptEdits` im Arbeitsordner Einstellungen der CLI anlegen, die noch im selben Lauf wirken?
7. Gibt es alle benutzten Schalter in der installierten Fassung (`claude --help` braucht keine Anmeldung): `--tools`,
   `--max-turns`, `--max-budget-usd`, `--no-session-persistence`, `--setting-sources`, `--disable-slash-commands`, und
   liest `-p` die Anweisung von der Standardeingabe?
8. Exit-Code, `subtype` und `total_cost_usd`, wenn `--max-turns` oder `--max-budget-usd` greift.
9. Trägt ein Lauf den Arbeitsordner in die Konfiguration der Person ein? Startet `-p` eine Aktualisierung der CLI, und
   lässt sie sich für den Lauf abschalten?
10. Ist die Ausgabe von `-p --output-format json` genau ein JSON-Objekt, auch bei Warnungen?
11. Bei persönlicher Anmeldung: Rechnet die CLI trotzdem über ein API-Konto ab, wenn in der Umgebung oder den
    Einstellungen der Person ein Schlüssel, ein anderer Endpunkt oder ein Cloud-Zugang eingetragen ist?

Mistral Vibe:
12. Überschreibt Vibe am Ende ein `vibe/export.json`, das das Modell während des Laufs selbst geschrieben hat? Wird die
    Datei bei jedem Ausgang geschrieben, und wie groß wird sie bei einem langen Lauf (über 1 MB zählt als „kein Bericht“)?
13. Nimmt Vibe relative Pfade für `--workdir` und `--output-dir`?
14. Können `read_file` außerhalb von `--workdir` lesen und `write_file`/`edit` dort schreiben (absoluter Pfad, `..`)?
15. Trägt `--trust` den Arbeitsordner dauerhaft als vertrauenswürdig ein?
16. Bleiben MCP-Server und Werkzeuge aus der Konfiguration der Person trotz `--enabled-tools` verfügbar? Wird eine
    `AGENTS.md` oder ein `.vibe/` im Arbeitsordner geladen?
17. Exit-Code, `outcome` und `stop_reason`, wenn `--max-price`, `--max-turns` oder `--time-limit` greift (der Code
    nimmt Exit-Code 3 an); wie sieht ein fehlender oder ungültiger Schlüssel aus?
18. Legt `vibe --version` auf einem Rechner ohne Konfiguration Dateien an oder startet eine Einrichtung?

Weitere Fragen aus der Gesamtprüfung:
19. Laden Claude Code oder Vibe Anweisungsdateien aus übergeordneten Ordnern (eine `CLAUDE.md` oder `AGENTS.md` im
    Arbeitsordner der App, im Benutzerordner)?
20. Bedeuten `--max-budget-usd` und `total_cost_usd` bei Anmeldung mit Abo etwas? Ist `--time-limit` von Vibe in
    Sekunden, `cost_usd` in USD?
21. Startet Claude Code bei `-p` oder `--version` eine Aktualisierung, die die Jobgruppe der App mitten im Vorgang
    beenden würde?
22. Was sieht die Person, wenn ihre CLI über einen Cloud-Zugang eingerichtet ist, dessen Zugangsdaten die App aus der
    Umgebung entfernt?
23. Ändert der einfache Befehl `doctor` (`claude auth status`, `--version`) etwas an der Konfiguration der Person, und
    hinterlässt `doctor --try` den Probeordner in der Projektliste von Claude Code oder den vertrauenswürdigen Ordnern
    von Vibe?
24. Im BAM-Netz: Erreichen die API-Anbieter ihr Ziel durch den Proxy (das SDK nutzt weder die automatische
    Proxy-Konfiguration noch den Zertifikatsspeicher von Windows)? Braucht Claude Code `NODE_EXTRA_CA_CERTS`?

- [ ] **Step 8: Commit**

```bash
git add app docs/superpowers/plans/2026-11-24-app-kern-1c-anbieter.md
git commit -m "app: plan 1c complete (four providers, measured against the real programs)"
```

---

## Abgleich mit der Spezifikation

| Abschnitt der Spezifikation | Wo in diesem Plan |
|---|---|
| 5.1 Modell je Anbieter und Stufe, Überschreiben aus dem Profil | Task 1, 7 |
| 6.1 Schnittstelle, Ergebnis sind Dateien unter `out/` | alle Adapter |
| 6.2 `claude_cli`: nur Dateiwerkzeuge, Grenzen, Anmeldung prüfen | Task 3, 8 |
| 6.2 `vibe_cli`: nur Dateiwerkzeuge, Grenzen, Version prüfen | Task 4, 8 |
| 6.2 `api_anthropic`, `api_openai` mit `file_tools.py`; `base_url` frei | Task 2, 5, 6 |
| 6.2 Umgebung der CLI-Prozesse: `OPENBIS_TOKEN` nie, API-Schlüssel nicht bei persönlichem Konto | Task 3, 4 |
| 6.3 Verbinden: prüfen, Zustand und nächster Handgriff; Anmeldung macht die Person | Task 7 (`doctor`), Task 8 |
| 3.2 Einstellungen der Person, Schlüssel im Schlüsselspeicher oder in der Umgebung | Task 7 |
| 10 Anbieter nicht installiert, nicht angemeldet, Grenze, Zeit | Task 3 bis 6 |
| 11 CLI-Adapter gegen Stellvertreter-Programm, Dateiwerkzeuge gegen Ausbruch | Task 2, 3, 4 |
| 12 Punkte 1 bis 4 und 6 | Abschnitt „Gemessen“, Task 8 |
| 6.3 Seite „KI verbinden“ mit Hinweis zur Abo-Nutzung | Baustufe 2 |
| 13 Referenzaufgabe mit Bewertung je Anbieter | Baustufe 4 (`doctor --try` ist die Vorstufe) |

Abweichung von der Spezifikation, Abschnitt 6.2: Dort steht für Vibe eine eigene Agent-Datei mit `outside_workdir = "deny"`. Gemessen reicht der eingebaute Agent `accept-edits` mit `--enabled-tools`; er schreibt Dateien ohne Rückfrage und lehnt Shell-Aufrufe ab. Die App legt deshalb keine Agent-Datei an.
