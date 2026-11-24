# App-Kern 1a: Aufgabenmaschine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Das Fundament der App: Arbeitsordner, Projektzustand mit Freigaben, und eine Maschine, die eine KI-Aufgabe in einem abgeschotteten Ordner ausführt, prüft, korrigieren lässt, gegenprüft und erst dann ins Projekt übernimmt.

**Architecture:** Neues Paket `app/bam_app/`. Genau ein Modul (`backend.py`) importiert die vorhandenen Werkzeuge unter `tools/`. Ein KI-Anbieter ist ein Objekt mit `run(task)`, das Dateien nach `out/` schreibt; in diesem Plan gibt es nur den Abspiel-Anbieter für Tests. Aufwand (Modellstufe, Teilläufe, Gegenprüfung) hängt von Aufgabe und Projektgröße ab.

**Tech Stack:** Python ≥ 3.11, `pyyaml`, `jsonschema`, `pytest`. Keine Netzzugriffe, kein openBIS, keine echte KI in diesem Plan.

Spezifikation: `docs/superpowers/specs/2026-11-24-openbis-app-design.md` (Abschnitte 3 bis 7).

## Einordnung

Baustufe 1 der Spezifikation besteht aus drei Plänen. Jeder liefert für sich getestete Software.

| Plan | Inhalt | Fertig, wenn |
|---|---|---|
| **1a (dieser)** | `backend`, `workspace`, `state`, `providers/base` + `fake`, `validators`, `sizing`, `tiers`, `profile`, `tasks`, `catalog`, `prompts` | jede der zehn Aufgaben mit dem Abspiel-Anbieter läuft, geprüft und übernommen wird |
| 1b | `standard` (bam-masterdata frisch von GitHub, Vergleich), `steps` (Schrittfolge 1–8 mit Prüfpunkten), `openbis` (Anmeldung, Rollen, lesen bis anlegen), Befehl `run` | das Testprojekt alle acht Schritte ohne Netz durchläuft |
| 1c | `file_tools`, `claude_cli`, `vibe_cli`, `api_anthropic`, `api_openai`, `models.yaml`, Befehl `doctor` | eine Aufgabe mit einem echten Anbieter läuft |

Die Pläne 1b und 1c werden geschrieben, wenn 1a steht, weil ihr Code auf den hier festgelegten Namen aufbaut.

## Dateien

| Datei | Aufgabe |
|---|---|
| `app/pyproject.toml` | Paketdefinition |
| `app/bam_app/__init__.py` | Version |
| `app/bam_app/backend.py` | einzige Stelle, die `tools/*` importiert |
| `app/bam_app/workspace.py` | Arbeitsordner, Projekt anlegen, Sperre |
| `app/bam_app/state.py` | `status.json`, `STATUS.md`, Freigaben mit Prüfsummen |
| `app/bam_app/providers/__init__.py` | leer |
| `app/bam_app/providers/base.py` | `Task`, `RunResult`, `Probe`, `ProviderError`, `scrub_env` |
| `app/bam_app/providers/fake.py` | Abspiel-Anbieter |
| `app/bam_app/validators.py` | Prüfer je Aufgabe |
| `app/bam_app/sizing.py` | Größe des Projekts |
| `app/bam_app/tiers.py` | Stufe, Grenzen, Zerlegung, Gegenprüfung je Aufgabe und Größe |
| `app/bam_app/profile.py` | Fachbereichsprofil lesen, Vorprojekte, Bausteine |
| `app/bam_app/tasks.py` | Aufgabenmaschine |
| `app/bam_app/catalog.py` | die zehn Aufgaben mit Eingaben, Ausgaben, Prüfern, Teilen |
| `app/bam_app/prompts/*.md` | Anweisung je Aufgabe, `_regeln.md`, `gegenpruefung.md` |
| `schemas/runde.schema.json`, `requirements.schema.json`, `befunde.schema.json` | neue Formate |
| `app/tests/conftest.py`, `app/tests/test_*.py` | Tests |
| `.gitignore` | `.work/`, `.lock` |

Alle Befehle laufen im Wurzelordner des Repos. Tests: `python -m pytest app/tests -q`.

---

### Task 1: Zweig, Paket, Testgerüst

**Files:**
- Create: `app/pyproject.toml`, `app/bam_app/__init__.py`, `app/tests/conftest.py`, `app/tests/test_smoke.py`
- Modify: `.gitignore`

- [ ] **Step 1: Zweig anlegen**

```bash
git switch -c app-variante-3
python -m pip install pyyaml "jsonschema>=4.20" "pytest>=8"
```

- [ ] **Step 2: Test schreiben**

`app/tests/conftest.py`:

```python
"""Shared test setup: import paths and a throwaway workspace with the synthesis test project."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
for p in (APP, REPO / "tools", REPO / "tools" / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_second_project import NAME, fake_instance, make_repo  # noqa: E402


@pytest.fixture
def root(tmp_path) -> Path:
    """Workspace root with projects/synthese, generated/catalog.json and schemas/."""
    return make_repo(tmp_path / "ws")


@pytest.fixture
def name() -> str:
    return NAME


@pytest.fixture
def openbis(root):
    """A fake openBIS that already has the requested types and the inventory objects."""
    return fake_instance(root)
```

`app/tests/test_smoke.py`:

```python
def test_package_and_fixture(root, name):
    import bam_app

    assert bam_app.__version__ == "0.1.0"
    assert (root / "projects" / name / "project.yaml").exists()
```

- [ ] **Step 3: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app'`

- [ ] **Step 4: Paket anlegen**

`app/bam_app/__init__.py`:

```python
"""Data Store assistant: guides a lab workflow into an openBIS structure (variant 3, local app)."""

__version__ = "0.1.0"
```

`app/pyproject.toml`:

```toml
[project]
name = "bam-app"
version = "0.1.0"
description = "Local app that guides a lab workflow into an openBIS structure in the BAM Data Store"
requires-python = ">=3.11"
dependencies = ["pyyaml>=6", "jsonschema>=4.20"]

[project.optional-dependencies]
openbis = ["pybis==1.37.4"]
dev = ["pytest>=8"]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
include = ["bam_app*"]

[tool.setuptools.package-data]
bam_app = ["prompts/*.md"]
```

An `.gitignore` anhängen:

```gitignore

# app: work folders of AI tasks and project locks
.work/
.lock
```

- [ ] **Step 5: Test laufen lassen**

Run: `python -m pytest app/tests -q`
Expected: `1 passed`

- [ ] **Step 6: Commit**

```bash
git add app/pyproject.toml app/bam_app/__init__.py app/tests/conftest.py app/tests/test_smoke.py .gitignore
git commit -m "app: package skeleton and test workspace"
```

---

### Task 2: `backend.py`, die Naht zu `tools/`

**Files:**
- Create: `app/bam_app/backend.py`
- Test: `app/tests/test_backend.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import backend


def test_tools_are_reachable_through_the_seam(root, name):
    errors, _ = backend.check_project(root, name)
    assert errors == []
    page = backend.render_review(root, name, "prd")
    assert page.exists() and page.with_suffix(".md").exists()


def test_render_review_reports_broken_files(root, name):
    (root / "projects" / name / "design.json").write_text("{}", encoding="utf-8")
    with pytest.raises(backend.ToolError) as e:
        backend.render_review(root, name, "struktur")
    assert "variants" in str(e.value)


def test_bridge_dry_run(root, name, openbis):
    prj = backend.load_project(root, name)
    code, text = backend.bridge_run(prj, "trockenlauf", openbis)
    assert code == 0 and "Trockenlauf" in text
    assert list((prj["dir"] / "reports").glob("dryrun_*.json"))


def test_export_spec_reports_import_errors(tmp_path):
    (tmp_path / "broken.py").write_text("import does_not_exist_anywhere\n", encoding="utf-8")
    spec, err = backend.export_spec(tmp_path)
    assert spec is None and err
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_backend.py -q`
Expected: FAIL mit `ImportError: cannot import name 'backend'`

- [ ] **Step 3: Implementieren**

```python
"""The only module that imports tools/*. Everything else in the app goes through here."""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
STANDARD_REF = "main"  # bam-masterdata is a living project: the app follows this branch, never a frozen release
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import bruecke as _bruecke  # noqa: E402
import build_request as _build_request  # noqa: E402
import check_files as _check_files  # noqa: E402
import openbis_bridge as bridge  # noqa: E402,F401  (re-exported: read_inventory, check, apply, ...)
import render_review as _render_review  # noqa: E402


class ToolError(RuntimeError):
    """A tool refused to work; the message is what it printed."""


def _quiet(fn, *args, **kwargs):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result = fn(*args, **kwargs)
    return result, buf.getvalue().strip()


def load_project(root: Path, name: str) -> dict:
    return bridge.load_project(Path(root), name)


def check_project(root: Path, name: str, kinds=("project", "design", "structure"), required=()) -> tuple[list[str], list[str]]:
    return _check_files.check_project(Path(root), name, tuple(kinds), tuple(required))


def render_review(root: Path, name: str, view: str) -> Path:
    """Write review/<view>.html and .md. view: prd | struktur | antrag | trockenlauf."""
    code, text = _quiet(_render_review.main, [name, view, "--repo", str(root)])
    if code != 0:
        raise ToolError(text)
    return Path(root) / "projects" / name / "review" / f"{view}.html"


def build_request(root: Path, name: str, with_tools: bool = True) -> dict:
    argv = [name, "--repo", str(root)] + ([] if with_tools else ["--ohne-werkzeuge"])
    code, text = _quiet(_build_request.main, argv)
    if code != 0:
        raise ToolError(text)
    return json.loads((Path(root) / "projects" / name / "request" / "request.json").read_text(encoding="utf-8"))


def checker(datamodel: Path, scratch: Path) -> dict:
    """bam-masterdata checker: {"ran": bool, "errors": int, "warnings": int, ...}."""
    Path(scratch).mkdir(parents=True, exist_ok=True)
    return _build_request.run_tools(Path(datamodel), Path(scratch))


def export_spec(datamodel: Path) -> tuple[dict | None, str]:
    """Import test and target state of the masterdata. Runs in its own process: generated code is imported."""
    r = subprocess.run([sys.executable, str(TOOLS / "export_spec.py"), str(datamodel)],
                       capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return None, (r.stderr or r.stdout).strip()
    return json.loads(r.stdout), ""


def bridge_run(project: dict, action: str, call, yes: bool = False, ask=input) -> tuple[int, str]:
    """lesen | pruefen | trockenlauf | anlegen, same files as tools/bruecke.py. Returns (exit code, output)."""
    return _quiet(_bruecke.run, project, action, call, yes=yes, ask=ask)
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_backend.py -q`
Expected: `4 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/backend.py app/tests/test_backend.py
git commit -m "app: backend seam to the existing tools"
```

---

### Task 3: `workspace.py`

**Files:**
- Create: `app/bam_app/workspace.py`
- Test: `app/tests/test_workspace.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest
import yaml

from bam_app import backend
from bam_app.workspace import Locked, Workspace


def test_lists_projects(root, name):
    assert Workspace(root).project_names() == [name]


def test_create_project_from_templates(root):
    ws = Workspace(root)
    pdir = ws.create_project(
        "korrosion_test", title="Korrosionsversuche", title_en="Corrosion tests", division="FB 0.0",
        instance="https://playground.datastore.bam.de/", space="test_space", project="korrosion",
        inventory_projects=["/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN"])
    cfg = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
    assert cfg["project"] == "KORROSION" and cfg["space"] == "TEST_SPACE"
    assert cfg["instance"] == "https://playground.datastore.bam.de"
    assert cfg["bam_masterdata"] == "main (noch nicht geprüft)"   # step 1 writes the checked commit here
    assert (pdir / "interview.md").exists()
    assert backend.check_project(root, "korrosion_test", ("project",))[0] == []
    assert ws.project_names() == ["korrosion_test", "synthese"]


@pytest.mark.parametrize("bad", ["Bad Name", "1abc", "a", "ümlaut", "with-dash"])
def test_rejects_bad_names(root, bad):
    with pytest.raises(ValueError):
        Workspace(root).create_project(bad, title="t", title_en="t", division="FB 0.0",
                                       instance="https://x.bam.de", space="S", project="P")


def test_does_not_overwrite(root, name):
    with pytest.raises(FileExistsError):
        Workspace(root).create_project(name, title="t", title_en="t", division="FB 0.0",
                                       instance="https://x.bam.de", space="S", project="P")


def test_lock_blocks_a_second_user(root, name):
    ws = Workspace(root)
    with ws.lock(name, "anna"):
        assert ws.locked_by(name)["user"] == "anna"
        with pytest.raises(Locked):
            with ws.lock(name, "ben"):
                pass
    assert ws.locked_by(name) is None
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_workspace.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.workspace'`

- [ ] **Step 3: Implementieren**

```python
"""The work folder: projects/ and profiles/. May be the repo, a shared drive or a git clone."""

from __future__ import annotations

import json
import re
import shutil
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from . import backend

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")


class Locked(RuntimeError):
    """Someone else is running a task in this project. args[0]: {"user": ..., "since": ...}."""


@dataclass(frozen=True)
class Workspace:
    root: Path

    @property
    def projects_dir(self) -> Path:
        return Path(self.root) / "projects"

    @property
    def profiles_dir(self) -> Path:
        return Path(self.root) / "profiles"

    def project_dir(self, name: str) -> Path:
        return self.projects_dir / name

    def project_names(self) -> list[str]:
        if not self.projects_dir.is_dir():
            return []
        return sorted(p.name for p in self.projects_dir.iterdir() if (p / "project.yaml").is_file())

    def load(self, name: str) -> dict:
        """Paths and settings of one project (tools/openbis_bridge.load_project)."""
        return backend.load_project(self.root, name)

    def create_project(self, name: str, *, title: str, title_en: str, division: str, instance: str, space: str,
                       project: str, inventory_projects: list[str] | tuple[str, ...] = (), summary_en: str = "") -> Path:
        if not NAME_RE.match(name):
            raise ValueError(f"Projektname „{name}“: nur Kleinbuchstaben, Ziffern und Unterstrich, beginnend mit einem Buchstaben")
        pdir = self.project_dir(name)
        if pdir.exists():
            raise FileExistsError(f"Projekt „{name}“ gibt es schon")
        shutil.copytree(backend.REPO / "templates", pdir)
        cfg = {
            "name": name, "title": title, "title_en": title_en, "division": division,
            "summary_en": summary_en or title_en, "instance": instance.rstrip("/"), "space": space.upper(),
            "project": project.upper(), "inventory_projects": [p.upper() for p in inventory_projects],
            "bam_masterdata": f"{backend.STANDARD_REF} (noch nicht geprüft)",
        }
        (pdir / "project.yaml").write_text(
            "# Projekt-Einstellungen, angelegt von der App. Keine Zugangsdaten hier eintragen.\n"
            + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return pdir

    def locked_by(self, name: str) -> dict | None:
        path = self.project_dir(name) / ".lock"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def clear_lock(self, name: str) -> None:
        (self.project_dir(name) / ".lock").unlink(missing_ok=True)

    @contextmanager
    def lock(self, name: str, user: str):
        path = self.project_dir(name) / ".lock"
        try:
            with open(path, "x", encoding="utf-8") as f:
                json.dump({"user": user, "since": datetime.now().isoformat(timespec="seconds")}, f)
        except FileExistsError:
            raise Locked(self.locked_by(name)) from None
        try:
            yield
        finally:
            path.unlink(missing_ok=True)
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_workspace.py -q`
Expected: `9 passed`. Meldet `test_create_project_from_templates` einen Schemafehler zu `project.yaml`, fehlt ein Pflichtfeld aus `schemas/project.schema.json` in `cfg`: dort nachsehen und das Feld in `create_project` ergänzen.

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/workspace.py app/tests/test_workspace.py
git commit -m "app: workspace with project creation and lock"
```

---

### Task 4: `state.py`, Zustand und Freigaben

**Files:**
- Create: `app/bam_app/state.py`
- Test: `app/tests/test_state.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app.state import NotApproval, State, adopt, detect, is_approval


@pytest.fixture
def pdir(root, name):
    return root / "projects" / name


def test_roundtrip_writes_status_md(pdir):
    s = State.new(pdir)
    s.step_done(1, "Katalog v0.17.0")
    s.save()
    again = State.load(pdir)
    assert again.step == 2 and again.data["steps"]["1"]["note"] == "Katalog v0.17.0"
    md = (pdir / "STATUS.md").read_text(encoding="utf-8")
    assert "| 1 | Standard laden | erledigt |" in md and "| ◆ A | PRD freigegeben | offen |" in md


def test_load_returns_none_without_file(pdir):
    assert State.load(pdir) is None


def test_approval_goes_stale_when_the_file_changes(pdir):
    s = State.new(pdir)
    s.approve("A", by="anna", text="A freigegeben")
    assert s.gate("A") == "freigegeben" and s.stale_files("A") == []
    (pdir / "prd.md").write_text("anders", encoding="utf-8")
    assert s.gate("A") == "veraltet" and s.stale_files("A") == ["prd.md"]


def test_change_request_is_not_an_approval(pdir):
    s = State.new(pdir)
    with pytest.raises(NotApproval):
        s.approve("A", by="anna", text="Abschnitt 3: bitte Schritt 04 ergänzen")
    assert s.gate("A") == "offen"


@pytest.mark.parametrize("text,gate,ok", [
    ("A freigegeben", "A", True), ("B approved (variant A)", "B", True), ("  b Freigegeben (Variante C)", "B", True),
    ("B freigegeben", "A", False), ("nicht A freigegeben", "A", False), ("", "A", False)])
def test_is_approval(text, gate, ok):
    assert is_approval(gate, text) is ok


def test_variant_and_skip(pdir):
    s = State.new(pdir)
    s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
    s.skip_gate("C", "nichts zu beantragen")
    assert s.data["gates"]["B"]["variant"] == "A" and s.gate("C") == "entfällt"
    assert "nichts zu beantragen" in s.status_md()


def test_deviation_and_log(pdir):
    s = State.new(pdir)
    s.deviate("structure.patterns", "M1,M4,M5", "M2", "Messungen sind unabhängig voneinander")
    s.log("Projekt angelegt")
    md = s.status_md()
    assert "Messungen sind unabhängig voneinander" in md and "Projekt angelegt" in md


def test_detect_and_adopt_a_variant_2_project(pdir):
    found = detect(pdir)
    assert found["files"]["prd.md"] and found["files"]["design.json"] and found["files"]["structure.json"]
    assert found["step"] == 8
    s = adopt(pdir, approved=["A", "B"], by="anna")
    assert s.gate("A") == "freigegeben" and s.gate("B") == "freigegeben" and s.gate("E") == "offen"
    assert "übernommen" in s.data["gates"]["A"]["text"]
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_state.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.state'`

- [ ] **Step 3: Implementieren**

```python
"""Project state: status.json is the truth, STATUS.md is written from it (same table as variant 2)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

FILE = "status.json"
GATES = ("A", "B", "C", "D", "E")
ROWS = (1, 2, "A", 3, 4, "B", 5, "C", 6, "D", 7, 8, "E")
STEP_TITLES = {1: "Standard laden", 2: "Interview → PRD", 3: "Ist-Stand der Instanz", 4: "Struktur entwerfen",
               5: "Abgleich", 6: "Antrag gebaut", 7: "Lieferung geprüft", 8: "Struktur anlegen"}
GATE_TITLES = {"A": "PRD freigegeben", "B": "Struktur bestätigt", "C": "NEU geprüft", "D": "Antrag gesendet",
               "E": "Trockenlauf freigegeben"}
GATE_FILES = {"A": ["prd.md"], "B": ["design.json"], "C": ["gap-report.md", "spec.json"],
              "D": ["request/issue.md"], "E": ["structure.json"]}
# a file that exists means the project got at least this far (projects coming from variant 2)
STEP_OF_FILE = (("prd.md", 3), ("design.json", 5), ("gap-report.md", 6), ("spec.json", 7), ("structure.json", 8))


class NotApproval(ValueError):
    """The text is a change request, not an approval."""


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def is_approval(gate: str, text: str) -> bool:
    return bool(re.match(rf"\s*{gate}\s+(freigegeben|approved)\b", text or "", re.IGNORECASE))


def _today() -> str:
    return date.today().isoformat()


class State:
    def __init__(self, pdir: Path, data: dict):
        self.pdir = Path(pdir)
        self.data = data

    @classmethod
    def new(cls, pdir: Path) -> "State":
        return cls(pdir, {"version": 1, "step": 1, "steps": {}, "gates": {}, "provider": None, "size": None,
                          "precedent": None, "deviations": [], "notes": {}, "log": []})

    @classmethod
    def load(cls, pdir: Path) -> "State | None":
        path = Path(pdir) / FILE
        return cls(pdir, json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None

    def save(self) -> None:
        self.data["step"] = self.step
        (self.pdir / FILE).write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        (self.pdir / "STATUS.md").write_text(self.status_md(), encoding="utf-8")

    @property
    def step(self) -> int:
        """The first step that is neither done nor skipped (8 when everything is done)."""
        for n in range(1, 9):
            if self.data["steps"].get(str(n), {}).get("state") not in ("done", "skipped"):
                return n
        return 8

    def step_done(self, n: int, note: str = "", skipped: bool = False) -> None:
        self.data["steps"][str(n)] = {"state": "skipped" if skipped else "done", "date": _today(), "note": note}

    def approve(self, gate: str, by: str, text: str, variant: str | None = None) -> None:
        if not is_approval(gate, text):
            raise NotApproval(text)
        files = {rel: sha(self.pdir / rel) for rel in GATE_FILES[gate] if (self.pdir / rel).is_file()}
        self.data["gates"][gate] = {"state": "approved", "date": _today(), "by": by, "text": text.strip(),
                                    "variant": variant, "files": files}

    def skip_gate(self, gate: str, reason: str) -> None:
        self.data["gates"][gate] = {"state": "skipped", "date": _today(), "reason": reason}

    def stale_files(self, gate: str) -> list[str]:
        g = self.data["gates"].get(gate) or {}
        return [rel for rel, h in (g.get("files") or {}).items()
                if not (self.pdir / rel).is_file() or sha(self.pdir / rel) != h]

    def gate(self, gate: str) -> str:
        """offen | freigegeben | veraltet | entfällt"""
        g = self.data["gates"].get(gate)
        if not g:
            return "offen"
        if g["state"] == "skipped":
            return "entfällt"
        return "veraltet" if self.stale_files(gate) else "freigegeben"

    def deviate(self, setting: str, recommended: str, chosen: str, reason: str) -> None:
        self.data["deviations"].append({"setting": setting, "recommended": recommended, "chosen": chosen,
                                        "reason": reason, "date": _today()})

    def log(self, text: str) -> None:
        self.data["log"].append({"date": _today(), "text": text})

    def status_md(self) -> str:
        lines = [f"# Status: {self.pdir.name}", "",
                 "Geschrieben von der App aus `status.json`. Bitte nicht von Hand ändern.", "",
                 "| # | Schritt | Stand | Datum | Ergebnis / Notiz |", "|---|---|---|---|---|"]
        for row in ROWS:
            if isinstance(row, int):
                s = self.data["steps"].get(str(row), {})
                stand = {"done": "erledigt", "skipped": "entfällt"}.get(s.get("state"), "offen")
                lines.append(f"| {row} | {STEP_TITLES[row]} | {stand} | {s.get('date', '')} | {s.get('note', '')} |")
            else:
                g = self.data["gates"].get(row, {})
                note = f"„{g['text']}“ ({g.get('by', '')})" if g.get("text") else g.get("reason", "")
                lines.append(f"| ◆ {row} | {GATE_TITLES[row]} | {self.gate(row)} | {g.get('date', '')} | {note} |")
        if self.data["deviations"]:
            lines += ["", "## Abweichungen von Empfehlungen des Fachbereichs", ""]
            lines += [f"- {d['date']}: {d['setting']}: empfohlen {d['recommended']}, gewählt {d['chosen']}. {d['reason']}"
                      for d in self.data["deviations"]]
        lines += ["", "## Verlauf", ""] + [f"- {e['date']}: {e['text']}" for e in reversed(self.data["log"])]
        return "\n".join(lines) + "\n"


def detect(pdir: Path) -> dict:
    """For a project without status.json: which files are there, which step that suggests."""
    pdir = Path(pdir)
    files = {rel: (pdir / rel).is_file() for rel, _ in STEP_OF_FILE}
    step = max([n for rel, n in STEP_OF_FILE if files[rel]], default=1)
    return {"files": files, "step": step}


def adopt(pdir: Path, approved: list[str], by: str) -> State:
    """Take over a project from variant 2. The person says which checkpoints count as approved."""
    s = State.new(pdir)
    step = detect(pdir)["step"]
    for n in range(1, step):
        s.step_done(n, "übernommen aus Variante 2")
    for gate in approved:
        s.approve(gate, by=by, text=f"{gate} freigegeben (übernommen aus Variante 2)")
    s.log("Projekt aus Variante 2 übernommen")
    s.save()
    return s
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_state.py -q`
Expected: `13 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/state.py app/tests/test_state.py
git commit -m "app: project state with hashed approvals"
```

---

### Task 5: Anbieter-Schnittstelle und Abspiel-Anbieter

**Files:**
- Create: `app/bam_app/providers/__init__.py` (leer), `app/bam_app/providers/base.py`, `app/bam_app/providers/fake.py`
- Test: `app/tests/test_providers_base.py`

- [ ] **Step 1: Test schreiben**

```python
from bam_app.providers.base import ProviderError, RunResult, Task, scrub_env
from bam_app.providers.fake import FakeProvider, replay


def make_task(tmp_path, writable=("a.json", "sub/b.md")):
    work = tmp_path / "work"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=tuple(writable),
                tier="mittel", max_turns=30, max_cost=2.0, time_limit=900)


def test_replay_copies_only_the_writable_files(tmp_path):
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "a.json").write_text("{}", encoding="utf-8")
    (src / "sub" / "b.md").write_text("b", encoding="utf-8")
    (src / "other.txt").write_text("x", encoding="utf-8")
    task = make_task(tmp_path)
    p = FakeProvider(replay(src))
    r = p.run(task)
    assert r.ok and p.calls == [task] and p.probe().ready
    assert (task.out / "a.json").exists() and (task.out / "sub" / "b.md").read_text(encoding="utf-8") == "b"
    assert not (task.out / "other.txt").exists()


def test_handler_can_fail(tmp_path):
    p = FakeProvider(lambda task: RunResult(ok=False, error=ProviderError.LIMIT, message="Kontingent verbraucht"))
    r = p.run(make_task(tmp_path))
    assert not r.ok and r.error is ProviderError.LIMIT


def test_scrub_env_always_removes_the_openbis_token():
    env = {"OPENBIS_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "PATH": "p"}
    assert scrub_env(env, personal_account=False, key_vars=("ANTHROPIC_API_KEY",)) == {"ANTHROPIC_API_KEY": "k", "PATH": "p"}
    assert scrub_env(env, personal_account=True, key_vars=("ANTHROPIC_API_KEY",)) == {"PATH": "p"}
    assert env["OPENBIS_TOKEN"] == "t"  # the caller's dict is untouched
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_providers_base.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.providers'`

- [ ] **Step 3: Implementieren**

`app/bam_app/providers/__init__.py`: leere Datei.

`app/bam_app/providers/base.py`:

```python
"""What every AI provider looks like to the app. The result of a run is always files under out/."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol


class ProviderError(str, Enum):
    NOT_INSTALLED = "nicht_installiert"
    NOT_LOGGED_IN = "nicht_angemeldet"
    LIMIT = "limit"
    TIMEOUT = "zeit"
    ABORTED = "abbruch"
    OTHER = "sonstiges"


@dataclass(frozen=True)
class Task:
    id: str                    # task name, e.g. "struktur"
    part: str                  # label of the partial run, "" for a single run
    workdir: Path              # contains in/, out/ and AUFGABE.md
    instructions: Path         # AUFGABE.md
    writable: tuple[str, ...]  # file names allowed under out/
    tier: str                  # leicht | mittel | schwer; the adapter picks the model
    max_turns: int
    max_cost: float | None     # USD
    time_limit: int            # seconds

    @property
    def out(self) -> Path:
        return self.workdir / "out"

    @property
    def inp(self) -> Path:
        return self.workdir / "in"


@dataclass
class RunResult:
    ok: bool
    error: ProviderError | None = None
    message: str = ""
    cost: float | None = None
    log: Path | None = None


@dataclass
class Probe:
    ready: bool
    state: str          # bereit | nicht installiert | nicht angemeldet | Version zu alt
    detail: str = ""
    version: str = ""


class Provider(Protocol):
    id: str

    def probe(self) -> Probe: ...

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult: ...


def scrub_env(env: dict, personal_account: bool, key_vars: tuple[str, ...] = ()) -> dict:
    """Environment for a CLI subprocess: never the openBIS token; no API key when the personal login is meant."""
    drop = {"OPENBIS_TOKEN"} | (set(key_vars) if personal_account else set())
    return {k: v for k, v in env.items() if k not in drop}
```

`app/bam_app/providers/fake.py`:

```python
"""A provider without AI: a handler writes the files. For tests and demonstrations."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from .base import Probe, RunResult, Task


class FakeProvider:
    id = "fake"

    def __init__(self, handler: Callable[[Task], RunResult | None]):
        self.handler = handler
        self.calls: list[Task] = []

    def probe(self) -> Probe:
        return Probe(ready=True, state="bereit")

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        self.calls.append(task)
        result = self.handler(task)
        return result if isinstance(result, RunResult) else RunResult(ok=True, cost=0.0)


def replay(source: Path) -> Callable[[Task], None]:
    """Handler that copies the task's writable files from a folder with finished results."""

    def handler(task: Task) -> None:
        for rel in task.writable:
            src = Path(source) / rel
            if src.is_file():
                dst = task.out / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, dst)

    return handler
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_providers_base.py -q`
Expected: `3 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/providers app/tests/test_providers_base.py
git commit -m "app: provider interface and replay provider"
```

---

### Task 6: Neue Schemas und einfache Prüfer

**Files:**
- Create: `schemas/runde.schema.json`, `schemas/requirements.schema.json`, `schemas/befunde.schema.json`, `app/bam_app/validators.py`
- Test: `app/tests/test_validators_basic.py`

- [ ] **Step 1: Test schreiben**

```python
import json

import pytest

from bam_app import validators
from bam_app.validators import RunDirs


@pytest.fixture
def d(root, name, tmp_path):
    out = tmp_path / "work" / "out"
    out.mkdir(parents=True)
    return RunDirs(pdir=root / "projects" / name, work=tmp_path / "work", out=out)


def write(d, rel, data):
    path = d.out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_runde(d):
    write(d, "runde.json", {"fertig": False, "schritt": "02 Synthese",
                             "fragen": [{"id": "f1", "frage": "Welche Temperatur?"}]})
    assert validators.runde(d) == []
    write(d, "runde.json", {"fragen": [{"id": str(i), "frage": "Frage?"} for i in range(6)]})
    errors = validators.runde(d)
    assert any("fertig" in e for e in errors) and any("fragen" in e for e in errors)


def test_broken_json_is_one_clear_error(d):
    write(d, "runde.json", "{nicht json")
    assert validators.runde(d) == ["runde.json: kein gültiges JSON"]


def test_requirements(d):
    good = {"subject": {"name": "Batch//Charge"}, "series": {"definition": "one route"}, "domain_decisions": [],
            "new_objects": "nein",
            "workflow_steps": [{"no": "01", "name": "Weighing//Einwaage", "data_items": [], "equipment": [], "files": []}]}
    write(d, "requirements.json", good)
    assert validators.requirements(d) == []
    write(d, "requirements.json", {**good, "new_objects": "vielleicht"})
    assert any("new_objects" in e for e in validators.requirements(d))


def test_findings(d):
    write(d, "befunde.json", {"befunde": [{"art": "fehler", "stelle": "design.json: variants", "regel": "PRD §8",
                                             "text": "Entscheidung fehlt"}]})
    assert validators.findings(d) == []
    write(d, "befunde.json", {"befunde": [{"art": "schlimm", "stelle": "x", "regel": "y", "text": "z"}]})
    assert validators.findings(d)


def test_prd_from_the_fixture(d):
    (d.out / "prd.md").write_text((d.pdir / "prd.md").read_text(encoding="utf-8"), encoding="utf-8")
    write(d, "ablauf.md", "# Ablauf\n\n| Nr. | Schritt | Was |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n")
    assert validators.prd(d) == []
    write(d, "prd.md", "# PRD: <Titel> (<Fachbereich>)\n\n## 1. Ziel\n")
    errors = validators.prd(d)
    assert any("Abschnitt 3" in e for e in errors) and any("<Titel>" in e for e in errors)


def test_inventory_md(d):
    write(d, "inventory.md", "# Ist-Stand\n\n## Stand\n\n## Standard-Typen\n\n## Altbestand\n\n## Geräte\n\n## Vergebene Codes\n")
    assert validators.inventory_md(d) == []
    write(d, "inventory.md", "# Ist-Stand\n\n## Stand\n")
    assert validators.inventory_md(d) == ["inventory.md: Abschnitt „Standard-Typen“ fehlt",
                                          "inventory.md: Abschnitt „Altbestand“ fehlt",
                                          "inventory.md: Abschnitt „Geräte“ fehlt",
                                          "inventory.md: Abschnitt „Vergebene Codes“ fehlt"]
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_validators_basic.py -q`
Expected: FAIL mit `ImportError: cannot import name 'validators'`

- [ ] **Step 3: Schemas anlegen**

`schemas/runde.schema.json`:

```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "Eine Interview-Runde (Schritt 2, App)",
 "type": "object",
 "required": ["fertig", "fragen"],
 "properties": {
  "fertig": {"type": "boolean", "description": "true: alle Ablaufschritte und der Querschnitt sind geklärt"},
  "schritt": {"type": "string", "description": "Ablaufschritt dieser Runde, z. B. '02 Synthese / Synthesis'"},
  "verstanden": {"type": "string", "description": "Zusammenfassung der letzten Antworten in zwei, drei Sätzen"},
  "fragen": {
   "type": "array", "maxItems": 5,
   "items": {
    "type": "object", "required": ["id", "frage"],
    "properties": {
     "id": {"type": "string", "minLength": 1},
     "frage": {"type": "string", "minLength": 3},
     "vorschlag": {"type": "string", "description": "Antwortvorschlag der KI, wird als Vorschlag angezeigt"}
    }
   }
  }
 }
}
```

`schemas/requirements.schema.json`:

```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "Anforderungen aus dem PRD (Schritt 4, App)",
 "type": "object",
 "required": ["subject", "workflow_steps", "series", "domain_decisions", "new_objects"],
 "properties": {
  "subject": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string", "minLength": 1}}},
  "workflow_steps": {
   "type": "array", "minItems": 1,
   "items": {
    "type": "object", "required": ["no", "name", "data_items", "equipment", "files"],
    "properties": {
     "no": {"type": "string", "pattern": "^[0-9]{2}$"},
     "name": {"type": "string", "minLength": 1},
     "data_items": {"type": "array"},
     "equipment": {"type": "array"},
     "files": {"type": "array"}
    }
   }
  },
  "inventory": {"type": "array"},
  "series": {"type": "object"},
  "domain_decisions": {"type": "array"},
  "new_objects": {"enum": ["nein", "ja", "mehrfach"],
                  "description": "Entstehen unterwegs neue Objekte (Zwischenprodukte, Teilstücke)? mehrfach = an mehreren Stellen"}
 }
}
```

`schemas/befunde.schema.json`:

```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "Befunde einer Gegenprüfung (App)",
 "type": "object",
 "required": ["befunde"],
 "properties": {
  "befunde": {
   "type": "array",
   "items": {
    "type": "object", "required": ["art", "stelle", "regel", "text"],
    "properties": {
     "art": {"enum": ["fehler", "hinweis"]},
     "stelle": {"type": "string", "minLength": 1, "description": "Datei und Ort, z. B. 'design.json: object_types[0]'"},
     "regel": {"type": "string", "minLength": 1, "description": "verletzte Regel oder Angabe aus dem PRD"},
     "text": {"type": "string", "minLength": 3}
    }
   }
  }
 }
}
```

- [ ] **Step 4: Prüfer implementieren**

`app/bam_app/validators.py`:

```python
"""Checks for the result of an AI task. Each returns a list of problems in plain German (empty = fine)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import jsonschema

from . import backend

Errors = list[str]


@dataclass(frozen=True)
class RunDirs:
    pdir: Path   # the project
    work: Path   # work folder of the run
    out: Path    # candidate files


def _json(path: Path) -> tuple[object | None, Errors]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), []
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, [f"{path.name}: kein gültiges JSON"]


def _schema(path: Path, name: str) -> Errors:
    data, errors = _json(path)
    if errors:
        return errors
    sch = json.loads((backend.REPO / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    out = []
    for e in sorted(jsonschema.Draft202012Validator(sch).iter_errors(data), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(x) for x in e.absolute_path) or "(oben)"
        out.append(f"{path.name}: {where}: {e.message}")
    return out


def _headings(path: Path, headings: tuple[str, ...]) -> Errors:
    text = path.read_text(encoding="utf-8")
    return [f"{path.name}: Abschnitt „{h}“ fehlt" for h in headings
            if not re.search(rf"(?m)^#{{1,3}}\s*{re.escape(h)}\s*$", text)]


def runde(d: RunDirs) -> Errors:
    return _schema(d.out / "runde.json", "runde")


def requirements(d: RunDirs) -> Errors:
    return _schema(d.out / "requirements.json", "requirements")


def findings(d: RunDirs) -> Errors:
    return _schema(d.out / "befunde.json", "befunde")


def prd(d: RunDirs) -> Errors:
    errors = []
    text = (d.out / "prd.md").read_text(encoding="utf-8")
    errors += [f"prd.md: Abschnitt {n} fehlt (Vorlage: in/vorlage/prd.md)" for n in range(1, 9)
               if not re.search(rf"(?m)^##\s*{n}\.\s+\S", text)]
    errors += [f"prd.md: Platzhalter {p} ist noch nicht ersetzt" for p in ("<Titel>", "<Fachbereich>", "<Datum>") if p in text]
    row = r"(?m)^\|\s*\d{2}\s*\|"
    if not re.search(row, text):
        errors.append("prd.md: Abschnitt 3 braucht die Ablauftabelle mit mindestens einer Zeile „| 01 | …“")
    if not re.search(row, (d.out / "ablauf.md").read_text(encoding="utf-8")):
        errors.append("ablauf.md: die Tabelle braucht mindestens eine Zeile „| 01 | …“")
    return errors


def inventory_md(d: RunDirs) -> Errors:
    return _headings(d.out / "inventory.md", ("Stand", "Standard-Typen", "Altbestand", "Geräte", "Vergebene Codes"))
```

- [ ] **Step 5: Test laufen lassen**

Run: `python -m pytest app/tests/test_validators_basic.py -q`
Expected: `6 passed`

- [ ] **Step 6: Commit**

```bash
git add schemas/runde.schema.json schemas/requirements.schema.json schemas/befunde.schema.json app/bam_app/validators.py app/tests/test_validators_basic.py
git commit -m "app: schemas for interview round, requirements, findings; basic validators"
```

---

### Task 7: Prüfer für Struktur, Abgleich, Datenmodell, Antrag, Objektliste

**Files:**
- Modify: `app/bam_app/validators.py` (anhängen)
- Test: `app/tests/test_validators_project.py`

- [ ] **Step 1: Test schreiben**

```python
import json
import shutil

import pytest

from bam_app import backend, validators
from bam_app.validators import RunDirs

GAP = """# Abgleich

## NUTZEN

| Element | Art | Beleg | Auf der Instanz | Bemerkung |
|---|---|---|---|---|
| `EXPERIMENTAL_STEP.DLS` | Typ | bam_masterdata/datamodel/v0/activities.py:10 | vorhanden | |

## NEU

| Element | Art | Beleg | Auf der Instanz | Bemerkung |
|---|---|---|---|---|
| `SAMPLE.NANOPARTICLE_BATCH` | Typ | – | fehlt | |
| `EXPERIMENTAL_STEP.NANOPARTICLE_SYNTHESIS` | Typ | – | fehlt | |
{vocab_rows}

## Zusammenfassung

NUTZEN 1, NEU {n}
"""


@pytest.fixture
def d(root, name, tmp_path):
    out = tmp_path / "work" / "out"
    out.mkdir(parents=True)
    return RunDirs(pdir=root / "projects" / name, work=tmp_path / "work", out=out)


def gap_text(d, drop=None):
    design = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    codes = [v["code"] for v in design["vocabularies"] if v["code"] != drop]
    rows = "\n".join(f"| `{c}` | Vokabular | – | fehlt | |" for c in codes)
    return GAP.format(vocab_rows=rows, n=2 + len(codes))


def test_design_from_the_fixture(d):
    shutil.copy(d.pdir / "design.json", d.out / "design.json")
    (d.out / "design.md").write_text("# Struktur\n\n| Ablaufschritt | Objekt | Sektion | Dateien |\n|---|---|---|---|\n", encoding="utf-8")
    assert validators.design(d) == []


def test_design_without_recommendation(d):
    data = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    for v in data["variants"]:
        v["recommended"] = False
    (d.out / "design.json").write_text(json.dumps(data), encoding="utf-8")
    (d.out / "design.md").write_text("x", encoding="utf-8")
    assert any("recommended" in e for e in validators.design(d))


def test_structure_from_the_fixture_with_inventory(d, root, name, openbis):
    prj = backend.load_project(root, name)
    backend.bridge.write_json(prj["inventory"], backend.bridge.read_inventory(openbis, prj["instance"], prj["read_projects"]))
    shutil.copy(d.pdir / "structure.json", d.out / "structure.json")
    assert validators.structure(d) == []


def test_structure_without_space(d):
    data = json.loads((d.pdir / "structure.json").read_text(encoding="utf-8"))
    del data["space"]
    (d.out / "structure.json").write_text(json.dumps(data), encoding="utf-8")
    assert validators.structure(d)


def test_gap_report(d):
    (d.out / "gap-report.md").write_text(gap_text(d), encoding="utf-8")
    assert validators.gap_report(d) == []
    assert validators.gap_classes(gap_text(d))["NUTZEN"] == 1 and validators.needs_request(gap_text(d))


def test_gap_report_missing_element_and_missing_citation(d):
    design = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    dropped = design["vocabularies"][0]["code"]
    text = gap_text(d, drop=dropped).replace("bam_masterdata/datamodel/v0/activities.py:10", "siehe Katalog")
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    errors = validators.gap_report(d)
    assert any(dropped in e for e in errors) and any("Beleg" in e for e in errors)


def test_no_request_needed_when_everything_is_reused():
    text = "## NUTZEN\n\n| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n| `X` | Typ | a.py:1 | vorhanden | |\n\n## GERÄT FEHLT\n\n| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n| `/A/B/C` | Gerät | – | fehlt | |\n"
    assert not validators.needs_request(text)


def test_datamodel(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, "ImportError: kein Modul x"))
    assert validators.datamodel(d) == ["datamodel: Importtest gescheitert: ImportError: kein Modul x"]
    monkeypatch.setattr(backend, "export_spec", lambda dm: ({"object_types": [], "vocabularies": [], "extensions": []}, ""))
    monkeypatch.setattr(backend, "checker", lambda dm, scratch: {"ran": True, "errors": 2, "warnings": 0, "warning_texts": []})
    assert validators.datamodel(d) == ["datamodel: der checker meldet 2 Fehler (Protokoll: check/checker.log)"]
    monkeypatch.setattr(backend, "checker", lambda dm, scratch: {"ran": False, "reason": "not installed"})
    assert validators.datamodel(d) == []


def test_request_texts(d):
    (d.out / "request").mkdir()
    (d.out / "request" / "issue.md").write_text("## Summary\n\nFB 0.0 documents nanoparticle synthesis.\n", encoding="utf-8")
    (d.out / "request" / "mail.txt").write_text("Hallo Data-Store-Team,\n\n<Issue-Link>\n", encoding="utf-8")
    assert validators.request_texts(d) == []
    (d.out / "request" / "issue.md").write_text("## Summary\n\n<Fachbereich> documents <workflow>.\n", encoding="utf-8")
    assert validators.request_texts(d) == ["issue.md: Platzhalter <Fachbereich> ist noch nicht ersetzt",
                                           "issue.md: Platzhalter <workflow> ist noch nicht ersetzt"]


def test_followup_names_every_missing_item(d):
    backend.bridge.save_report(d.pdir, "check", {"ready": False, "warnings": [], "info": [], "missing": [
        {"kind": "type", "what": "SAMPLE.NANOPARTICLE_BATCH", "who": "admin"},
        {"kind": "equipment", "what": "/A/B/DLS_01", "who": "you"}]})
    (d.out / "request").mkdir()
    (d.out / "request" / "nachfrage.md").write_text("Es fehlt noch nichts.", encoding="utf-8")
    assert validators.followup(d) == ["nachfrage.md: SAMPLE.NANOPARTICLE_BATCH wird nicht genannt"]
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_validators_project.py -q`
Expected: FAIL mit `AttributeError: module 'bam_app.validators' has no attribute 'design'`

- [ ] **Step 3: Implementieren (an `validators.py` anhängen)**

Am Kopf der Datei `import shutil` ergänzen. Dann anhängen:

```python
CLASSES = ("NUTZEN", "ERWEITERN", "NEU", "NACHZIEHEN", "GERÄT FEHLT", "ALTBESTAND")
PLACEHOLDERS = ("<Fachbereich>", "<Thema>", "<Name>", "<workflow>", "<n>", "<Instanz>", "<instance>", "<date>",
                "<Ablauf/Projekt>", "<code>", "<file>", "<line>", "<CODE>")


def _scratch(d: RunDirs) -> tuple[Path, str]:
    """The project with the candidate files laid over it, as a tiny repo for tools that want one."""
    root, name = d.work / "check", d.pdir.name
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(d.pdir, root / "projects" / name, ignore=shutil.ignore_patterns(".work", ".lock", "review", "reports"))
    shutil.copytree(d.out, root / "projects" / name, dirs_exist_ok=True)
    return root, name


def design(d: RunDirs) -> Errors:
    root, name = _scratch(d)
    errors, _ = backend.check_project(root, name, ("design",), ("design",))
    return errors


def structure(d: RunDirs) -> Errors:
    root, name = _scratch(d)
    errors, _ = backend.check_project(root, name, ("structure",), ("structure",))
    inventories = sorted(d.pdir.glob("inventory_*.json"))
    if errors or not inventories:
        return errors
    inventory = json.loads(inventories[-1].read_text(encoding="utf-8"))
    rep = backend.bridge.check(inventory, None, json.loads((d.out / "structure.json").read_text(encoding="utf-8")))
    return [f"structure: {m['what']} ({m['kind']})" for m in rep["missing"] if m["who"] == "agent"]


def gap_classes(text: str) -> dict[str, int]:
    """Number of table rows per class. One table per class, first cell of the header row is 'Element'."""
    count, cur = {c: 0 for c in CLASSES}, None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1).upper() if m.group(1).upper() in count else None
        elif cur and line.startswith("|") and not re.match(r"^\|\s*(-|Element\b)", line):
            count[cur] += 1
    return count


def needs_request(text: str) -> bool:
    n = gap_classes(text)
    return bool(n["ERWEITERN"] or n["NEU"] or n["NACHZIEHEN"])


def gap_report(d: RunDirs) -> Errors:
    text = (d.out / "gap-report.md").read_text(encoding="utf-8")
    errors = []
    data = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    for item in data.get("object_types", []) + data.get("vocabularies", []):
        if item["code"] not in text:
            errors.append(f"gap-report.md: {item['code']} aus design.json kommt nicht vor")
    cur = None
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            cur = m.group(1).upper()
        elif cur in ("NUTZEN", "ERWEITERN") and line.startswith("|") and not re.match(r"^\|\s*(-|Element\b)", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) < 3 or not (".py:" in cells[2] or "UNCONFIRMED" in cells[2]):
                errors.append(f"gap-report.md: {cells[0]} ({cur}) braucht einen Beleg datei.py:zeile oder UNCONFIRMED")
    if not re.search(r"(?m)^##\s+Zusammenfassung\s*$", text):
        errors.append("gap-report.md: Abschnitt „Zusammenfassung“ fehlt")
    return errors


def datamodel(d: RunDirs) -> Errors:
    spec, err = backend.export_spec(d.out / "datamodel")
    if spec is None:
        return [f"datamodel: Importtest gescheitert: {err}"]
    res = backend.checker(d.out / "datamodel", d.work / "check")
    if res.get("ran") and res.get("errors"):
        return [f"datamodel: der checker meldet {res['errors']} Fehler (Protokoll: check/checker.log)"]
    return []


def request_texts(d: RunDirs) -> Errors:
    errors = []
    for rel in ("issue.md", "mail.txt"):
        text = (d.out / "request" / rel).read_text(encoding="utf-8")
        errors += [f"{rel}: Platzhalter {p} ist noch nicht ersetzt" for p in PLACEHOLDERS if p in text]
    return errors


def followup(d: RunDirs) -> Errors:
    reports = sorted((d.pdir / "reports").glob("check_*.json"))
    if not reports:
        return ["nachfrage.md: keine Prüfung unter reports/ gefunden"]
    missing = json.loads(reports[-1].read_text(encoding="utf-8"))["missing"]
    text = (d.out / "request" / "nachfrage.md").read_text(encoding="utf-8")
    return [f"nachfrage.md: {m['what']} wird nicht genannt" for m in missing if m["who"] == "admin" and m["what"] not in text]
```

`<Issue-Link>` steht absichtlich nicht in `PLACEHOLDERS`: Den Link trägt die Person bei Prüfpunkt D ein.

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_validators_project.py -q`
Expected: `10 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/validators.py app/tests/test_validators_project.py
git commit -m "app: validators for design, structure, gap report, datamodel, request"
```

---

### Task 8: `sizing.py`, Größe des Projekts

**Files:**
- Create: `app/bam_app/sizing.py`
- Test: `app/tests/test_sizing.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import sizing


def req(steps, values_per_step, new="nein"):
    return {"new_objects": new,
            "workflow_steps": [{"no": f"{i:02d}", "data_items": [{}] * values_per_step} for i in range(1, steps + 1)]}


@pytest.mark.parametrize("steps,per_step,new,expected", [
    (6, 4, "nein", "klein"),       # 6 steps, 24 values
    (7, 1, "nein", "mittel"),      # 7 steps
    (5, 6, "nein", "mittel"),      # 30 values
    (15, 5, "nein", "mittel"),     # 15 steps, 75 values
    (16, 1, "nein", "groß"),       # 16 steps
    (9, 9, "nein", "groß"),        # 81 values
    (3, 2, "ja", "mittel"),        # new objects appear
    (3, 2, "mehrfach", "groß"),
])
def test_class_is_the_highest_of_the_criteria(steps, per_step, new, expected):
    size = sizing.measure(req(steps, per_step, new))
    assert size["class"] == expected and size["steps"] == steps and size["values"] == steps * per_step
    assert size["new_objects"] == new and size["set_by"] == "app" and size["measured"] == expected


def test_person_may_move_one_class():
    size = sizing.measure(req(7, 1))
    up = sizing.adjust(size, +1)
    assert up["class"] == "groß" and up["set_by"] == "person" and up["measured"] == "mittel"
    assert sizing.adjust(up, +1)["class"] == "groß"            # not beyond the scale
    assert sizing.adjust(size, -1)["class"] == "klein"
    back = sizing.adjust(up, -1)
    assert back["class"] == "mittel" and back["set_by"] == "app"


def test_never_more_than_one_class_away_from_the_count():
    small = sizing.measure(req(3, 2))
    one_up = sizing.adjust(small, +1)
    assert one_up["class"] == "mittel"
    with pytest.raises(ValueError):
        sizing.adjust(one_up, +1)                              # "groß" would be two classes above the counted "klein"
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_sizing.py -q`
Expected: FAIL mit `ImportError: cannot import name 'sizing'`

- [ ] **Step 3: Implementieren**

```python
"""How big a project is: counted from requirements.json, without AI (spec section 5.1)."""

from __future__ import annotations

ORDER = ("klein", "mittel", "groß")
BOUNDS = {"steps": (6, 15), "values": (25, 80)}   # up to first: klein, up to second: mittel, above: groß
NEW_OBJECTS = {"nein": 0, "ja": 1, "mehrfach": 2}


def _rank(n: int, bounds: tuple[int, int]) -> int:
    return 0 if n <= bounds[0] else 1 if n <= bounds[1] else 2


def measure(requirements: dict) -> dict:
    steps = requirements.get("workflow_steps") or []
    values = sum(len(s.get("data_items") or []) for s in steps)
    new = requirements.get("new_objects", "nein")
    rank = max(_rank(len(steps), BOUNDS["steps"]), _rank(values, BOUNDS["values"]), NEW_OBJECTS[new])
    return {"class": ORDER[rank], "measured": ORDER[rank], "steps": len(steps), "values": values,
            "new_objects": new, "set_by": "app"}


def adjust(size: dict, direction: int) -> dict:
    """The person moves the class by one. Never more than one class away from what was measured."""
    measured = ORDER.index(size["measured"])
    target = min(max(ORDER.index(size["class"]) + direction, 0), len(ORDER) - 1)
    if abs(target - measured) > 1:
        raise ValueError("Die Größe lässt sich nur um eine Klasse gegenüber der gezählten ändern.")
    return {**size, "class": ORDER[target], "set_by": "person" if target != measured else "app"}
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_sizing.py -q`
Expected: `10 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/sizing.py app/tests/test_sizing.py
git commit -m "app: project size from counted steps, values and new objects"
```

---

### Task 9: `tiers.py`, Aufwand je Aufgabe und Größe

**Files:**
- Create: `app/bam_app/tiers.py`
- Test: `app/tests/test_tiers.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import tiers


@pytest.mark.parametrize("task,size,expected", [
    ("interview_runde", "groß", "leicht"), ("prd", "klein", "mittel"), ("prd", "mittel", "mittel"),
    ("abgleich", "groß", "schwer"), ("objektliste", "groß", "schwer"), ("struktur", "klein", "schwer")])
def test_tier(task, size, expected):
    assert tiers.tier(task, size) == expected


def test_limits_scale_with_size():
    assert tiers.limits("mittel", "klein") == (30, 2.0, 900)
    assert tiers.limits("mittel", "mittel") == (45, 3.0, 1350)
    assert tiers.limits("schwer", "groß") == (180, 18.0, 5400)


@pytest.mark.parametrize("task,size,review,split", [
    ("struktur", "klein", False, False), ("struktur", "mittel", True, False), ("struktur", "groß", True, True),
    ("abgleich", "mittel", False, False), ("abgleich", "groß", True, False),
    ("datenmodell", "groß", True, True), ("objektliste", "groß", False, True), ("prd", "groß", False, False)])
def test_review_and_split(task, size, review, split):
    assert tiers.needs_review(task, size) is review and tiers.is_split(task, size) is split


def test_unknown_task_is_an_error():
    with pytest.raises(KeyError):
        tiers.tier("gibt_es_nicht", "klein")
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_tiers.py -q`
Expected: FAIL mit `ImportError: cannot import name 'tiers'`

- [ ] **Step 3: Implementieren**

```python
"""How much AI a task gets: tier of the task (fixed) x size of the project (measured). Spec section 5.1."""

from __future__ import annotations

TIERS = ("leicht", "mittel", "schwer")
BASE = {
    "interview_runde": "leicht", "inventar_auswertung": "leicht", "antragstexte": "leicht", "nachfrage": "leicht",
    "prd": "mittel", "anforderungen": "mittel", "abgleich": "mittel", "objektliste": "mittel",
    "struktur": "schwer", "datenmodell": "schwer",
}
LIMITS = {"leicht": (15, 0.5, 300), "mittel": (30, 2.0, 900), "schwer": (60, 6.0, 1800)}  # turns, USD, seconds
FACTOR = {"klein": 1.0, "mittel": 1.5, "groß": 3.0}
REVIEW = {"klein": frozenset(), "mittel": frozenset({"struktur"}),
          "groß": frozenset({"struktur", "abgleich", "datenmodell"})}
SPLIT = frozenset({"struktur", "datenmodell", "objektliste"})


def tier(task_id: str, size: str) -> str:
    base = BASE[task_id]
    return "schwer" if size == "groß" and base == "mittel" else base


def limits(tier_name: str, size: str) -> tuple[int, float, int]:
    turns, cost, seconds = LIMITS[tier_name]
    f = FACTOR[size]
    return int(turns * f), round(cost * f, 2), int(seconds * f)


def needs_review(task_id: str, size: str) -> bool:
    return task_id in REVIEW[size]


def is_split(task_id: str, size: str) -> bool:
    return size == "groß" and task_id in SPLIT
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_tiers.py -q`
Expected: `16 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/tiers.py app/tests/test_tiers.py
git commit -m "app: tiers, limits, review and split per task and project size"
```

---

### Task 10: `profile.py`, Fachbereichsprofil lesen

**Files:**
- Create: `app/bam_app/profile.py`
- Test: `app/tests/test_profile.py`

- [ ] **Step 1: Test schreiben**

```python
import shutil

import pytest
import yaml

from bam_app import profile as profiles
from bam_app.state import State
from bam_app.workspace import Workspace

PROFILE = {
    "division": "FB 0.0", "bam_oe": "TEST_OE", "maintainers": ["Anna Beispiel"],
    "recommendations": [{"key": "structure.patterns", "value": ["M3", "M4"],
                         "reason": "Charge entsteht aus der Synthese", "source": "synthese"}],
    "precedents": {"pin": ["synthese"], "hide": ["versteckt"]},
    "glossary": [{"de": "Charge", "en": "batch"}],
    "llm": {"allowed": ["fake"], "binding": True, "default": "fake", "models": {"api_anthropic": {"schwer": "claude-fable-5-2"}}},
}


@pytest.fixture
def ws(root, name):
    ws = Workspace(root)
    ws.profiles_dir.mkdir()
    (ws.profiles_dir / "fb00.yaml").write_text(yaml.safe_dump(PROFILE, allow_unicode=True), encoding="utf-8")
    for copy, gate_b in (("zweites", True), ("versteckt", True), ("unfertig", False)):
        shutil.copytree(ws.project_dir(name), ws.project_dir(copy))
        s = State.new(ws.project_dir(copy))
        if gate_b:
            s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
        s.save()
    (ws.project_dir(name) / "request").mkdir()
    (ws.project_dir(name) / "request" / "issue.md").write_text("# Issue\n", encoding="utf-8")   # checkpoint D covers it
    s = State.new(ws.project_dir(name))
    s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
    s.approve("D", by="anna", text="D freigegeben", note="gesendet: https://example.org/1")
    s.save()
    return ws


def test_profile_by_division(ws):
    p = profiles.for_division(ws, "fb 0.0")
    assert p.data["bam_oe"] == "TEST_OE"
    assert profiles.for_division(ws, "FB 9.9") is None


def test_precedents_pinned_first_hidden_and_unapproved_left_out(ws):
    p = profiles.for_division(ws, "FB 0.0")
    found = profiles.precedents(ws, "FB 0.0", p, exclude="neu")
    assert [x["project"] for x in found] == ["synthese", "zweites"]
    assert found[0]["pinned"] and found[0]["variant"] and found[0]["name_de"]
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0", None, exclude="zweites")] == ["synthese", "versteckt"]


def test_building_blocks_carry_their_status(ws):
    blocks = profiles.building_blocks(ws, "FB 0.0", exclude="zweites")
    by = {(b["code"], b["project"]): b["status"] for b in blocks["object_types"]}
    assert by[("SAMPLE.NANOPARTICLE_BATCH", "synthese")] == "beantragt"
    assert by[("SAMPLE.NANOPARTICLE_BATCH", "unfertig")] == "entwurf"
    assert all(b["project"] != "zweites" for b in blocks["object_types"])
    assert blocks["vocabularies"]


def test_binding_provider_list(ws):
    p = profiles.for_division(ws, "FB 0.0")
    assert profiles.provider_allowed(p, "fake") and not profiles.provider_allowed(p, "claude_cli")
    assert profiles.provider_allowed(None, "claude_cli")
    p.data["llm"]["binding"] = False
    assert profiles.provider_allowed(p, "claude_cli")
    assert profiles.model_overrides(p) == {"api_anthropic": {"schwer": "claude-fable-5-2"}}


def test_recommendations_as_text(ws):
    text = profiles.recommendations_md(profiles.for_division(ws, "FB 0.0"))
    assert "structure.patterns: M3, M4" in text and "Charge entsteht aus der Synthese" in text
    assert "Charge = batch" in text
    assert profiles.recommendations_md(None) == ""


def test_broken_files_of_others_are_skipped_not_fatal(ws, name):
    (ws.profiles_dir / "aaa_kaputt.yaml").write_text("division: [unclosed", encoding="utf-8")
    (ws.profiles_dir / "liste.yaml").write_text("- a\n- b\n", encoding="utf-8")
    (ws.profiles_dir / "ohne.yaml").write_text("bam_oe: X\n", encoding="utf-8")
    assert profiles.for_division(ws, "FB 0.0").data["bam_oe"] == "TEST_OE"
    assert profiles.problems(ws) == ["aaa_kaputt.yaml: nicht lesbar (kein gültiges YAML oder kein Objekt)",
                                     "liste.yaml: nicht lesbar (kein gültiges YAML oder kein Objekt)", "ohne.yaml: „division“ fehlt"]
    (ws.project_dir("zweites") / "design.json").write_text("{kaputt", encoding="utf-8")
    (ws.project_dir("versteckt") / "status.json").write_text('{"version": 1, "st', encoding="utf-8")
    (ws.project_dir("unfertig") / "project.yaml").write_text("division: [unclosed", encoding="utf-8")
    (ws.project_dir(name) / "spec.json").write_text("[]", encoding="utf-8")
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0")] == [name]
    blocks = profiles.building_blocks(ws, "FB 0.0")
    assert {b["project"] for b in blocks["object_types"]} == {"zweites", "versteckt"}
    assert {b["status"] for b in blocks["object_types"]} == {"entwurf"}


def test_binding_list_that_cannot_be_read_allows_nothing(ws):
    p = profiles.for_division(ws, "FB 0.0")
    for broken in ("fake", None, {"fake": True}):
        p.data["llm"] = {"binding": True, "allowed": broken}
        assert not profiles.provider_allowed(p, "fake"), broken
    p.data["llm"] = "kaputt"
    assert profiles.provider_allowed(p, "fake") and profiles.model_overrides(p) == {}
    p.data["llm"] = {"binding": "ja", "allowed": []}                # only a real true makes the list binding
    assert profiles.provider_allowed(p, "fake")


def test_malformed_recommendations_and_no_division(ws):
    p = profiles.for_division(ws, "FB 0.0")
    p.data["recommendations"] = ["text", {"value": 1}, {"key": "a.b", "value": None}, {"key": "c", "value": 3, "reason": "weil"}]
    p.data["glossary"] = [{"de": "Charge"}, "x", {"de": "Probe", "en": "specimen"}]
    text = profiles.recommendations_md(p)
    assert "- a.b: ." in text and "- c: 3. Grund: weil" in text and "Probe = specimen" in text and "Charge =" not in text
    p.data["recommendations"], p.data["glossary"] = "kaputt", None
    assert profiles.recommendations_md(p) == ""
    assert profiles.for_division(ws, "") is None and profiles.precedents(ws, "") == []
    assert profiles.building_blocks(ws, None) == {"object_types": [], "vocabularies": []}
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_profile.py -q`
Expected: FAIL mit `ImportError: cannot import name 'profile'`

- [ ] **Step 3: Implementieren**

```python
"""Division profile (profiles/<fb>.yaml): recommendations, earlier projects, building blocks. Read only here.

Profiles are edited by hand by the division's data steward, and projects by many people: nothing here trusts a file.
A broken profile or project is skipped (problems() names broken profiles); it never breaks someone else's project.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from .state import State, StateError
from .workspace import Workspace


@dataclass
class Profile:
    path: Path
    data: dict


def _norm(division) -> str:
    return "".join(str(division or "").casefold().split())


def _yaml(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _files(ws: Workspace) -> list[Path]:
    return sorted(ws.profiles_dir.glob("*.yaml")) if ws.profiles_dir.is_dir() else []


def _part(profile: Profile | None, key: str, kind: type = dict):
    """A section of the profile in the expected shape, else an empty one."""
    value = profile.data.get(key) if profile else None
    return value if isinstance(value, kind) else kind()


def problems(ws: Workspace) -> list[str]:
    """Profile files that cannot be used, for the person who maintains them."""
    out = []
    for path in _files(ws):
        data = _yaml(path)
        if data is None:
            out.append(f"{path.name}: nicht lesbar (kein gültiges YAML oder kein Objekt)")
        elif not _norm(data.get("division")):
            out.append(f"{path.name}: „division“ fehlt")
    return out


def for_division(ws: Workspace, division: str) -> Profile | None:
    if not _norm(division):
        return None
    for path in _files(ws):
        data = _yaml(path)
        if data is not None and _norm(data.get("division")) == _norm(division):
            return Profile(path, data)
    return None


def provider_allowed(profile: Profile | None, provider_id: str) -> bool:
    """Everything is allowed unless the profile makes its list binding. A binding list that cannot be read allows
    nothing: the list exists for data protection, so a mistake in it must not open the door."""
    llm = _part(profile, "llm")
    if llm.get("binding") is not True:
        return True
    allowed = llm.get("allowed")
    return isinstance(allowed, list) and provider_id in allowed


def model_overrides(profile: Profile | None) -> dict:
    models = _part(profile, "llm").get("models")
    return {k: v for k, v in models.items() if isinstance(v, dict)} if isinstance(models, dict) else {}


def recommendations_md(profile: Profile | None) -> str:
    lines = []
    for r in _part(profile, "recommendations", list):
        if not isinstance(r, dict) or not r.get("key"):
            continue
        value = r.get("value")
        value = ", ".join(map(str, value)) if isinstance(value, list) else str("" if value is None else value)
        reason = f" Grund: {r['reason']}" if r.get("reason") else ""
        source = f" (aus Projekt {r['source']})" if r.get("source") else ""
        lines.append(f"- {r['key']}: {value}.{reason}{source}")
    glossary = [g for g in _part(profile, "glossary", list) if isinstance(g, dict) and g.get("de") and g.get("en")]
    if glossary:
        lines += ["", "Feste Übersetzungen des Fachbereichs:"] + [f"- {g['de']} = {g['en']}" for g in glossary]
    if lines:
        lines = ["Empfehlungen, keine Vorschriften. Weicht das Ergebnis ab, die Abweichung im Ergebnis begründen.", ""] + lines
    return "\n".join(lines)


def _division_projects(ws: Workspace, division: str, exclude: str | None) -> list[tuple[str, dict, State | None]]:
    if not _norm(division):
        return []
    out = []
    for name in ws.project_names():
        if name == exclude:
            continue
        cfg = _yaml(ws.project_dir(name) / "project.yaml")
        if cfg is None or _norm(cfg.get("division")) != _norm(division):
            continue
        try:
            state = State.load(ws.project_dir(name))
        except StateError:
            state = None        # a damaged project is no model for others
        out.append((name, cfg, state))
    return out


def precedents(ws: Workspace, division: str, profile: Profile | None = None, exclude: str | None = None) -> list[dict]:
    """Earlier projects of the division whose structure was approved (checkpoint B). Pinned ones first."""
    prefs = _part(profile, "precedents")
    pin = prefs.get("pin") if isinstance(prefs.get("pin"), list) else []
    hide = prefs.get("hide") if isinstance(prefs.get("hide"), list) else []
    found = []
    for name, cfg, state in _division_projects(ws, division, exclude):
        if name in hide or state is None or state.gate("B") != "freigegeben":
            continue
        design = _json(ws.project_dir(name) / "design.json")
        if design is None:
            continue
        variants = design.get("variants") if isinstance(design.get("variants"), list) else []
        chosen = next((v for v in variants if isinstance(v, dict) and v.get("id") == design.get("variant")), {})
        found.append({"project": name, "title": str(cfg.get("title") or name), "variant": design.get("variant"),
                      "name_de": str(chosen.get("name_de") or ""), "summary_de": str(chosen.get("summary_de") or ""),
                      "shape": str(chosen.get("shape") or ""), "pinned": name in pin})
    return sorted(found, key=lambda x: (not x["pinned"], x["project"]))


def building_blocks(ws: Workspace, division: str, exclude: str | None = None) -> dict:
    """Types and vocabularies the division already drafted, requested or received (from the projects' spec.json)."""
    blocks: dict[str, list[dict]] = {"object_types": [], "vocabularies": []}
    for name, _cfg, state in _division_projects(ws, division, exclude):
        spec = _json(ws.project_dir(name) / "spec.json")
        if spec is None:
            continue
        if state and state.data["steps"].get("7", {}).get("state") == "done":
            status = "geliefert"
        elif state and state.gate("D") in ("freigegeben", "veraltet"):
            status = "beantragt"
        else:
            status = "entwurf"
        for kind in blocks:
            items = spec.get(kind) if isinstance(spec.get(kind), list) else []
            blocks[kind] += [{"code": x["code"], "description": str(x.get("description") or ""), "project": name, "status": status}
                             for x in items if isinstance(x, dict) and x.get("code")]
    return blocks
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_profile.py -q`
Expected: `8 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/profile.py app/tests/test_profile.py
git commit -m "app: division profile with precedents and building blocks"
```

---

### Task 11: `tasks.py`, ausführen, prüfen, korrigieren, übernehmen

**Files:**
- Create: `app/bam_app/tasks.py`
- Test: `app/tests/test_tasks.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import tasks
from bam_app.providers.base import ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, TaskSpec, run_task
from bam_app.workspace import Workspace


def check(d):
    return [] if "ok" in (d.out / "note.md").read_text(encoding="utf-8") else ["note.md: das Wort „ok“ fehlt"]


SPEC = TaskSpec(id="prd", inputs=("prd.md", "fehlt_vielleicht.md?", "@catalog"), outputs=("note.md",),
                optional_outputs=("extra/more.md",), check=check)


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("prd", "struktur", "objektliste", "gegenpruefung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Nichts erfinden.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, handler):
    ws = Workspace(root)
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=State.new(ws.project_dir(name)))


def writes(*texts):
    """Handler that writes note.md with the next text on every call."""
    queue = list(texts)

    def handler(task):
        (task.out / "note.md").write_text(queue.pop(0) if len(queue) > 1 else queue[0], encoding="utf-8")

    return handler


def test_success_is_taken_over(root, name):
    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 1 and res.errors == []
    assert (ctx.pdir / "note.md").read_text(encoding="utf-8") == "ok"
    task = ctx.provider.calls[0]
    assert (task.inp / "prd.md").exists() and (task.inp / "catalog.json").exists()
    assert not (task.inp / "fehlt_vielleicht.md").exists()
    text = task.instructions.read_text(encoding="utf-8")
    assert "Anweisung für prd." in text and "- out/note.md" in text and "- out/extra/more.md (nur wenn nötig)" in text
    assert "- in/prd.md" in text and "Nichts erfinden" in text
    assert (task.tier, task.max_turns, task.time_limit) == ("mittel", 30, 900)
    assert "prd: übernommen" in ctx.state.data["log"][-1]["text"] and (ctx.pdir / "status.json").exists()


def test_failed_check_goes_back_once_with_the_message(root, name):
    ctx = make_ctx(root, name, writes("falsch", "ok"))
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2
    second = ctx.provider.calls[1]
    assert "das Wort „ok“ fehlt" in (second.inp / "pruefung.md").read_text(encoding="utf-8")
    assert second.part == "Korrektur" and "in/pruefung.md" in second.instructions.read_text(encoding="utf-8")


def test_correction_starts_from_the_last_result(root, name):
    seen = []

    def handler(task):
        note = task.out / "note.md"
        seen.append(note.read_text(encoding="utf-8") if note.exists() else None)
        note.write_text("ok" if seen[-1] else "falsch", encoding="utf-8")

    assert run_task(make_ctx(root, name, handler), SPEC).ok
    assert seen == [None, "falsch"]


def test_gives_up_after_two_corrections_and_takes_nothing(root, name):
    ctx = make_ctx(root, name, writes("falsch"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 3 and res.errors == ["note.md: das Wort „ok“ fehlt"]
    assert not (ctx.pdir / "note.md").exists() and ctx.state.data["log"] == []


def test_foreign_files_are_dropped(root, name):
    def handler(task):
        (task.out / "note.md").write_text("ok", encoding="utf-8")
        (task.out / "evil.txt").write_text("x", encoding="utf-8")
        (task.out / "extra").mkdir()
        (task.out / "extra" / "more.md").write_text("mehr", encoding="utf-8")
        (task.out / "sub").mkdir()
        (task.out / "sub" / "evil.md").write_text("x", encoding="utf-8")

    ctx = make_ctx(root, name, handler)
    assert run_task(ctx, SPEC).ok
    assert (ctx.pdir / "extra" / "more.md").exists()
    assert not (ctx.pdir / "evil.txt").exists() and not (ctx.pdir / "sub").exists()
    assert not (ctx.provider.calls[0].out / "evil.txt").exists()


def test_missing_output_is_an_error(root, name):
    res = run_task(make_ctx(root, name, lambda task: None), SPEC)
    assert not res.ok and res.errors == ["note.md: Datei fehlt"] and res.runs == 3


def test_provider_failure_stops_at_once(root, name):
    ctx = make_ctx(root, name, lambda task: RunResult(ok=False, error=ProviderError.LIMIT, message="Kontingent verbraucht"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.provider_error is ProviderError.LIMIT and res.errors == ["Kontingent verbraucht"] and res.runs == 1


def test_missing_input_is_a_setup_problem_not_a_crash(root, name):
    spec = TaskSpec(id="prd", inputs=("gibt_es_nicht.md",), outputs=("note.md",))
    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, spec)
    assert not res.ok and res.setup_problem and res.runs == 0 and "gibt_es_nicht.md" in res.errors[0]
    assert ctx.provider.calls == []
    res = run_task(ctx, SPEC, extra={"vorprojekt/design.json": ctx.pdir / "fehlt.json"})
    assert res.setup_problem and "vorprojekt/design.json" in res.errors[0] and ctx.provider.calls == []


def test_provider_that_raises_is_a_failed_run(root, name):
    def boom(task):
        raise RuntimeError("Verbindung getrennt")

    res = run_task(make_ctx(root, name, boom), SPEC)
    assert not res.ok and res.provider_error is ProviderError.OTHER and res.runs == 1
    assert "Verbindung getrennt" in res.errors[0] and not res.setup_problem


def test_feedback_revises_the_existing_result(root, name):
    ctx = make_ctx(root, name, writes("ok"))
    (ctx.pdir / "note.md").write_text("alter Stand ok", encoding="utf-8")
    seen = {}

    def handler(task):
        seen["before"] = (task.out / "note.md").read_text(encoding="utf-8")
        seen["feedback"] = (task.inp / "feedback.md").read_text(encoding="utf-8")
        (task.out / "note.md").write_text("neuer Stand ok", encoding="utf-8")

    ctx.provider = FakeProvider(handler)
    assert run_task(ctx, SPEC, feedback="Abschnitt 3: Schritt 04 ergänzen").ok
    assert seen == {"before": "alter Stand ok", "feedback": "Abschnitt 3: Schritt 04 ergänzen"}
    assert "in/feedback.md" in ctx.provider.calls[0].instructions.read_text(encoding="utf-8")


def test_extra_inputs_and_repo_files(root, name):
    spec = TaskSpec(id="prd", inputs=("@repo:workflow/strukturmuster.md", "@repo:templates/prd.md=vorlage/prd.md"),
                    outputs=("note.md",))
    ctx = make_ctx(root, name, writes("ok"))
    assert run_task(ctx, spec, extra={"bausteine.json": {"object_types": []}, "notiz.md": "Hinweis"}).ok
    inp = ctx.provider.calls[0].inp
    assert (inp / "strukturmuster.md").exists() and (inp / "vorlage" / "prd.md").exists()
    assert (inp / "bausteine.json").read_text(encoding="utf-8").startswith("{") and (inp / "notiz.md").read_text(encoding="utf-8") == "Hinweis"


def test_check_that_cannot_run_is_not_sent_back_to_the_ai(root, name):
    from bam_app.validators import NotCheckable

    def check(d):
        raise NotCheckable("bam-masterdata ist nicht eingerichtet")

    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert not res.ok and res.setup_problem and res.runs == 1 and res.errors == ["bam-masterdata ist nicht eingerichtet"]
    assert not (ctx.pdir / "note.md").exists()


def test_provider_not_allowed_by_the_division(root, name):
    from bam_app.profile import ProviderRule

    ctx = make_ctx(root, name, writes("ok"))
    ctx.rule = ProviderRule(allowed=frozenset({"api_openai"}))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 0 and "nicht zu" in res.errors[0] and not res.setup_problem
    ctx.rule = ProviderRule(problem="Ein Fachbereichsprofil ist nicht lesbar (x.yaml).")
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 0 and res.setup_problem and "x.yaml" in res.errors[0]
    ctx.rule = ProviderRule(allowed=frozenset({"fake"}))
    assert run_task(ctx, SPEC).ok
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_tasks.py -q`
Expected: FAIL mit `ImportError: cannot import name 'tasks'`

- [ ] **Step 3: Implementieren**

```python
"""Run one AI task: build the work folder, call the provider, check, let it correct, take the files over.

The provider only ever sees projects/<name>/.work/<run>/ with in/ (copies), out/ (its result) and AUFGABE.md.
Nothing reaches the project before the checks pass.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import backend, tiers, validators
from . import profile as profiles
from .providers.base import Provider, ProviderError, RunResult, Task
from .state import State
from .validators import RunDirs
from .workspace import Workspace

PROMPTS = Path(__file__).resolve().parent / "prompts"
MAX_FIXES = 2
FIX_NOTE = ("Der letzte Stand hat die Prüfung nicht bestanden. Lesen Sie in/pruefung.md und beheben Sie genau diese "
            "Punkte. Der letzte Stand liegt bereits unter out/; ändern Sie nur, was nötig ist.")


@dataclass(frozen=True)
class Part:
    label: str = ""
    note: str = ""


@dataclass(frozen=True)
class TaskSpec:
    id: str
    inputs: tuple[str, ...]           # see _sources
    outputs: tuple[str, ...]          # project-relative, must exist after the run
    optional_outputs: tuple[str, ...] = ()
    check: Callable[[RunDirs], list[str]] = lambda d: []
    next_part: Callable[[Path, list[Path]], "Part | None"] | None = None   # (project dir, out dirs so far)

    @property
    def writable(self) -> tuple[str, ...]:
        return self.outputs + self.optional_outputs


@dataclass
class Ctx:
    ws: Workspace
    name: str
    provider: Provider
    state: State
    profile: profiles.Profile | None = None           # recommendations and glossary for the instructions
    rule: profiles.ProviderRule | None = None         # which providers the division allows (profiles.provider_rule)
    on_event: Callable | None = None

    @property
    def pdir(self) -> Path:
        return self.ws.project_dir(self.name)


@dataclass
class TaskResult:
    ok: bool = False
    errors: list[str] = field(default_factory=list)
    provider_error: ProviderError | None = None
    hints: list[dict] = field(default_factory=list)
    setup_problem: bool = False     # the check could not run at all: not the AI's fault, no correction run
    runs: int = 0
    cost: float = 0.0
    workdirs: list[Path] = field(default_factory=list)


def _sources(ctx: Ctx, spec: TaskSpec) -> list[tuple[Path, str, bool]]:
    """(source, name under in/, optional) per input.

    "prd.md"                        file of the project
    "inventory.md?"                 optional
    "@catalog"                      generated/catalog.json of the workspace -> in/catalog.json
    "@inventory"                    the project's inventory export -> in/inventory.json
    "@repo:workflow/x.md"           file of the app's repo -> in/x.md
    "@repo:templates/prd.md=a/b.md" same, under another name
    """
    out = []
    for item in spec.inputs:
        optional = item.endswith("?")
        item = item.rstrip("?")
        if item == "@catalog":
            out.append((ctx.ws.root / "generated" / "catalog.json", "catalog.json", optional))
        elif item == "@inventory":
            out.append((ctx.ws.load(ctx.name)["inventory"], "inventory.json", optional))
        elif item.startswith("@repo:"):
            src, _, rel = item[6:].partition("=")
            out.append((backend.REPO / src, rel or Path(src).name, optional))
        else:
            out.append((ctx.pdir / item, item, optional))
    return out


def _workdir(pdir: Path, task_id: str) -> Path:
    base = pdir / ".work"
    base.mkdir(exist_ok=True)
    work = base / f"{len(list(base.iterdir())) + 1:03d}-{task_id}-{datetime.now():%Y%m%d-%H%M%S}"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    return work


def _fill(ctx: Ctx, spec: TaskSpec, work: Path, extra: dict | None, feedback: str | None) -> None:
    for src, rel, optional in _sources(ctx, spec):
        if not src.is_file():
            if optional:
                continue
            raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
    for rel, content in (extra or {}).items():
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            if not content.is_file():
                raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
            shutil.copy(content, dst)
        else:
            dst.write_text(content if isinstance(content, str) else json.dumps(content, indent=1, ensure_ascii=False),
                           encoding="utf-8")
    if feedback:
        (work / "in" / "feedback.md").write_text(feedback, encoding="utf-8")


def _instructions(ctx: Ctx, spec: TaskSpec, part: Part, work: Path) -> str:
    def read(n: str) -> str:
        return (PROMPTS / n).read_text(encoding="utf-8").strip()

    files = sorted(p.relative_to(work).as_posix() for p in (work / "in").rglob("*") if p.is_file())
    lines = [f"# Aufgabe: {spec.id}" + (f" ({part.label})" if part.label else ""), "", read(f"{spec.id}.md"), ""]
    if part.note:
        lines += ["## Dieser Teil", "", part.note, ""]
    if (work / "in" / "feedback.md").exists():
        lines += ["## Änderungswünsche", "", "Die Person hat Änderungen verlangt: in/feedback.md. Der bisherige Stand "
                  "liegt unter out/. Ändern Sie nur, was verlangt ist.", ""]
    lines += ["## Regeln", "", read("_regeln.md"), ""]
    rec = profiles.recommendations_md(ctx.profile)
    if rec:
        lines += ["## Empfehlungen des Fachbereichs", "", rec, ""]
    lines += ["## Dateien", "", "Eingaben (nur lesen):", *[f"- {f}" for f in files], "",
              "Schreiben Sie genau diese Dateien:", *[f"- out/{o}" for o in spec.outputs],
              *[f"- out/{o} (nur wenn nötig)" for o in spec.optional_outputs], "",
              "Schreiben Sie nichts anderes und greifen Sie auf nichts außerhalb dieses Ordners zu.", ""]
    return "\n".join(lines)


def _drop_foreign(out: Path, writable: tuple[str, ...]) -> None:
    allowed = set(writable)
    for p in sorted(out.rglob("*"), reverse=True):   # children before their folders
        if p.is_file() and p.relative_to(out).as_posix() not in allowed:
            p.unlink()
        elif p.is_dir() and not any(p.iterdir()):
            p.rmdir()


def _run_once(ctx: Ctx, spec: TaskSpec, part: Part, tier: str, size: str, res: TaskResult, *,
              extra: dict | None = None, feedback: str | None = None, seed: Path | None = None,
              seed_project: bool = False) -> Path | None:
    """One provider run. Returns its out/ folder, or None when the provider failed (res says why)."""
    work = _workdir(ctx.pdir, spec.id)
    try:
        _fill(ctx, spec, work, extra, feedback)
    except FileNotFoundError as e:      # the project is not ready for this task: nothing a provider could do
        res.errors, res.setup_problem = [str(e)], True
        return None
    if seed is not None:
        shutil.copytree(seed, work / "out", dirs_exist_ok=True)
    elif seed_project:
        for rel in spec.writable:
            if (ctx.pdir / rel).is_file():
                (work / "out" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ctx.pdir / rel, work / "out" / rel)
    (work / "AUFGABE.md").write_text(_instructions(ctx, spec, part, work), encoding="utf-8")
    turns, cost, seconds = tiers.limits(tier, size)
    task = Task(id=spec.id, part=part.label, workdir=work, instructions=work / "AUFGABE.md", writable=spec.writable,
                tier=tier, max_turns=turns, max_cost=cost, time_limit=seconds)
    try:
        r = ctx.provider.run(task, ctx.on_event)
    except Exception as e:  # noqa: BLE001 - a failing adapter must not take the app down
        r = RunResult(ok=False, error=ProviderError.OTHER,
                      message=f"Der KI-Anbieter ist mit einem Fehler abgebrochen ({type(e).__name__}: {e}).")
    res.runs += 1
    res.workdirs.append(work)
    res.cost += r.cost or 0.0
    if not r.ok:
        res.provider_error = r.error or ProviderError.OTHER
        res.errors = [r.message or f"Der KI-Anbieter hat die Aufgabe nicht beendet ({res.provider_error.value})."]
        return None
    _drop_foreign(work / "out", spec.writable)
    return work / "out"


def run_task(ctx: Ctx, spec: TaskSpec, extra: dict | None = None, feedback: str | None = None) -> TaskResult:
    res = TaskResult()
    if ctx.rule is not None and ctx.rule.problem:      # the rule cannot be determined: fail closed, and say why
        res.errors, res.setup_problem = [ctx.rule.problem], True
        return res
    if ctx.rule is not None and not ctx.rule.permits(ctx.provider.id):
        res.errors = [f"Der Fachbereich lässt den KI-Anbieter „{ctx.provider.id}“ nicht zu."]
        return res
    size = (ctx.state.data.get("size") or {}).get("class", "klein")
    tier = tiers.tier(spec.id, size)
    outs: list[Path] = []
    out = _run_once(ctx, spec, Part(), tier, size, res, extra=extra, feedback=feedback, seed_project=bool(feedback))
    if out is None:
        return res
    outs.append(out)
    fixes = 0
    while True:
        final = outs[-1]
        errors = [f"{o}: Datei fehlt" for o in spec.outputs if not (final / o).is_file()]
        if not errors:
            try:
                errors = spec.check(RunDirs(pdir=ctx.pdir, work=final.parent, out=final))
            except validators.NotCheckable as e:      # the check itself cannot run: no correction run can help
                res.errors, res.setup_problem = [str(e)], True
                return res
        if not errors:
            break
        if fixes == MAX_FIXES:
            res.errors = errors
            return res
        fixes += 1
        out = _run_once(ctx, spec, Part("Korrektur", FIX_NOTE), tier, size, res, feedback=feedback, seed=final,
                        extra={**(extra or {}), "pruefung.md": "\n".join(f"- {e}" for e in errors)})
        if out is None:
            return res
        outs.append(out)
    for rel in spec.writable:
        if (final / rel).is_file():
            (ctx.pdir / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(final / rel, ctx.pdir / rel)
    res.ok = True
    ctx.state.log(f"{spec.id}: übernommen nach {res.runs} {'Lauf' if res.runs == 1 else 'Läufen'}")
    ctx.state.save()
    return res
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_tasks.py -q`
Expected: `13 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/tasks.py app/tests/test_tasks.py
git commit -m "app: task engine with checks, corrections and takeover"
```

---

### Task 12: Zerlegung in Teilläufe bei großen Projekten

**Files:**
- Modify: `app/bam_app/tasks.py` (Funktion `run_task`)
- Test: `app/tests/test_tasks_split.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import tasks
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, Part, TaskSpec, run_task
from bam_app.workspace import Workspace

LABELS = ("Gerüst", "Serie A", "Serie B")


def next_part(pdir, outs):
    return Part(LABELS[len(outs)], f"Nur {LABELS[len(outs)]} bearbeiten.") if len(outs) < len(LABELS) else None


SPEC = TaskSpec(id="objektliste", inputs=("prd.md",), outputs=("liste.md",), next_part=next_part)


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    (folder / "objektliste.md").write_text("Anweisung.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Regel.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def appends(task):
    """Adds one line per run to whatever is already under out/."""
    path = task.out / "liste.md"
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(before + f"{task.part or 'alles'}\n", encoding="utf-8")


def make_ctx(root, name, size):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(appends), state=state)


def test_large_project_runs_the_parts_in_order_and_carries_the_result(root, name):
    ctx = make_ctx(root, name, "groß")
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 3
    assert [t.part for t in ctx.provider.calls] == list(LABELS)
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "Gerüst\nSerie A\nSerie B\n"
    text = ctx.provider.calls[1].instructions.read_text(encoding="utf-8")
    assert "(Serie A)" in text and "Nur Serie A bearbeiten." in text
    assert ctx.provider.calls[0].tier == "schwer"          # "mittel" tasks run one tier higher in large projects
    assert ctx.provider.calls[0].max_turns == 180


@pytest.mark.parametrize("size", ["klein", "mittel"])
def test_smaller_projects_are_one_run(root, name, size):
    ctx = make_ctx(root, name, size)
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 1 and ctx.provider.calls[0].part == ""
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "alles\n"
    assert ctx.provider.calls[0].tier == "mittel"


def test_feedback_is_never_split(root, name):
    ctx = make_ctx(root, name, "groß")
    (ctx.pdir / "liste.md").write_text("a\nb\n", encoding="utf-8")
    res = run_task(ctx, SPEC, feedback="bitte eine Zeile ergänzen")
    assert res.ok and res.runs == 1 and ctx.provider.calls[0].part == ""
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "a\nb\nalles\n"
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_tasks_split.py -q`
Expected: `test_large_project_runs_the_parts_in_order_and_carries_the_result` FAIL mit `assert 1 == 3` (es läuft nur ein Lauf ohne Teile); die drei anderen Tests bestehen schon.

- [ ] **Step 3: Implementieren**

In `run_task` diese Zeilen

```python
    outs: list[Path] = []
    out = _run_once(ctx, spec, Part(), tier, size, res, extra=extra, feedback=feedback, seed_project=bool(feedback))
    if out is None:
        return res
    outs.append(out)
    fixes = 0
```

ersetzen durch

```python
    split = spec.next_part is not None and tiers.is_split(spec.id, size) and not feedback
    outs: list[Path] = []
    part = spec.next_part(ctx.pdir, outs) if split else Part()
    while part is not None:
        out = _run_once(ctx, spec, part, tier, size, res, extra=extra, feedback=feedback,
                        seed=outs[-1] if outs else None, seed_project=bool(feedback))
        if out is None:
            return res
        outs.append(out)
        part = spec.next_part(ctx.pdir, outs) if split else None
    fixes = 0
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_tasks_split.py app/tests/test_tasks.py -q`
Expected: `17 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/tasks.py app/tests/test_tasks_split.py
git commit -m "app: split large tasks into partial runs"
```

---

### Task 13: Gegenprüfung

**Files:**
- Modify: `app/bam_app/tasks.py`
- Test: `app/tests/test_tasks_review.py`

- [ ] **Step 1: Test schreiben**

```python
import json

import pytest

from bam_app import tasks
from bam_app.providers.base import ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, TaskSpec, run_task
from bam_app.workspace import Workspace

SPEC = TaskSpec(id="struktur", inputs=("prd.md",), outputs=("entwurf.md",))
FEHLER = {"art": "fehler", "stelle": "entwurf.md: Zeile 1", "regel": "PRD §8", "text": "Entscheidung fehlt"}
HINWEIS = {"art": "hinweis", "stelle": "entwurf.md", "regel": "P4", "text": "Schritte 03 und 04 ließen sich bündeln"}


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("struktur", "gegenpruefung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Regel.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, size, findings):
    """findings: what the review writes; a list, or a string for broken output, or a RunResult for a failure."""

    def handler(task):
        if task.id == "gegenpruefung":
            if isinstance(findings, RunResult):
                return findings
            text = findings if isinstance(findings, str) else json.dumps({"befunde": findings})
            (task.out / "befunde.json").write_text(text, encoding="utf-8")
        else:
            (task.out / "entwurf.md").write_text(f"Entwurf {task.part}".strip(), encoding="utf-8")
        return None

    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state)


def ids(ctx):
    return [(t.id, t.part) for t in ctx.provider.calls]


def test_no_review_in_small_projects(root, name):
    ctx = make_ctx(root, name, "klein", [FEHLER])
    assert run_task(ctx, SPEC).ok and ids(ctx) == [("struktur", "")]


def test_error_finding_triggers_exactly_one_correction(root, name):
    ctx = make_ctx(root, name, "mittel", [FEHLER, HINWEIS])
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 3
    assert ids(ctx) == [("struktur", ""), ("gegenpruefung", "zu struktur"), ("struktur", "Korrektur")]
    fix = ctx.provider.calls[2]
    assert "Gegenprüfung: entwurf.md: Zeile 1: Entscheidung fehlt (Regel: PRD §8)" in (fix.inp / "pruefung.md").read_text(encoding="utf-8")
    assert res.hints == [HINWEIS] and ctx.state.data["notes"]["struktur"] == [HINWEIS]
    assert (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "Entwurf Korrektur"


def test_hint_only_changes_nothing(root, name):
    ctx = make_ctx(root, name, "mittel", [HINWEIS])
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2 and res.hints == [HINWEIS]
    assert (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "Entwurf"


def test_review_sees_inputs_result_and_the_checked_instruction(root, name):
    ctx = make_ctx(root, name, "mittel", [])
    run_task(ctx, SPEC)
    review = ctx.provider.calls[1]
    assert (review.inp / "prd.md").exists() and (review.inp / "ergebnis" / "entwurf.md").exists()
    assert (review.inp / "aufgabe_geprueft.md").read_text(encoding="utf-8") == "Anweisung für struktur."
    assert review.writable == ("befunde.json",) and review.tier == "schwer"


def test_broken_review_output_becomes_a_hint(root, name):
    ctx = make_ctx(root, name, "mittel", "{kaputt")
    res = run_task(ctx, SPEC)
    assert res.ok and res.hints[0]["art"] == "hinweis" and "kein gültiges Ergebnis" in res.hints[0]["text"]


def test_provider_failure_in_the_review_takes_nothing_over(root, name):
    ctx = make_ctx(root, name, "mittel", RunResult(ok=False, error=ProviderError.TIMEOUT, message="Zeit abgelaufen"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.provider_error is ProviderError.TIMEOUT and not (ctx.pdir / "entwurf.md").exists()
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_tasks_review.py -q`
Expected: `test_no_review_in_small_projects` besteht, die übrigen fünf FAIL (z. B. `assert 1 == 3`)

- [ ] **Step 3: Implementieren**

Nach `_run_once` einfügen:

```python
REVIEW = TaskSpec(id="gegenpruefung", inputs=(), outputs=("befunde.json",), check=validators.findings)


def _review(ctx: Ctx, spec: TaskSpec, final: Path, tier: str, size: str, res: TaskResult) -> tuple[list[str], list[dict]] | None:
    """A second run with a fresh context reads inputs and result and writes findings only.

    Returns (errors, hints), or None when the provider failed.
    """
    last_in = final.parent / "in"
    files: dict = {f.relative_to(last_in).as_posix(): f for f in last_in.rglob("*")
                   if f.is_file() and f.name not in ("pruefung.md", "feedback.md")}
    files.update({f"ergebnis/{f.relative_to(final).as_posix()}": f for f in final.rglob("*") if f.is_file()})
    files["aufgabe_geprueft.md"] = PROMPTS / f"{spec.id}.md"
    out = _run_once(ctx, REVIEW, Part(f"zu {spec.id}"), tier, size, res, extra=files)
    if out is None:
        return None
    if not (out / "befunde.json").is_file() or REVIEW.check(RunDirs(pdir=ctx.pdir, work=out.parent, out=out)):
        return [], [{"art": "hinweis", "stelle": "", "regel": "",
                     "text": "Die Gegenprüfung lieferte kein gültiges Ergebnis und wurde nicht berücksichtigt."}]
    found = json.loads((out / "befunde.json").read_text(encoding="utf-8"))["befunde"]
    errors = [f"Gegenprüfung: {b['stelle']}: {b['text']} (Regel: {b['regel']})" for b in found if b["art"] == "fehler"]
    return errors, [b for b in found if b["art"] == "hinweis"]
```

In `run_task` diese Zeilen

```python
    fixes = 0
    while True:
        final = outs[-1]
        errors = [f"{o}: Datei fehlt" for o in spec.outputs if not (final / o).is_file()]
        if not errors:
            try:
                errors = spec.check(RunDirs(pdir=ctx.pdir, work=final.parent, out=final))
            except validators.NotCheckable as e:      # the check itself cannot run: no correction run can help
                res.errors, res.setup_problem = [str(e)], True
                return res
        if not errors:
            break
```

ersetzen durch

```python
    fixes, reviewed = 0, False
    while True:
        final = outs[-1]
        errors = [f"{o}: Datei fehlt" for o in spec.outputs if not (final / o).is_file()]
        if not errors:
            try:
                errors = spec.check(RunDirs(pdir=ctx.pdir, work=final.parent, out=final))
            except validators.NotCheckable as e:      # the check itself cannot run: no correction run can help
                res.errors, res.setup_problem = [str(e)], True
                return res
        if not errors and not reviewed and tiers.needs_review(spec.id, size):
            reviewed = True   # once per task: after a correction only the deterministic checks run again
            verdict = _review(ctx, spec, final, tier, size, res)
            if verdict is None:
                return res
            errors, res.hints = verdict
        if not errors:
            break
```

und am Ende von `run_task` vor `ctx.state.log(...)` einfügen:

```python
    if res.hints:
        ctx.state.data["notes"][spec.id] = res.hints
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_tasks_review.py app/tests/test_tasks_split.py app/tests/test_tasks.py -q`
Expected: `23 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/tasks.py app/tests/test_tasks_review.py
git commit -m "app: independent review run for medium and large projects"
```

### Nacharbeit zu Task 11 bis 13 (nach der Qualitätsprüfung)

Die Qualitätsprüfung hat `app/bam_app/tasks.py` in der Fassung der Tasks 11 bis 13 zurückgewiesen. Das Modul wurde als
Ganzes ersetzt (Commit `e2b2c64`). **Maßgeblich ist die Datei im Repository, nicht mehr die Codeblöcke oben.** Die
Schnittstelle (`Part`, `TaskSpec`, `Ctx`, `TaskResult`, `run_task`) ist unverändert. Geändert hat sich:

| Befund | Jetzt |
|---|---|
| Verknüpfungen im Arbeitsordner (Windows-Junction, symbolischer Link) wurden verfolgt; die App hätte Dateien außerhalb von `out/` gelöscht oder von dort übernommen | `_is_link`, `_files`, `_clean_out`: Verknüpfungen werden nie verfolgt und unverfolgt entfernt |
| Übernahme mehrerer Dateien war nicht „alles oder nichts“ | `_Takeover`: erst alle Dateien als `<name>.neu` daneben, dann tauschen mit `<name>.alt` als Rückweg; schlägt etwas fehl (auch das Speichern des Status), stehen Dateien und Status wie vorher |
| Optionale Ausgaben eines älteren Ergebnisses blieben liegen | Bei der Übernahme entfernt, wenn das neue Ergebnis sie nicht enthält |
| Gegenprüfung las die Eingaben aus dem Ordner des geprüften Laufs (den der Anbieter ändern kann) | Eingaben werden aus den Quellen neu aufgebaut |
| Gegenprüfung kannte den Änderungswunsch der Person nicht | `in/aenderungswunsch.md` und ein Hinweis in `AUFGABE.md` |
| Abbrüche: BOM in `befunde.json`, Anbieter löscht `out/`, `next_part` liefert sofort `None`, Prüfung wirft eine andere Ausnahme, Namensgleichheit von Arbeitsordnern | Alle Fälle enden in einem `TaskResult`; `setup_problem`, wenn es nicht an der KI liegt |
| Keine Obergrenze für Teilläufe | `MAX_PARTS` (zuerst 12, mit Task 14 auf 40 angehoben: ein Teil je Objekttyp oder Serie) |
| Alte Hinweise der Gegenprüfung blieben im Status | Nach einer Gegenprüfung ohne Hinweise gelöscht |

Arbeitsordner heißen jetzt `.work/<NNN>-<Aufgabe, höchstens 12 Zeichen>` und enthalten zusätzlich `lauf.json`
(Aufgabe, Teil, Stufe, Anbieter, Beginn). Die Regressionstests stehen in `app/tests/test_tasks_safety.py`.

Die Nachprüfung fand einen weiteren Weg derselben Art und einige kleinere Punkte; Commit `e50179e` schließt sie:

| Befund | Jetzt |
|---|---|
| Die Prüfungen schreiben in `<Arbeitsordner>/check`; lag dort eine Verknüpfung, schrieb die Prüfung ins Projekt | `_strip_links` entfernt nach jedem Lauf alle Verknüpfungen im ganzen Arbeitsordner; `_check_dirs` legt `check` vor jeder Prüfung neu an |
| Ein Zurücksetzen, das selbst scheitert, blieb unbemerkt | `rollback()` meldet, was nicht zurückgesetzt wurde; die Meldung nennt Dateien und den Ort des alten Stands |
| Reste `.alt`/`.neu` einer abgebrochenen Übernahme | `_leftovers`: Die Aufgabe hält an, bevor ein Anbieter aufgerufen wird |
| Status nach Fehlschlag neu gespeichert (verschob den falschen Stand in `status.json.bak`) | `_StateFiles`: die drei Statusdateien werden Byte für Byte zurückgeschrieben |
| Andere Ausnahmen als `OSError`, Unterbrechung (Strg+C) | Auch dann wird zurückgesetzt; `run_task` wirft nur noch bei einer Unterbrechung |
| Harte Links in `out/`, Namensgleichheit bis auf Groß-/Kleinschreibung, unbekannte Projektgröße, Ergebnis ändert sich nach der Prüfung | Jeweils abgefangen (`_clean_out`, `_has_exact`, Größenprüfung, erneute Prüfung in `_Takeover.apply`) |

Für Plan 1c folgt daraus: Adapter schreiben ihr Protokoll über `write_log` (dort Task 3, Step 0).

Die dritte Prüfrunde hat das Modul freigegeben und vier kleinere Punkte benannt; Commit `46be737` schließt sie:

| Befund | Jetzt |
|---|---|
| Schreibgeschützte Projektdatei: Die Kopie im Arbeitsordner war ebenfalls schreibgeschützt, ein Änderungswunsch wurde stillschweigend nicht umgesetzt | Eingaben und Ausgangsstand werden mit `shutil.copyfile` kopiert (nur Inhalt) |
| Schreibgeschützte Datei vom Anbieter ließ sich nicht löschen und beendete die Aufgabe | `_delete`, `_rmtree` heben den Schreibschutz auf |
| Sicherung `<name>.alt` blieb nach erfolgreicher Übernahme liegen und blockierte den nächsten Lauf, ohne dass die Person es erfuhr | `finish()` meldet, was blieb; `TaskResult.notes` (neu) trägt den Hinweis, das Protokoll im Status einen Eintrag |
| Statusdateien wurden direkt zurückgeschrieben | über `<name>.restore` und `_replace` |

`TaskResult.notes` ist eine Liste von Texten für die Person, auch nach einem erfolgreichen Lauf. Plan 1b reicht sie weiter (`Flow.notes`).

Offen für eine spätere Baustufe: Aufräumregel für `.work/` (etwa 2 MB je Lauf) und eine Prüfung der Pfadlänge unter Windows.

---

### Task 14: `catalog.py` und die Anweisungen

**Files:**
- Modify: `app/bam_app/tasks.py` (`MAX_PARTS`)
- Create: `app/bam_app/catalog.py`, `app/bam_app/prompts/_regeln.md`, `app/bam_app/prompts/gegenpruefung.md` und je eine Datei für `interview_runde`, `prd`, `inventar_auswertung`, `anforderungen`, `struktur`, `abgleich`, `datenmodell`, `antragstexte`, `nachfrage`, `objektliste`
- Test: `app/tests/test_catalog.py`

**Zusatz (nach der Prüfung von Task 11 bis 13):** `parts_struktur` liefert zwei Teile plus einen je Objekttyp. Die
Obergrenze `MAX_PARTS = 12` aus `tasks.py` wäre ab elf Objekttypen erreicht. Deshalb in diesem Task `MAX_PARTS` auf 40
anheben und mit diesem Test in `app/tests/test_catalog.py` absichern (dann `7 passed` statt `6 passed`):

```python
def test_a_large_project_fits_into_the_cap_on_parts(tmp_path):
    out = tmp_path / "o1"
    out.mkdir()
    types = [{"code": f"SAMPLE.T{i:02d}"} for i in range(30)]
    (out / "design.json").write_text(json.dumps({"object_types": types, "layout": {"collections": [{"code": f"C{i}"} for i in range(30)]}}),
                                     encoding="utf-8")
    for parts in (parts_struktur, parts_datenmodell, parts_objektliste):
        outs = []
        while parts(out, outs) is not None:
            outs.append(out)
            assert len(outs) < 100, parts.__name__
        assert len(outs) <= tasks.MAX_PARTS, (parts.__name__, len(outs))
```

- [ ] **Step 1: Test schreiben**

```python
import json
import shutil

import pytest

from bam_app import tasks, tiers
from bam_app.catalog import SPECS, parts_datenmodell, parts_objektliste, parts_struktur
from bam_app.providers.fake import FakeProvider, replay
from bam_app.state import State
from bam_app.tasks import Ctx, run_task
from bam_app.workspace import Workspace


def test_every_task_has_a_tier_and_an_instruction():
    assert set(SPECS) == set(tiers.BASE)
    for task_id in list(SPECS) + ["gegenpruefung", "_regeln"]:
        text = (tasks.PROMPTS / f"{task_id}.md").read_text(encoding="utf-8")
        assert len(text) > 200, task_id
    for spec in SPECS.values():
        assert spec.outputs and spec.check is not None, spec.id


def test_every_repo_input_exists():
    from bam_app import backend

    for spec in SPECS.values():
        for item in spec.inputs:
            if item.startswith("@repo:"):
                assert (backend.REPO / item[6:].rstrip("?").partition("=")[0]).is_file(), item


def test_parts_of_struktur_follow_the_types_of_the_skeleton(tmp_path):
    out = tmp_path / "o1"
    out.mkdir()
    (out / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.X"}, {"code": "EXPERIMENTAL_STEP.Y"}]}), encoding="utf-8")
    labels, outs = [], []
    while (part := parts_struktur(tmp_path, outs)) is not None:
        labels.append(part.label)
        outs.append(out)
    assert labels == ["Varianten und Gerüst", "Objekttyp SAMPLE.X", "Objekttyp EXPERIMENTAL_STEP.Y", "Zusammenführen"]


def test_parts_of_datenmodell_and_objektliste_follow_the_design(root, name):
    pdir = root / "projects" / name
    design = json.loads((pdir / "design.json").read_text(encoding="utf-8"))
    labels, outs = [], []
    while (part := parts_datenmodell(pdir, outs)) is not None:
        labels.append(part.label)
        outs.append(pdir)
    assert labels == [f"Typ {t['code']}" for t in design["object_types"]] + ["Vokabulare"]
    labels, outs = [], []
    while (part := parts_objektliste(pdir, outs)) is not None:
        labels.append(part.label)
        outs.append(pdir)
    assert labels == ["Gerüst"] + [f"Serie {c['code']}" for c in design["layout"]["collections"]]


@pytest.mark.parametrize("task_id", ["struktur", "objektliste"])
def test_replayed_fixture_passes_the_real_checks(root, name, tmp_path, task_id):
    ws = Workspace(root)
    source = tmp_path / "fertig"
    shutil.copytree(ws.project_dir(name), source)
    (source / "design.md").write_text("# Struktur\n\n| Ablaufschritt | Objekt | Sektion | Dateien |\n|---|---|---|---|\n", encoding="utf-8")
    (ws.project_dir(name) / "ablauf.md").write_text("| Nr. | Schritt |\n|---|---|\n| 01 | Einwaage / Weighing |\n", encoding="utf-8")
    (ws.project_dir(name) / "requirements.json").write_text("{}", encoding="utf-8")
    ctx = Ctx(ws=ws, name=name, provider=FakeProvider(replay(source)), state=State.new(ws.project_dir(name)))
    res = run_task(ctx, SPECS[task_id])
    assert res.ok, res.errors
    assert res.runs == 1
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_catalog.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'bam_app.catalog'`

- [ ] **Step 3: `catalog.py` implementieren**

```python
"""The ten AI tasks of the workflow: what each reads, writes, how it is checked and how it is split."""

from __future__ import annotations

import json
from pathlib import Path

from . import validators
from .tasks import Part, TaskSpec

EXAMPLE = "@repo:tools/tests/fixtures/synthese"   # a complete project from another field, as a pattern


def _design(folder: Path) -> dict:
    try:
        return json.loads((folder / "design.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def parts_struktur(pdir: Path, outs: list[Path]) -> Part | None:
    if not outs:
        return Part("Varianten und Gerüst",
                    "Schreiben Sie in out/design.json alle Varianten (variants, eine empfohlen) und für die ausgearbeitete "
                    "Variante nur das Gerüst: object_types mit code, parent_class, name_de, name_en, description und "
                    "covers_steps, aber mit leerer properties-Liste. design.md in diesem Teil noch nicht ausarbeiten "
                    "(eine Überschrift genügt).")
    types = [t["code"] for t in _design(outs[0]).get("object_types", [])]
    i = len(outs) - 1
    if i < len(types):
        return Part(f"Objekttyp {types[i]}",
                    f"Arbeiten Sie in out/design.json nur den Objekttyp {types[i]} aus: properties mit section, mandatory, "
                    "Datentyp, Einheit und beiden Sprachen, dazu section_order. Alle anderen Teile der Datei unverändert lassen.")
    if i == len(types):
        return Part("Zusammenführen",
                    "Vervollständigen Sie out/design.json: vocabularies, section_names_de, layout, dataset_mapping, "
                    "step_location_map, metrics. Schreiben Sie dann out/design.md mit der Tabelle "
                    "Ablaufschritt → Objekt → Sektion → Dateien und einer Skizze der Hierarchie.")
    return None


def parts_datenmodell(pdir: Path, outs: list[Path]) -> Part | None:
    types = [t["code"] for t in _design(pdir).get("object_types", [])]
    i = len(outs)
    if i < len(types):
        return Part(f"Typ {types[i]}",
                    f"Schreiben Sie in out/datamodel/object_types.py nur die Klasse für {types[i]}. Klassen, die dort "
                    "schon stehen, nicht ändern. out/datamodel/vocabularies.py in diesem Teil nur anlegen, falls sie fehlt.")
    if i == len(types):
        return Part("Vokabulare",
                    "Schreiben Sie out/datamodel/vocabularies.py vollständig und, falls der Abgleich ERWEITERN enthält, "
                    "out/datamodel/extend.json. object_types.py nur ändern, wenn ein Vokabular-Code nicht passt.")
    return None


def parts_objektliste(pdir: Path, outs: list[Path]) -> Part | None:
    series = [c["code"] for c in (_design(pdir).get("layout") or {}).get("collections", [])]
    i = len(outs)
    if i == 0:
        return Part("Gerüst",
                    "Schreiben Sie in out/structure.json space, project, alle collections und die Objekte, die direkt im "
                    "Projekt liegen (z. B. den Ablaufplan). Noch keine Objekte der Serien.")
    if i - 1 < len(series):
        return Part(f"Serie {series[i - 1]}",
                    f"Ergänzen Sie in out/structure.json die Objekte der Serie {series[i - 1]} (Hauptobjekte, Schritte, "
                    "Eltern, Link-Felder). Alles Vorhandene unverändert lassen.")
    return None


SPECS: dict[str, TaskSpec] = {s.id: s for s in (
    TaskSpec(id="interview_runde",
             inputs=("interview.md", "ablauf.md", "@repo:workflow/interview_fragen.md", "@repo:schemas/runde.schema.json"),
             outputs=("runde.json",), check=validators.runde),
    TaskSpec(id="prd",
             inputs=("interview.md", "ablauf.md", "@repo:templates/prd.md=vorlage/prd.md", f"{EXAMPLE}/prd.md=beispiel/prd.md"),
             outputs=("prd.md", "ablauf.md"), check=validators.prd),
    TaskSpec(id="inventar_auswertung",
             inputs=("prd.md", "@inventory", "@catalog"),
             outputs=("inventory.md",), check=validators.inventory_md),
    TaskSpec(id="anforderungen",
             inputs=("prd.md", "ablauf.md", "@repo:schemas/requirements.schema.json"),
             outputs=("requirements.json",), check=validators.requirements),
    TaskSpec(id="struktur",
             inputs=("prd.md", "ablauf.md", "requirements.json", "inventory.md?", "@catalog",
                     "@repo:workflow/strukturmuster.md", "@repo:schemas/design.schema.json",
                     f"{EXAMPLE}/design.json=beispiel/design.json"),
             outputs=("design.json", "design.md"), check=validators.design, next_part=parts_struktur),
    TaskSpec(id="abgleich",
             inputs=("design.json", "requirements.json", "inventory.md?", "@inventory?", "@catalog"),
             outputs=("gap-report.md",), check=validators.gap_report),
    TaskSpec(id="datenmodell",
             inputs=("design.json", "gap-report.md", "requirements.json", "@catalog",
                     f"{EXAMPLE}/datamodel/object_types.py=beispiel/object_types.py",
                     f"{EXAMPLE}/datamodel/vocabularies.py=beispiel/vocabularies.py"),
             outputs=("datamodel/object_types.py", "datamodel/vocabularies.py"),
             optional_outputs=("datamodel/extend.json",), check=validators.datamodel, next_part=parts_datenmodell),
    TaskSpec(id="antragstexte",
             inputs=("request/issue.md", "request/mail.txt", "request/request.json", "prd.md", "gap-report.md"),
             outputs=("request/issue.md", "request/mail.txt"), check=validators.request_texts),
    TaskSpec(id="nachfrage",
             inputs=("delivery_check.md", "request/issue.md"),
             outputs=("request/nachfrage.md",), check=validators.followup),
    TaskSpec(id="objektliste",
             inputs=("design.json", "prd.md", "@inventory?", "spec.json?", "@repo:schemas/structure.schema.json",
                     "@repo:templates/structure.example.json=beispiel/structure.example.json",
                     f"{EXAMPLE}/structure.json=beispiel/structure.json"),
             outputs=("structure.json",), optional_outputs=("sop_workflow_plan.txt",),
             check=validators.structure, next_part=parts_objektliste),
)}
```

- [ ] **Step 4: Anweisungen anlegen**

`app/bam_app/prompts/_regeln.md`:

```markdown
- Nichts erfinden: Ins Ergebnis kommt nur, was in den Eingabedateien steht. Eigene Ideen sind erlaubt, aber immer als „Vorschlag“ gekennzeichnet.
- Standard zuerst: Vor jedem neuen Typ, Feld oder Vokabular in in/catalog.json suchen, nach Code und nach Bedeutung. Es zählt nur `bam_masterdata/datamodel/v0/`.
- Codes in GROSSBUCHSTABEN_MIT_UNTERSTRICH; Namensraum mit Punkt nur wie im Standard üblich (z. B. `FATIGUE.LOAD_LEVEL`).
- Jeder Name auf Deutsch und Englisch. Angezeigt als „Deutsch / Englisch“. In Masterdaten: `property_label` (englisch) und `property_label_de`; Begriffe `label` und `label_de`; Beschreibungen `English//Deutsch` ohne Leerzeichen um `//`.
- Sektionsnamen englisch, Title Case, nur Buchstaben (keine Ziffern, kein `/` oder `-`). Die deutsche Fassung steht in `section_names_de`.
- `mandatory` und `section` immer setzen; Einheiten über `units`.
- Tabellen und Messreihen sind Dateien, keine Felder.
- Struktur: Space → Projekt → Collection (= Serie) → Objekte. Eltern/Kind für Herkunft und Reihenfolge, Felder vom Typ OBJECT für benutzte Geräte und Hilfsstoffe.
- Keine Zugangsdaten, Tokens oder Benutzerkennungen in irgendeine Datei schreiben.
- Arbeiten Sie nur mit den Dateiwerkzeugen in diesem Ordner. Befehle ausführen ist weder möglich noch nötig; die App prüft das Ergebnis selbst.
```

`app/bam_app/prompts/interview_runde.md`:

```markdown
Sie bereiten die nächste Runde eines Interviews vor, in dem eine Person aus dem Labor ihren Ablauf erklärt. Die Person kennt openBIS kaum.

1. Lesen Sie in/interview.md (bisherige Fragen und Antworten) und in/ablauf.md (bisheriger Ablauf).
2. Bestimmen Sie den nächsten Ablaufschritt, zu dem noch Angaben fehlen. Reihenfolge: zuerst die Ablaufliste bestätigen, dann Schritt für Schritt, zuletzt die Querschnittsfragen aus in/interview_fragen.md.
3. Schreiben Sie out/runde.json nach in/runde.schema.json: höchstens fünf Fragen zu genau diesem Schritt. Nehmen Sie die Grundfragen und nur die Stichwort-Nachfragen, die zum bisher Gesagten passen.
4. Formulieren Sie kurz, in der Sie-Form, ohne Fachbegriffe aus openBIS. Fragen Sie bei jedem neuen Namen nach der englischen Bezeichnung.
5. Wenn Sie eine Antwort vermuten, tragen Sie sie in `vorschlag` ein. Vorschläge sind nie Tatsachen.
6. `verstanden`: zwei bis drei Sätze, was Sie aus der letzten Runde mitgenommen haben.
7. `fertig: true` nur, wenn zu jedem Ablaufschritt Werte, Geräte und Dateien geklärt sind und die Querschnittsfragen beantwortet sind. Dann ist `fragen` leer.
```

`app/bam_app/prompts/prd.md`:

```markdown
Sie schreiben aus dem abgeschlossenen Interview die beiden Dokumente, die die Person bei Prüfpunkt A freigibt.

1. out/ablauf.md: die eine Quelle für den Ablauf. Tabelle mit den Spalten der bisherigen in/ablauf.md, eine Zeile je Schritt, Nummern zweistellig („01“). Spalte „Quelle“: P = Person, S = Schema, V = bestätigter Vorschlag.
2. out/prd.md nach in/vorlage/prd.md: dieselben neun Abschnitte in derselben Reihenfolge, Überschriften „## N. Titel“. Abschnitt 3 enthält die Ablauftabelle „| Nr. | Schritt (Deutsch / Englisch) | …“. Ein fertiges Beispiel aus einem anderen Fachgebiet liegt unter in/beispiel/prd.md.
3. Beschreiben Sie, was dokumentiert werden soll, nicht welche openBIS-Typen es gibt.
4. Abschnitt 8: fachliche Entscheidungen wörtlich aus dem Interview, mit wer und wann.
5. Was im Interview offen blieb oder abgelehnt wurde, kommt nach Abschnitt 9, nicht in die anderen Abschnitte.
6. Ersetzen Sie alle Platzhalter der Vorlage (`<Titel>`, `<Fachbereich>`, `<Datum>`).
```

`app/bam_app/prompts/inventar_auswertung.md`:

```markdown
Sie werten den Export der openBIS-Instanz aus (in/inventory.json) und vergleichen ihn mit dem Standard (in/catalog.json). Maßgeblich ist, was das Projekt laut in/prd.md braucht.

Schreiben Sie out/inventory.md mit genau diesen Abschnitten:

- `## Stand`: Instanz, Zeitpunkt des Exports, Server-Version, gelesene Projekte.
- `## Standard-Typen`: Tabelle der Typen aus dem Standard, die für dieses Projekt wichtig sind, mit „vorhanden“, „fehlt“ oder „veraltet“ (weniger Felder als im Katalog).
- `## Altbestand`: Typen auf der Instanz, die nicht im Standard sind, soweit sie das Thema berühren. Sie werden nicht weiterverwendet.
- `## Geräte`: Tabelle aus `objects` mit Identifier, Typ, Name. Das sind die Kandidaten für Verweise.
- `## Vergebene Codes`: Collections und Objekte, die es im eigenen Projekt schon gibt.

Jede Aussage „fehlt“ muss sich mit dem Export belegen lassen. Suchen Sie in den großen Dateien gezielt, statt sie ganz zu lesen.
```

`app/bam_app/prompts/anforderungen.md`:

```markdown
Sie übertragen das freigegebene PRD (in/prd.md) und den Ablauf (in/ablauf.md) in eine maschinenlesbare Liste. Sie entwerfen nichts.

Schreiben Sie out/requirements.json nach in/requirements.schema.json:

- `subject`: das Hauptobjekt mit `name` als „English//Deutsch“ und seinen Kennungen.
- `workflow_steps`: je Ablaufschritt `no` (zweistellig), `name`, `data_items` (je Wert: Name in beiden Sprachen, Datentyp, Einheit, Auswahlbegriffe, Pflicht), `equipment`, `files` (Format, Herkunft).
- `inventory`: Geräte und Materialien mit den Schritten, in denen sie benutzt werden.
- `series`: was eine Serie ist und welche Spalten ihre Tabelle zeigt.
- `domain_decisions`: die fachlichen Entscheidungen aus Abschnitt 8, wörtlich.
- `new_objects`: „nein“, „ja“ oder „mehrfach“, je nachdem ob unterwegs neue Objekte entstehen (Zwischenprodukte, Teilstücke) und an wie vielen Stellen.

Nur was im PRD steht. Fehlt eine Angabe, lassen Sie sie weg und ergänzen sie nicht aus eigenem Wissen.
```

`app/bam_app/prompts/struktur.md`:

```markdown
Sie entwerfen, wie der Ablauf in openBIS abgebildet wird. Jeder Wert, jede Datei und jeder Ablaufschritt bekommt genau einen Ort. Die Struktur soll in openBIS übersichtlich lesbar sein, nicht pauschal flach.

1. Lesen Sie in/prd.md, in/ablauf.md, in/requirements.json und in/strukturmuster.md (Muster M1 bis M7 mit Entscheidungshilfe).
2. Liegt in/vorprojekt/design.json vor, hat die Person ein früheres Projekt des Fachbereichs als Vorlage gewählt: Übertragen Sie dessen gewählte Variante auf den neuen Ablauf, markieren Sie sie als empfohlen und nennen Sie das Vorprojekt in `source`. in/vorprojekt/hinweis.md sagt, was anders sein soll.
3. Schreiben Sie out/design.json nach in/design.schema.json. Ein vollständiges Beispiel aus einem anderen Fachgebiet: in/beispiel/design.json.
   - `variants`: zwei bis vier Möglichkeiten, denselben Ablauf abzubilden, genau eine mit `"recommended": true`. Je Variante Name und Kurzbeschreibung in beiden Sprachen, die verwendeten Muster, Form, Kennzahlen, Vor- und Nachteile. Widerspricht eine Variante dem PRD, steht das bei den Nachteilen.
   - `variant`: die ausgearbeitete Variante, zuerst die empfohlene.
   - Hauptobjekt zuerst in `layout.per_specimen`, mit `name_de` und `name_en`.
   - Schritt-Objekte nur, wo Gerät, Zeitraum, Person und Dateien zusammengehören. Mehrere Ablaufschritte am selben Arbeitsplatz: ein Objekt mit je einer Sektion.
   - Feld „Next step“ am Hauptobjekt und ein Ablaufplan-Objekt vom Typ `GENERAL_PROTOCOL`.
   - Für jede Datei: an welchem Objekt, welcher Dataset-Typ aus dem Standard.
4. Schreiben Sie out/design.md mit der Tabelle Ablaufschritt → Objekt → Sektion → Dateien und einer Skizze der Hierarchie.
5. Jede fachliche Entscheidung aus Abschnitt 8 des PRD muss wörtlich wiederzufinden sein.
```

`app/bam_app/prompts/abgleich.md`:

```markdown
Sie stellen für jedes Element der Struktur (in/design.json) fest, ob es im Standard (in/catalog.json) und auf der Instanz (in/inventory.json, in/inventory.md) vorhanden ist.

Klassen:

- NUTZEN: im Standard und passt.
- ERWEITERN: im Standard, braucht ein bis drei Begriffe oder Felder.
- NEU: weder im Standard noch passend auf der Instanz.
- NACHZIEHEN: im Standard, fehlt oder veraltet auf der Instanz.
- GERÄT FEHLT: Typ ist da, das Gerät fehlt im Inventar des Fachbereichs.
- ALTBESTAND: nur auf der Instanz, nicht im Standard. Nicht weiterverwenden.

Schreiben Sie out/gap-report.md:

1. Je Klasse, die vorkommt, eine Überschrift `## KLASSE` und darunter genau eine Tabelle mit dem Kopf `| Element | Art | Beleg | Auf der Instanz | Bemerkung |`. Element ist der Code in Backticks.
2. Jeder Typ und jedes Vokabular aus in/design.json kommt in genau einer Tabelle vor.
3. Beleg bei NUTZEN und ERWEITERN: `datei.py:zeile` aus dem Katalog. Sind Sie unsicher, schreiben Sie `UNCONFIRMED`. Erfinden Sie nie einen Beleg.
4. Suchen Sie nach Code und nach Bedeutung. Nennen Sie in der Bemerkung ähnliche Vokabulare anderer Fachgebiete und warum sie passen oder nicht.
5. Liegt in/bausteine.json vor: Dort stehen Typen und Vokabulare, die der Fachbereich schon entworfen, beantragt oder geliefert bekommen hat. Was es dort schon gibt, wird nicht ein zweites Mal NEU; verweisen Sie in der Bemerkung auf das Projekt.
6. Prüfen Sie neue Codes auf Kollision mit Katalog und Instanz.
7. Am Ende `## Zusammenfassung` mit der Anzahl je Klasse.
```

`app/bam_app/prompts/datenmodell.md`:

```markdown
Sie schreiben die Python-Klassen für alles, was im Abgleich (in/gap-report.md) NEU ist, so dass sie als Pull Request an bam-masterdata gehen können.

1. out/datamodel/object_types.py und out/datamodel/vocabularies.py nach dem Muster in in/beispiel/. Basisklassen aus v0 importieren, z. B. `from bam_masterdata.datamodel.v0.object_types import Sample`.
2. Nur NEU-Zeilen ergeben Klassen. Für NUTZEN und NACHZIEHEN schreiben Sie nichts.
3. ERWEITERN-Zeilen kommen nach out/datamodel/extend.json: Liste aus Vokabular, Beleg und neuen Begriffen.
4. Neue Typen erben direkt von einer BAM-Basisklasse. So wenige neue Typen wie möglich.
5. Jedes Feld: `code`, `data_type`, `property_label` (englisch), `property_label_de`, `description` als `English//Deutsch`, `mandatory`, `section`; Einheiten über `units`; Auswahlfelder mit `vocabulary_code`; Verweise mit `data_type="OBJECT"` und `object_code`.
6. Jeder Begriff: `code`, `label`, `label_de`, `description`.
7. Codes, Namen und Sektionen genau wie in in/design.json. Ändern Sie dort nichts ab.
8. Die Dateien müssen sich importieren lassen und den checker von bam-masterdata ohne Fehler bestehen; die App prüft beides.
```

`app/bam_app/prompts/antragstexte.md`:

```markdown
Sie schärfen den Entwurf des Antrags an das Data-Store-Team. Die Person sendet ihn selbst; Sie senden nichts.

1. in/request/issue.md und in/request/mail.txt sind von einem Skript vorbefüllt. in/request/request.json enthält die Zahlen und Listen, in/prd.md das Warum, in/gap-report.md die Belege.
2. Schreiben Sie out/request/issue.md (englisch): im Abschnitt „Why“ zwei bis vier Sätze aus dem PRD, was das Labor nachverfolgen muss. Jede Zeile unter „New“ braucht eine Begründung, warum kein vorhandener Typ passt, mit dem nächstliegenden Typ und Beleg aus dem Abgleich.
3. Schreiben Sie out/request/mail.txt (deutsch, Sie-Form): kurz, mit den Zahlen aus request.json.
4. Ersetzen Sie alle Platzhalter in spitzen Klammern. Einzige Ausnahme: `<Issue-Link>` in der Mail bleibt stehen, den Link trägt die Person nach dem Anlegen des Issues ein.
5. Ändern Sie keine Codes, Zahlen oder Tabellenzeilen. Der Antrag soll so kurz wie möglich sein.
```

`app/bam_app/prompts/nachfrage.md`:

```markdown
Der Antrag wurde bearbeitet, aber die Prüfung der Instanz zeigt noch Lücken (in/delivery_check.md). Sie formulieren eine Nachfrage für das Issue.

Schreiben Sie out/request/nachfrage.md (englisch, kurz, sachlich):

1. Ein Satz Dank und Stand (Datum des Exports aus delivery_check.md).
2. Eine Tabelle mit jeder Zeile aus „Fehlt“, bei der „Wer“ der Admin ist: Art, Code, was genau fehlt. Nennen Sie jeden Code wörtlich.
3. Lücken, die die Person selbst oder der Data Store Steward schließt (Geräte im Inventar), gehören nicht in die Nachfrage.
4. Keine Vermutungen über die Ursache.
```

`app/bam_app/prompts/objektliste.md`:

```markdown
Sie schreiben die Liste dessen, was auf der Instanz angelegt wird: Projekt, Collections, Objekte, Verbindungen. Angelegt wird später nur, was fehlt; nichts wird geändert oder gelöscht.

Schreiben Sie out/structure.json nach in/structure.schema.json. Muster: in/beispiel/structure.example.json und in/beispiel/structure.json.

1. `space` und `project.code` wie in in/design.json unter `layout`.
2. Codes in Großbuchstaben, eindeutig, mit führender Null sortierbar (`S1-01`, nicht `S1-1`).
3. `$NAME` von Collections, Ablaufplan, Schritten und Geräten als „Deutsch / Englisch“; Eigennamen von Geräten nur einmal.
4. Eltern: Schlüssel aus dieser Datei oder Identifier aus in/inventory.json (`/SPACE/PROJEKT/CODE`).
5. Link-Felder (Typ OBJECT): `"<FELD>": "@obj:<Schlüssel oder Identifier>"`.
6. Pflichtfelder der Typen setzen; sie stehen im Export mit `mandatory: true`. `BAM_OE` ist bei jedem Sample-Typ Pflicht: den Begriff aus dem Export nehmen (`vocabularies` → `BAM_OE`), nicht raten.
7. Ablaufplan als `GENERAL_PROTOCOL`, nicht als `SOP`. Langen Text als out/sop_workflow_plan.txt daneben und im Feld `"@file:sop_workflow_plan.txt"`.
8. Ein Gerät, das im Inventar fehlt, nehmen Sie nicht selbst auf.
```

`app/bam_app/prompts/gegenpruefung.md`:

```markdown
Sie prüfen das Ergebnis einer anderen Bearbeitung unabhängig. Sie ändern nichts am Ergebnis und schreiben nur Befunde.

1. in/aufgabe_geprueft.md ist die Anweisung, nach der gearbeitet wurde. Die Eingaben liegen unter in/, das Ergebnis unter in/ergebnis/.
   Gibt es in/aenderungswunsch.md, hat die Person diese Änderungen verlangt: Was dort verlangt ist, ist kein Fehler, auch wenn es vom PRD abweicht.
2. Formale Fehler (Schema, fehlende Pflichtfelder, Importfehler) hat die App schon geprüft. Suchen Sie, was nur ein Leser findet:
   - eine Angabe oder fachliche Entscheidung aus dem PRD, die im Ergebnis fehlt oder verändert ist,
   - etwas im Ergebnis, das in keiner Eingabe steht und nicht als Vorschlag gekennzeichnet ist,
   - ein neuer Typ, ein neues Feld oder Vokabular, für das es im Katalog etwas Passendes gibt,
   - Verstöße gegen die Regeln unten.
3. Schreiben Sie out/befunde.json: `{"befunde": [{"art": …, "stelle": …, "regel": …, "text": …}]}`.
   - `art` „fehler“ nur, wenn Sie Fundstelle und verletzte Regel oder PRD-Stelle genau nennen können. Alles andere ist „hinweis“.
   - `stelle`: Datei und Ort im Ergebnis. `regel`: die Regel oder der Abschnitt des PRD. `text`: ein Satz, was falsch ist und was stattdessen dastehen müsste.
4. Finden Sie nichts, schreiben Sie eine leere Liste. Erfinden Sie keine Befunde.
```

- [ ] **Step 5: Test laufen lassen**

Run: `python -m pytest app/tests/test_catalog.py -q`
Expected: `6 passed`. Scheitert `test_replayed_fixture_passes_the_real_checks[struktur]` an einer Meldung von `check_files`, zeigt `res.errors` die Stelle; dann stimmt die Annahme über das Testprojekt nicht und der Test braucht die genannte Datei zusätzlich in `source`.

- [ ] **Step 6: Commit**

```bash
git add app/bam_app/catalog.py app/bam_app/tasks.py app/bam_app/prompts app/tests/test_catalog.py
git commit -m "app: the ten workflow tasks with instructions, checks and parts"
```

---

### Task 15: Gesamtlauf und Abschluss

**Files:**
- Modify: `AGENTS.md` (Tabelle „Wo was liegt“)

- [ ] **Step 1: Alle Tests laufen lassen**

Run: `python -m pytest app/tests tools/tests -q`
Expected: alle Tests grün, darunter die 34 vorhandenen aus `tools/tests`.

- [ ] **Step 2: Sicherstellen, dass nur `backend.py` die Werkzeuge importiert**

Run: `grep -rnE "^(import|from) (bruecke|build_request|check_files|openbis_bridge|render_review|export_spec|build_catalog)" app/bam_app`
Expected: Treffer ausschließlich in `app/bam_app/backend.py`.

- [ ] **Step 3: `AGENTS.md` ergänzen**

In der Tabelle „Wo was liegt“ nach der Zeile zu `tools/` einfügen:

```markdown
| `app/` | Variante 3, die lokale App (`bam_app`): führt durch die Schritte und ruft KI-Anbieter je Aufgabe. Spezifikation: `docs/superpowers/specs/2026-11-24-openbis-app-design.md`. Tests: `python -m pytest app/tests -q` |
```

- [ ] **Step 4: Commit**

```bash
git add AGENTS.md
git commit -m "docs: point to the app (variant 3)"
```

---

### Nacharbeit nach der Gesamtprüfung

Die Gesamtprüfung des Zweigs (alle 15 Tasks) ergab „bereit mit Nacharbeiten“. Maßgeblich ist wieder die Datei im
Repository. Behoben in den Commits `d3edb6d`, `28dbefb` und `9489ed6`:

| Befund | Jetzt |
|---|---|
| Der Importtest lädt Python-Dateien des Anbieters, in einer Umgebung mit Token und Schlüsseln | `validators.declarative` prüft vorher am Syntaxbaum (nur Importe aus `bam_masterdata`, nur Klassen mit Feld-Definitionen); `backend._tool_env` gibt `export_spec` und `checker` eine Umgebung ohne Geheimnisse |
| `extend.json` hatte keine beschriebene Form und wurde nicht geprüft | Form in `datenmodell.md`, Prüfung in `validators.datamodel` |
| Unlesbares Gerüst aus dem ersten Teillauf: Absturz oder halbfertige Übernahme | `catalog._design`/`_codes` lesen tolerant; ohne Typen folgt der Teil „Vollständig ausarbeiten“ |
| Mailentwurf enthält immer `<Name>`, der Prüfer lehnte ihn ab | `<Name>` bleibt wie `<Issue-Link>` für die Person stehen |
| Anweisung `antragstexte` widersprach sich gegen das erzeugte Issue | Begründungen unter die Abschnitte, Tabellen bleiben unverändert |
| `structure.json`: falscher Space oder Projektcode, `@file:` auf beliebige Datei | `validators.structure` vergleicht mit `project.yaml` und lässt `@file:` nur auf Dateien des Ergebnisses zu |
| BOM in Ergebnisdateien | `_clean_out` entfernt es vor den Prüfungen |
| Gegenprüfung ohne PRD bei `abgleich` und `datenmodell` | `prd.md?` kommt zu den Eingaben der Gegenprüfung |
| Prüfpunkt A deckte `ablauf.md` nicht ab | `GATE_FILES["A"] = ["prd.md", "ablauf.md"]` |

Die Nachprüfung dieser Nacharbeiten hat die neue Prüfung für erzeugtes Python umgangen (eine Kodierungszeile
`coding: utf-7` macht aus einem Kommentar Code, den nur der Importer sieht). Behoben in `fe5ce7b` und `d3328d0`:

| Befund | Jetzt |
|---|---|
| `declarative` las Text, der Importer liest Bytes und befolgt die Kodierungszeile | Die Prüfung liest Bytes, lässt nur UTF-8 zu und zerlegt genau das, was der Importer lädt; Dateien über 512 KB werden abgelehnt |
| Jeder Name aus `bam_masterdata.metadata.definitions` galt als aufrufbar, auch unter anderem Namen | Nur `ObjectTypeDef`, `PropertyTypeAssignment`, `VocabularyTypeDef`, `VocabularyTerm`; kein `import … as` |
| `build_request` startete den checker mit der vollen Umgebung | `backend._no_secrets()` um `checker` und `build_request` |
| Projektordner `datamodel/` wird in Schritt 6 ohne diese Prüfung geladen | `validators.declarative_folder(ordner)`; Plan 1b ruft sie vor dem Laden auf |
| Überarbeitung nach geändertem PRD lief als „Änderungswunsch der Person“ | `run_task(..., revision=…)`: Ausgangsstand aus dem Projekt, keine Zerlegung, eigene Formulierung; die Gegenprüfung bekommt `in/anlass_ueberarbeitung.md` |

Die zweite Nachprüfung fand keinen Weg mehr, über den eine Datei des Anbieters beim Laden Code ausführt. Vier
Härtungen rund um das, was die Werkzeuge außer den geprüften Dateien laden, kamen mit `6e4cad2` dazu: Verknüpfungen im
Ordner `datamodel` sind Fehler; `__pycache__` wird vor jedem Laden entfernt; die Werkzeuge laufen in einem leeren
Arbeitsverzeichnis (bam-masterdata nimmt sonst `./datamodel` als „aktuelles Modell“); Felder mit Skripten
(`dynamic_script`, `validation_script`) sind in erzeugten Klassen nicht erlaubt.

Offen und bewusst zurückgestellt: `sop_workflow_plan.txt` ist von Prüfpunkt E nicht abgedeckt (braucht „optionale Datei“
in `State.approve`); die Obergrenze für Teilläufe greift erst nach den Läufen, nicht vorher; eine gescheiterte
Gegenprüfung lässt die ganze Aufgabe scheitern; Zeile zu `app/` in `AGENTS.md` beschreibt den Zielzustand.

Für Baustufe 2 (Oberfläche) zu beachten: `backend._tool_context()` wechselt für die Dauer eines Werkzeuglaufs das
Arbeitsverzeichnis des ganzen Prozesses und blendet Umgebungsvariablen aus. Die Sperre schützt nur Code, der sie auch
nimmt. Ein Server mit mehreren Threads darf währenddessen keine relativen Pfade benutzen und `os.environ` nicht
ungeschützt lesen; am einfachsten laufen die Werkzeuge dort in einem eigenen Prozess. Die Liste der ausgeblendeten
Variablen ist eine Verbotsliste nach Namensteilen (`TOKEN`, `API_KEY`, `SECRET`, `PASSWORD`), keine Erlaubnisliste.
Die Tests für symbolische Links sind auf dem Entwicklungsrechner nie gelaufen (das Windows-Recht fehlt); sie brauchen
einen Lauf unter Linux oder mit Entwicklermodus.

---

## Abgleich mit der Spezifikation

| Abschnitt der Spezifikation | Wo in diesem Plan |
|---|---|
| 3 Aufbau, 3.1 Ablage, eine Naht zu `tools/` | Task 1, 2, 15 (Step 2) |
| 3.2 Arbeitsordner, Sperrdatei | Task 3 |
| 4.1 Zustand, Freigaben mit Prüfsummen, Änderungswunsch, Projekt aus Variante 2 | Task 4 |
| 5 Aufgabenpakete: `in/`, `out/`, `AUFGABE.md`, Prüfer, höchstens zwei Korrekturen, Übernahme | Task 11 |
| 5 Tabelle der Aufgaben und Prüfer, neue Schemas | Task 6, 7, 14 |
| 5.1 Stufe, Größe, Zerlegung, Gegenprüfung, Grenzen | Task 8, 9, 12, 13 |
| 6.1 Schnittstelle, Umgebung der CLI-Prozesse | Task 5 |
| 7 Profil: Empfehlungen, Vorprojekte, Bausteine, Glossar, verbindliche Anbieterliste | Task 10, 11 |
| 4 Schrittfolge, 4.2 Interview-Formular, 8 openBIS, Befehl `run` | Plan 1b |
| 6.2 Adapter, 6.3 Verbinden, `models.yaml`, 12 Versuche am Rechner | Plan 1c |
| 9 Oberfläche, 9.1 BAM-Design, 9.2 `frontend-design` | Baustufe 2 |
| 7 Profil bearbeiten, Abweichungen in der Oberfläche | Baustufe 3 |
