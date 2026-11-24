# App-Kern 1b: Standard, Ablauf und openBIS Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Projekt läuft ohne Netz und ohne echte KI durch alle acht Schritte und fünf Prüfpunkte: frischer Standard, Interview, Struktur, Abgleich, Antrag, Lieferprüfung, Trockenlauf, Anlegen.

**Architecture:** `standard.py` hält bam-masterdata frisch und vergleicht mit dem Stand, den das Projekt zuletzt gesehen hat. `openbis.py` kapselt Anmeldung, Rollen und die vier Aktionen der Brücke. `steps.py` ist die feste Schrittfolge: `advance()` tut alles, was ohne Menschen geht, und gibt zurück, warum es anhält (`Stop`). Wer die App bedient (Terminal jetzt, Browser in Baustufe 2), beantwortet den Halt über eine Funktion und ruft `advance()` erneut.

**Tech Stack:** wie Plan 1a, dazu `git` als Programm und für echte Instanzen `pybis==1.37.4`. Tests brauchen weder Netz noch pyBIS.

Voraussetzung: Plan 1a (`docs/superpowers/plans/2026-11-24-app-kern-1a-aufgabenmaschine.md`) ist umgesetzt. Spezifikation: Abschnitte 4, 4.1 bis 4.3, 7 und 8.

## Dateien

| Datei | Aufgabe |
|---|---|
| `app/bam_app/backend.py` (ändern) | `build_catalog` ergänzen |
| `app/bam_app/standard.py` | bam-masterdata holen, Katalog bauen, Index, Vergleich |
| `app/bam_app/openbis.py` | Sitzung, Anmeldung, Rollen, Rechte, Aktionen mit Sperren |
| `app/bam_app/steps.py` | `Flow`, `Stop`, `advance`, Antworten auf Halte |
| `app/bam_app/cli.py` | Schleife fürs Terminal |
| `app/bam_app/__main__.py` | Befehle `new` und `run` |
| `app/tests/kit.py` | Abspiel-KI für alle Aufgaben, Helfer |
| `app/tests/test_standard.py`, `test_openbis.py`, `test_steps.py`, `test_steps_cases.py`, `test_cli.py` | Tests |

## So bedient man den Ablauf

```python
flow = steps.open_flow(ws, name, provider, user="anna")
stop = steps.advance(flow)        # Stop(kind, text, gate, page, data)
```

| `stop.kind` | Bedeutung | Antwort |
|---|---|---|
| `fragen` | Interview-Runde, `data["fragen"]` | `steps.answer_round(flow, {id: antwort})` |
| `freigabe` | Prüfpunkt `gate`, Prüfseite `page` | `steps.decide(flow, gate, text)` |
| `vorprojekt` | frühere Projekte in `data["precedents"]` | `steps.choose_precedent(flow, projekt, mode, note)` |
| `openbis` | Anmeldung nötig (`data["action"]`) oder Bestätigung (`data["confirm"]`) | `flow.session = …` bzw. `flow.confirm_apply = True` |
| `senden` | Person sendet den Antrag | `steps.sent(flow, link)` |
| `admin` | Data-Store-Team muss liefern | später erneut `advance` |
| `fehler` | Aufgabe oder Werkzeug gescheitert | nach Behebung erneut `advance` |
| `fertig` | alles erledigt | – |

---

### Task 1: `backend.build_catalog`

**Files:**
- Modify: `app/bam_app/backend.py`
- Test: `app/tests/test_backend_catalog.py`

- [ ] **Step 1: Test schreiben**

```python
import json
import shutil
import subprocess

from bam_app import backend


def test_build_catalog_from_a_checkout(root, name, tmp_path):
    clone = tmp_path / "bam-masterdata"
    v0 = clone / "bam_masterdata" / "datamodel" / "v0"
    v0.mkdir(parents=True)
    shutil.copy(root / "projects" / name / "datamodel" / "vocabularies.py", v0 / "vocabularies.py")
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "x"], check=True)
    target = tmp_path / "arbeitsordner"
    cat = backend.build_catalog(clone, target)
    spec = json.loads((root / "projects" / name / "spec.json").read_text(encoding="utf-8"))
    assert spec["vocabularies"][0]["code"] in {t["code"] for t in cat["types"]}
    assert len(cat["sha"]) == 40
    assert json.loads((target / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == cat["sha"]
    assert (target / "generated" / "CATALOG.md").is_file()
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_backend_catalog.py -q`
Expected: FAIL mit `AttributeError: module 'bam_app.backend' has no attribute 'build_catalog'`

- [ ] **Step 3: Implementieren**

In `app/bam_app/backend.py` bei den Importen der Werkzeuge ergänzen:

```python
import build_catalog as _build_catalog  # noqa: E402
```

und am Ende anhängen:

```python
def build_catalog(clone: Path, root: Path) -> dict:
    """Catalog of the standard from a bam-masterdata checkout, written to <root>/generated/. Only datamodel/v0."""
    cat = _build_catalog.build(Path(clone))
    out = Path(root) / "generated"
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps(cat, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    (out / "CATALOG.md").write_text(_build_catalog.render_md(cat), encoding="utf-8")
    return cat
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_backend_catalog.py -q`
Expected: `1 passed`. Fehlt der Vokabular-Code im Katalog, liest `tools/build_catalog.py` die Klassen der Testdatei nicht als Vokabulare: dann in `parse_file` nachsehen, welche Basisklasse es erwartet, und die Annahme im Test anpassen, nicht das Werkzeug.

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/backend.py app/tests/test_backend_catalog.py
git commit -m "app: build the catalog into the workspace"
```

---

### Task 2: `standard.py`, bam-masterdata immer frisch

**Files:**
- Create: `app/bam_app/standard.py`
- Test: `app/tests/test_standard.py`

- [ ] **Step 1: Test schreiben**

```python
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from bam_app import standard


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                   check=True, capture_output=True)


@pytest.fixture
def origin(root, name, tmp_path):
    """A local repository that plays GitHub."""
    repo = tmp_path / "origin"
    v0 = repo / "bam_masterdata" / "datamodel" / "v0"
    v0.mkdir(parents=True)
    shutil.copy(root / "projects" / name / "datamodel" / "vocabularies.py", v0 / "vocabularies.py")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    return repo


def commit_change(origin):
    (origin / "bam_masterdata" / "datamodel" / "v0" / "more.py").write_text("X = 1\n", encoding="utf-8")
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "second")


def test_first_update_clones_and_builds(origin, tmp_path):
    ws = tmp_path / "arbeitsordner"
    up = standard.update(ws, clone=tmp_path / "clone", ref="main", url=str(origin))
    assert up.fresh and up.rebuilt and len(up.sha) == 40 and up.ref == "main"
    assert json.loads((ws / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == up.sha
    assert standard.age(up.checked_at) < 60


def test_unchanged_commit_builds_nothing(origin, tmp_path):
    ws, clone, built = tmp_path / "arbeitsordner", tmp_path / "clone", []
    standard.update(ws, clone=clone, url=str(origin))
    up = standard.update(ws, clone=clone, url=str(origin), build=lambda c, r: built.append(1))
    assert up.fresh and not up.rebuilt and built == []


def test_new_commit_is_fetched_and_rebuilt(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    first = standard.update(ws, clone=clone, url=str(origin))
    commit_change(origin)
    second = standard.update(ws, clone=clone, url=str(origin))
    assert second.rebuilt and second.sha != first.sha


def test_without_connection_the_old_state_stays(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    first = standard.update(ws, clone=clone, url=str(origin))
    origin.rename(tmp_path / "weg")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert not up.fresh and up.sha == first.sha and up.reason and up.checked_at == ""


def test_no_clone_and_no_connection(tmp_path):
    up = standard.update(tmp_path / "arbeitsordner", clone=tmp_path / "clone", url=str(tmp_path / "gibt_es_nicht"))
    assert not up.fresh and up.sha == "" and up.reason


def test_unknown_ref(origin, tmp_path):
    up = standard.update(tmp_path / "arbeitsordner", clone=tmp_path / "clone", ref="v9.9.9", url=str(origin))
    assert not up.fresh and "v9.9.9" in up.reason


def test_index_diff_and_what_touches_a_project(tmp_path):
    old = {"types": [{"code": "SAMPLE", "properties": [{"code": "$NAME"}], "terms": []},
                     {"code": "LEVEL", "properties": [], "terms": [{"code": "LOW"}]},
                     {"code": "GONE", "properties": [], "terms": []},
                     {"code": None, "properties": [], "terms": []}]}
    new = {"types": [{"code": "SAMPLE", "properties": [{"code": "$NAME"}, {"code": "ALIAS"}], "terms": []},
                     {"code": "LEVEL", "properties": [], "terms": [{"code": "LOW"}]},
                     {"code": "SAMPLE.BATCH", "properties": [], "terms": []},
                     {"code": "OTHER.NEW", "properties": [], "terms": []}]}
    changes = standard.diff(standard.index(old), standard.index(new))
    assert changes == {"added": ["OTHER.NEW", "SAMPLE.BATCH"], "removed": ["GONE"],
                       "changed": [{"code": "SAMPLE", "added": ["ALIAS"], "removed": []}]}
    (tmp_path / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.BATCH", "parent_class": "Sample"}],
                                                       "vocabularies": [], "reused_types": ["SAMPLE"]}), encoding="utf-8")
    (tmp_path / "gap-report.md").write_text("| `GONE` | Typ | a.py:1 | vorhanden | |", encoding="utf-8")
    assert standard.touches(changes, tmp_path) == {"now_in_standard": ["SAMPLE.BATCH"], "used_changed": ["GONE", "SAMPLE"]}
    assert standard.touches({"added": ["OTHER.NEW"], "removed": [], "changed": []}, tmp_path) == {"now_in_standard": [], "used_changed": []}


def test_age():
    now = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
    assert standard.age((now - timedelta(hours=2)).isoformat(), now) == 7200


def test_ensure_installed_installs_the_clone_when_it_is_not_the_one_in_use(tmp_path, monkeypatch):
    calls = []

    class Done:
        returncode, stderr, stdout = 0, "", ""

    monkeypatch.setattr(standard.importlib.util, "find_spec", lambda n: None)
    assert standard.ensure_installed(tmp_path, run=lambda cmd, **kw: calls.append(cmd) or Done()) == ""
    assert calls[0][-3:] == ["-e", str(tmp_path), "pybis==1.37.4"]
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_standard.py -q`
Expected: FAIL mit `ImportError: cannot import name 'standard'`

- [ ] **Step 3: Implementieren**

```python
"""bam-masterdata is a living project: fetch it fresh from GitHub, rebuild the catalog, compare with last time."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import backend

URL = "https://github.com/BAMresearch/bam-masterdata.git"
CLONE = Path.home() / ".bam_app" / "bam-masterdata"
MAX_AGE_CHECK = 3600        # seconds: do not ask GitHub again within the hour
MAX_AGE_SEND = 24 * 3600    # seconds: checkpoint D needs a check at most this old


@dataclass
class Update:
    fresh: bool           # True: GitHub answered and the checkout is on the newest state of ref
    ref: str
    sha: str = ""
    date: str = ""        # commit date
    checked_at: str = ""  # when GitHub answered (UTC, ISO); empty when it did not
    rebuilt: bool = False
    reason: str = ""      # why it is not fresh


def _git(clone: Path, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, timeout=timeout)


def _head(clone: Path) -> tuple[str, str]:
    if not (Path(clone) / ".git").exists():
        return "", ""
    return _git(clone, "rev-parse", "HEAD").stdout.strip(), _git(clone, "log", "-1", "--format=%cs").stdout.strip()


def fetch(clone: Path, ref: str, url: str = URL) -> tuple[bool, str]:
    """Clone or fetch, then check out the newest state of a branch or a tag. (ok, reason)"""
    clone = Path(clone)
    try:
        if not (clone / ".git").exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "--quiet", url, str(clone)], capture_output=True, text=True, timeout=600)
        else:
            r = _git(clone, "fetch", "--quiet", "--tags", "--prune", "origin")
        if r.returncode:
            return False, (r.stderr or r.stdout).strip() or "git meldet einen Fehler"
        branch = _git(clone, "rev-parse", "--verify", "--quiet", f"origin/{ref}").returncode == 0
        r = _git(clone, "checkout", "--quiet", "--detach", f"origin/{ref}" if branch else ref)
        if r.returncode:
            return False, f"Den Stand „{ref}“ gibt es in bam-masterdata nicht."
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return True, ""


def age(checked_at: str, now: datetime | None = None) -> float:
    return ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(checked_at)).total_seconds()


def update(ws_root: Path, clone: Path = CLONE, ref: str = backend.STANDARD_REF, url: str = URL, build=None,
           now: datetime | None = None) -> Update:
    """Make the workspace catalog match the newest standard. Rebuilds only when the commit changed."""
    ok, reason = fetch(clone, ref, url)
    sha, date = _head(clone)
    if not ok:
        return Update(fresh=False, ref=ref, sha=sha, date=date, reason=reason)
    cat_file = Path(ws_root) / "generated" / "catalog.json"
    have = json.loads(cat_file.read_text(encoding="utf-8")).get("sha") if cat_file.is_file() else None
    rebuilt = have != sha
    if rebuilt:
        (build or backend.build_catalog)(clone, ws_root)
    return Update(fresh=True, ref=ref, sha=sha, date=date, rebuilt=rebuilt,
                  checked_at=(now or datetime.now(timezone.utc)).isoformat(timespec="seconds"))


def index(catalog: dict) -> dict[str, list[str]]:
    """code -> codes of its properties and terms. Small enough to keep one per project."""
    return {t["code"]: sorted({p["code"] for p in t.get("properties") or []} | {x["code"] for x in t.get("terms") or []})
            for t in catalog["types"] if t.get("code")}


def diff(old: dict[str, list[str]], new: dict[str, list[str]]) -> dict:
    changed = []
    for code in sorted(old.keys() & new.keys()):
        added, removed = sorted(set(new[code]) - set(old[code])), sorted(set(old[code]) - set(new[code]))
        if added or removed:
            changed.append({"code": code, "added": added, "removed": removed})
    return {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()), "changed": changed}


def touches(changes: dict, pdir: Path) -> dict:
    """Which changes of the standard concern this project.

    now_in_standard: the project wants to request it as new, and now it exists
    used_changed:    the project uses it, and it changed or disappeared
    """
    pdir = Path(pdir)
    text = "".join((pdir / n).read_text(encoding="utf-8") for n in ("design.json", "gap-report.md", "spec.json")
                   if (pdir / n).is_file())
    wanted: set[str] = set()
    for n in ("design.json", "spec.json"):
        if (pdir / n).is_file():
            data = json.loads((pdir / n).read_text(encoding="utf-8"))
            wanted |= {x["code"] for key in ("object_types", "vocabularies") for x in data.get(key) or []}

    def used(code: str) -> bool:
        return f'"{code}"' in text or f"`{code}`" in text

    moved = [c["code"] for c in changes["changed"]] + changes["removed"]
    return {"now_in_standard": sorted(set(changes["added"]) & wanted),
            "used_changed": sorted(c for c in moved if used(c) and c not in wanted)}


def ensure_installed(clone: Path = CLONE, run=subprocess.run) -> str:
    """bam_masterdata must be importable from the clone (editable install), so that import test and checker
    use the same state as the catalog. Returns "" or the reason why the install failed."""
    spec = importlib.util.find_spec("bam_masterdata")
    if spec and spec.origin and Path(clone).resolve() in Path(spec.origin).resolve().parents:
        return ""
    r = run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
             "-e", str(clone), "pybis==1.37.4"], capture_output=True, text=True)
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_standard.py -q`
Expected: `9 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/standard.py app/tests/test_standard.py
git commit -m "app: keep bam-masterdata fresh from GitHub and compare with the last state"
```

---

### Nacharbeit zu Task 1 und 2 (nach der Qualitätsprüfung)

Die Qualitätsprüfung hat `standard.py` in der Fassung oben zurückgewiesen (ein kritischer, zwölf wichtige Befunde,
die meisten mit lokalen Git-Ablagen nachgestellt). Das Modul wurde ersetzt (Commits `06a3e5a` und `401064d`).
**Maßgeblich ist die Datei im Repository, nicht mehr die Codeblöcke von Task 1 und 2.**

| Befund | Jetzt |
|---|---|
| Ein nicht lesbarer Commit auf `main` oder ein beschädigter Katalog ließ `update()` bei jeder Abfrage abstürzen | `update()` wirft nie; der Klon geht auf den Stand des Katalogs zurück, `Update.kind == "build"` |
| Gelöschter Zweig: der lokale Zweig des ersten Klons galt als frisch | Es zählt nur `refs/remotes/origin/<ref>` oder `refs/tags/<ref>` |
| Lokale Änderungen im Klon, verschobene Marke, andere Adresse, unbrauchbarer Klon | `checkout --force`, `clean`, `fetch --force --prune-tags`, `remote set-url`, beiseitelegen und neu klonen |
| Jeder Fehlschlag sah gleich aus | `Update.kind` (git, network, ref, clone, busy, build), `reason` als deutscher Satz, `detail` für das Protokoll |
| Git konnte auf eine Anmeldung oder eine stehende Verbindung warten | keine Rückfragen (`GIT_TERMINAL_PROMPT=0`, kein Credential-Helper, `stdin` zu), Ausgabe in Dateien statt Pipes, `http.lowSpeedTime` |
| Zwei Aktualisierungen gleichzeitig | Sperrdatei neben dem Klon; der Katalog wird über eine Zwischendatei ersetzt |
| Vergleich übersah geerbte Felder, geänderte Feldeigenschaften und Felder, die das Projekt neu beantragen will | `index` führt je Feld Code, Datentyp, Ziel und Pflichtangabe (eigene und geerbte) und je Begriff den Code; `diff` liefert `properties_added` |
| Umgebung für Git: Filter nach Namensteilen ließ Schlüssel mit anderen Namen durch | Erlaubnisliste (Pfade, Proxy, Zertifikate) |
| `ensure_installed` (pip install des Klons) | entfernt; `backend` setzt den Klon für Importtest und checker an den Anfang von `PYTHONPATH`; fehlt ein Paket, nennt `validators.datamodel` es |

Neue Schnittstelle für Task 5: `standard.RETRY_AFTER`; `standard.age("")` ist unendlich; `Update.kind`, `.reason`, `.detail`.

---

Die Nachprüfung hat das Modul freigegeben und weitere Punkte benannt; `9dfe664` und `7c63ee5` schließen sie: Die Sperre
der App ist jetzt eine Sperre des Betriebssystems auf der geöffneten Datei (ein Absturz hinterlässt keine); liegen
gebliebene Sperrdateien von Git werden entfernt; ein Ordner ohne die Markierung `.git/bam_app` gilt nicht als Klon der App
und wird beiseitegelegt statt überschrieben; ein Fehlschlag von Git gilt nur dann als fehlende Verbindung, wenn seine
Meldung danach aussieht. Ein `checker`, der nicht lief oder abgestürzt ist, zählt nicht mehr als bestanden, und ein
Importfehler innerhalb von bam-masterdata gilt als Einrichtungsproblem, nicht als Fehler der KI. Die Tests benutzen nie
den echten Klon unter `~/.bam_app`.

Von Hand im BAM-Netz zu prüfen (Task 8): Erreicht Git mit der eingeschränkten Umgebung GitHub durch den Proxy? Braucht
der Proxy Zugangsdaten aus dem Git Credential Manager, scheitert der Abruf jetzt immer; dann muss `http.proxy` in der
Git-Konfiguration der Person stehen. Ein Python mit `._pth`-Datei (eingebettete Verteilung) beachtet `PYTHONPATH` nicht;
dort lädt der checker die installierte Fassung statt des Klons.

---

### Task 3: `openbis.py`, Anmeldung, Rollen, Aktionen

**Files:**
- Create: `app/bam_app/openbis.py`
- Test: `app/tests/test_openbis.py`

- [ ] **Step 1: Test schreiben**

```python
import pytest

from bam_app import openbis
from bam_app.openbis import NotAllowed, Session
from bam_app.state import State
from bam_app.workspace import Workspace

FO = "as.dto.{}.fetchoptions.{}FetchOptions"
ROLES = {"objects": [
    {"role": "ADMIN", "roleLevel": "SPACE", "space": {"code": "ANNA"}, "project": None,
     "user": {"userId": "anna"}, "authorizationGroup": None},
    {"role": "USER", "roleLevel": "SPACE", "space": {"code": "FB00_EQUIPMENT"}, "project": None, "user": None,
     "authorizationGroup": {"code": "FB00", "users": [{"userId": "anna"}, {"userId": "ben"}]}},
    {"role": "USER", "roleLevel": "PROJECT", "space": None, "project": {"identifier": {"identifier": "/BAM_EQUIPMENT/FB00_OPEN"}},
     "user": None, "authorizationGroup": {"code": "FB00", "users": [{"userId": "anna"}]}},
    {"role": "ADMIN", "roleLevel": "INSTANCE", "space": None, "project": None,
     "user": {"userId": "ben"}, "authorizationGroup": None},
]}


def session(call, instance="https://playground.datastore.bam.de"):
    return Session(instance=instance, call=call, user="anna")


def test_roles_of_the_signed_in_person_direct_and_through_groups():
    seen = []

    def call(method, *params):
        seen.append((method, params))
        return ROLES

    roles = openbis.roles(session(call))
    assert seen[0][0] == "searchRoleAssignments"
    assert roles == [
        {"role": "ADMIN", "level": "SPACE", "space": "ANNA", "project": None, "via": "direkt"},
        {"role": "USER", "level": "SPACE", "space": "FB00_EQUIPMENT", "project": None, "via": "FB00"},
        {"role": "USER", "level": "PROJECT", "space": None, "project": "/BAM_EQUIPMENT/FB00_OPEN", "via": "FB00"},
    ]


def test_roles_not_readable_is_none():
    def call(method, *params):
        raise RuntimeError("Access denied")

    assert openbis.roles(session(call)) is None


def test_what_the_person_may_do():
    roles = openbis.roles(session(lambda m, *p: ROLES))
    assert openbis.can(roles, "ANNA", "/ANNA/AG_NANO") == {"create_project": True, "create_objects": True, "instance_admin": False}
    assert openbis.can(roles, "FB00_EQUIPMENT", "/FB00_EQUIPMENT/X") == {"create_project": False, "create_objects": True, "instance_admin": False}
    assert openbis.can(roles, "BAM_EQUIPMENT", "/BAM_EQUIPMENT/FB00_OPEN")["create_objects"]
    assert openbis.can(roles, "FREMD", "/FREMD/X") == {"create_project": False, "create_objects": False, "instance_admin": False}


def test_dry_run_through_the_session(root, name, openbis_fake):
    ws = Workspace(root)
    s = session(openbis_fake, ws.load(name)["instance"])
    code, text = openbis.run(ws, name, "trockenlauf", s, State.new(ws.project_dir(name)))
    assert code == 0 and "Trockenlauf" in text


def test_creating_needs_checkpoint_e_and_a_confirmation(root, name, openbis_fake):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    s = session(openbis_fake, ws.load(name)["instance"])
    with pytest.raises(NotAllowed, match="Prüfpunkt E"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="bestätigt"):
        openbis.run(ws, name, "anlegen", s, state)
    code, _ = openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    assert code == 0 and "/TEST_SPACE/AG_NANO/AG-01" in openbis_fake.samples


def test_wrong_instance_is_refused(root, name, openbis_fake):
    ws = Workspace(root)
    with pytest.raises(NotAllowed, match="Instanz"):
        openbis.run(ws, name, "lesen", session(openbis_fake, "https://andere.bam.de"), State.new(ws.project_dir(name)))


def test_login_needs_a_token_or_name_and_password(monkeypatch):
    monkeypatch.delenv("OPENBIS_TOKEN", raising=False)
    with pytest.raises(openbis.LoginError):
        openbis.login("https://playground.datastore.bam.de")
```

In `app/tests/conftest.py` einen zweiten Namen für das gefälschte openBIS ergänzen, weil `openbis` in diesem Test das Modul ist:

```python
@pytest.fixture
def openbis_fake(openbis):
    return openbis
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_openbis.py -q`
Expected: FAIL mit `ImportError: cannot import name 'openbis'`

- [ ] **Step 3: Implementieren**

```python
"""openBIS for the app: sign in, read the person's own roles, run the four bridge actions with the app's locks.

The token lives in this process only. It is never written anywhere and never handed to an AI provider.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

from . import backend
from .state import State
from .workspace import Workspace

ACTIONS = ("lesen", "pruefen", "trockenlauf", "anlegen")
MANAGE = {"ADMIN", "POWER_USER"}          # may create projects in a space
WRITE = {"ADMIN", "POWER_USER", "USER"}   # may create collections and objects


class LoginError(RuntimeError):
    pass


class NotAllowed(RuntimeError):
    """The app refuses the action (checkpoint missing, not confirmed, wrong instance)."""


@dataclass
class Session:
    instance: str
    call: Callable                      # call(method, *params): openBIS V3 JSON API
    user: str
    close: Callable[[], None] = lambda: None


def login(instance: str, token: str | None = None, user: str | None = None, password: str | None = None) -> Session:
    """Personal access token (argument or OPENBIS_TOKEN), else user name and password. Needs pybis."""
    token = (token or os.environ.get("OPENBIS_TOKEN", "")).strip()
    if not token and not (user and password):
        raise LoginError("Zur Anmeldung braucht die App ein Token oder Benutzername und Passwort.")
    try:
        if token:
            o, call = backend.bridge.connect(instance, token)
        else:
            from pybis import Openbis

            o = Openbis(instance)
            o.login(user, password, save_token=False)
            call = backend.bridge.v3_caller(o)
        who = _whoami(call) or user or ""
    except LoginError:
        raise
    except Exception as e:  # noqa: BLE001 - network, certificate, wrong password: one message for the person
        raise LoginError(f"Anmeldung an {instance} ging nicht ({e}). VPN an? Adresse richtig?") from e
    return Session(instance=instance.rstrip("/"), call=call, user=who, close=o.logout)


def _whoami(call) -> str:
    try:
        info = call("getSessionInformation") or {}
    except Exception:  # noqa: BLE001
        return ""
    return info.get("userName") or (info.get("person") or {}).get("userId") or ""


def roles(session: Session) -> list[dict] | None:
    """Role assignments of the signed-in person, direct or through a group. None when they cannot be read."""
    T, fo = backend.bridge.T, "as.dto.{}.fetchoptions.{}FetchOptions"
    person = T(fo.format("person", "Person"))
    fetch = T(fo.format("roleassignment", "RoleAssignment"), space=T(fo.format("space", "Space")),
              project=T(fo.format("project", "Project")), user=person,
              authorizationGroup=T(fo.format("authorizationgroup", "AuthorizationGroup"), users=person))
    try:
        res = session.call("searchRoleAssignments", T("as.dto.roleassignment.search.RoleAssignmentSearchCriteria"), fetch)
        ref = backend.bridge.Deref(res)
        out = []
        for ra in res.get("objects", []):
            ra = ref(ra)
            user = ref(ra["user"])["userId"] if ra.get("user") else None
            group = ref(ra["authorizationGroup"]) if ra.get("authorizationGroup") else None
            members = {ref(u)["userId"] for u in (group or {}).get("users") or []}
            if user != session.user and session.user not in members:
                continue
            out.append({
                "role": ra["role"], "level": ra["roleLevel"],
                "space": ref(ra["space"])["code"] if ra.get("space") else None,
                "project": backend.bridge.ident(ref(ra["project"])["identifier"]) if ra.get("project") else None,
                "via": group["code"] if group else "direkt",
            })
        return out
    except Exception:  # noqa: BLE001 - not permitted or another server version: the app then works without this check
        return None


def can(role_list: list[dict], space: str, project: str) -> dict:
    """What the person may do in a space / project (identifier /SPACE/PROJECT)."""
    space, project = space.upper(), project.upper()
    inst = [r for r in role_list if r["level"] == "INSTANCE"]
    sp = [r for r in role_list if r["level"] == "SPACE" and (r["space"] or "").upper() == space]
    pj = [r for r in role_list if r["level"] == "PROJECT" and (r["project"] or "").upper() == project]
    return {"create_project": any(r["role"] in MANAGE for r in inst + sp),
            "create_objects": any(r["role"] in WRITE for r in inst + sp + pj),
            "instance_admin": any(r["role"] == "ADMIN" for r in inst)}


def run(ws: Workspace, name: str, action: str, session: Session, state: State, confirmed: bool = False) -> tuple[int, str]:
    """lesen | pruefen | trockenlauf | anlegen. Same files as tools/bruecke.py. Returns (exit code, output).

    anlegen only after checkpoint E and with an explicit confirmation; it creates what is missing and refuses
    while the check reports gaps (exit code 2).
    """
    if action not in ACTIONS:
        raise ValueError(action)
    prj = ws.load(name)
    if prj["instance"].rstrip("/") != session.instance.rstrip("/"):
        raise NotAllowed(f"Sie sind an {session.instance} angemeldet, das Projekt gehört zur Instanz {prj['instance']}.")
    if action == "anlegen":
        if state.gate("E") != "freigegeben":
            raise NotAllowed("Anlegen ist erst nach freigegebenem Prüfpunkt E möglich.")
        if not confirmed:
            raise NotAllowed("Das Anlegen wurde nicht bestätigt.")
    return backend.bridge_run(prj, action, session.call, yes=True)
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_openbis.py -q`
Expected: `7 passed`

- [ ] **Step 5: Rollenabfrage an einer echten Instanz prüfen (von Hand, im BAM-Netz)**

Die Form der Antwort von `searchRoleAssignments` ist aus der Dokumentation abgeleitet, nicht gemessen (Spezifikation 12.5). Einmal ausführen, mit gesetztem `OPENBIS_TOKEN`:

```bash
python -m pip install pybis==1.37.4
python -c "import sys; sys.path.insert(0,'app'); from bam_app import openbis; s = openbis.login('https://playground.datastore.bam.de'); print(s.user); print(openbis.roles(s))"
```

Erwartet: der eigene Benutzername und eine Liste, in der der eigene Home Space mit `ADMIN` auf Ebene `SPACE` vorkommt. Kommt `None`: Die Abfrage ist mit normalen Rechten nicht erlaubt oder die Felder heißen anders. Dann die Ausgabe von `s.call("searchRoleAssignments", …)` ansehen, `roles()` anpassen und die Testdaten `ROLES` auf die echte Form bringen. Die App läuft auch mit `None` weiter, nur ohne vorgezogene Rechteprüfung.

- [ ] **Step 6: Commit**

```bash
git add app/bam_app/openbis.py app/tests/test_openbis.py app/tests/conftest.py
git commit -m "app: openBIS session, own roles and guarded bridge actions"
```

---

### Nacharbeit zu Task 3 (nach der Qualitätsprüfung)

Die Qualitätsprüfung hat `openbis.py` in der Fassung oben zurückgewiesen; das Modul wurde ersetzt (Commit `1d72ac8`).
**Maßgeblich ist die Datei im Repository, nicht mehr der Codeblock von Task 3.**

| Befund | Jetzt |
|---|---|
| Ein Fehlertext des Servers (abgelaufene Sitzung) trug das Token bis in den Text für die Person | `openbis.clean` streicht das Token aus jedem Text, der das Modul verlässt; Fehler werden ohne die ursprüngliche Ausnahme weitergegeben |
| `login` nahm ein Token an, das nicht funktioniert | Die Anmeldung gilt erst, wenn die Instanz bestätigt, wer angemeldet ist |
| Prüfpunkt E war nicht an den Trockenlauf gebunden, den die Person gesehen hat | `run` merkt sich nach dem Trockenlauf `build.dryrun_sha` (Objektliste und angehängte Dateien) und legt nur an, wenn es noch stimmt |
| `anlegen` legte in dem Space an, den `structure.json` nennt | Nur im eigenen Space und Projekt laut `project.yaml`, nur aus `structure.json` des Projekts |
| Abgelaufene Sitzung sah aus wie jeder andere Fehler | `openbis.SessionExpired`; der Ablauf bittet um neue Anmeldung |
| Rechte auf einer Test-Instanz mit Instanz-Rolle | `can()` liefert `only_by_instance_role`; der Ablauf weist darauf hin |

Neue Schnittstelle für Task 5 und 7: `openbis.SessionExpired`, `openbis.plan_sha(datei)`, `Session.secret`,
`can()["only_by_instance_role"]`; `run` wirft `backend.ToolError` mit einem Text, der gezeigt werden darf.

Die Nachprüfung fand das Token auf keinem Weg mehr und zwei neue Lücken, die `cf26711` schließt: Ein Trockenlauf
zählt nur für die Instanz, auf der er lief (`build.dryrun_instance`, `openbis.dry_run_current(ws, name, state)`), und ob
eine Sitzung abgelaufen ist, fragt die App beim Server nach, statt es aus dem Wortlaut eines Fehlers zu schließen.

Weiterhin nur an einer echten Instanz zu klären (Step 5): Antwortform und Erlaubnis von `searchRoleAssignments` für
Nicht-Admins, `getSessionInformation` mit einem Token, der Wortlaut des Fehlers bei abgelaufener Sitzung, welche Rolle
`createProjects` braucht.

---

### Task 4: Testhelfer `kit.py`

**Files:**
- Create: `app/tests/kit.py`
- Test: `app/tests/test_kit.py`

- [ ] **Step 1: Test schreiben**

```python
import kit

from bam_app import tiers
from bam_app.workspace import Workspace


def test_script_knows_every_task(root):
    script = kit.Script(Workspace(root).project_dir("synthese"))
    assert all(callable(getattr(script, task_id, None)) for task_id in tiers.BASE)


def test_new_project_takes_the_settings_of_the_finished_one(root):
    ws = kit.new_project(root)
    assert ws.load(kit.NEW)["read_projects"] == ws.load("synthese")["read_projects"]
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_kit.py -q`
Expected: FAIL mit `ModuleNotFoundError: No module named 'kit'`

- [ ] **Step 3: Implementieren**

```python
"""Test kit: a scripted fake AI with a plausible result for every task, built from the finished synthesis project."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import yaml

from bam_app import backend, steps
from bam_app.openbis import Session
from bam_app.providers.fake import FakeProvider
from bam_app.workspace import Workspace

NEW = "neu"
HEAD = "| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n"


def gap_report(design: dict) -> str:
    rows = [f"| `{x['code']}` | {kind} | – | fehlt | |"
            for kind, key in (("Typ", "object_types"), ("Vokabular", "vocabularies")) for x in design[key]]
    return ("# Abgleich\n\n## NUTZEN\n\n" + HEAD
            + "| `EXPERIMENTAL_STEP` | Typ | bam_masterdata/datamodel/v0/object_types.py:235 | vorhanden | |\n\n"
            + "## NEU\n\n" + HEAD + "\n".join(rows) + f"\n\n## Zusammenfassung\n\nNUTZEN 1, NEU {len(rows)}\n")


def reuse_only(design: dict) -> str:
    """A report in which everything is found in the standard: nothing to request."""
    rows = [f"| `{x['code']}` | {kind} | bam_masterdata/datamodel/v0/object_types.py:1 | vorhanden | |"
            for kind, key in (("Typ", "object_types"), ("Vokabular", "vocabularies")) for x in design[key]]
    return "# Abgleich\n\n## NUTZEN\n\n" + HEAD + "\n".join(rows) + f"\n\n## Zusammenfassung\n\nNUTZEN {len(rows)}\n"


class Script:
    """Fake AI: one method per task. `done` is a project folder with finished results."""

    def __init__(self, done: Path, rounds: int = 1, gap: str | None = None):
        self.done, self.rounds, self.gap, self.asked = Path(done), rounds, gap, 0

    def __call__(self, task):
        return getattr(self, task.id)(task)

    def _copy(self, task, *rels):
        for rel in rels:
            (task.out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.done / rel, task.out / rel)

    def _write(self, task, rel, text):
        (task.out / rel).parent.mkdir(parents=True, exist_ok=True)
        (task.out / rel).write_text(text, encoding="utf-8")

    def interview_runde(self, task):
        self.asked += 1
        fertig = self.asked > self.rounds
        self._write(task, "runde.json", json.dumps({
            "fertig": fertig, "schritt": "01 Einwaage / Weighing",
            "verstanden": "Fünf Schritte von der Einwaage bis zur TEM-Aufnahme.",
            "fragen": [] if fertig else [{"id": "f1", "frage": "Welche Waage benutzen Sie?", "vorschlag": "Analysenwaage"}],
        }, ensure_ascii=False))

    def prd(self, task):
        self._copy(task, "prd.md")
        self._write(task, "ablauf.md", "# Ablauf\n\n| Nr. | Schritt | Was passiert |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n")

    def inventar_auswertung(self, task):
        self._write(task, "inventory.md", "# Ist-Stand\n\n## Stand\n\n## Standard-Typen\n\n## Altbestand\n\n## Geräte\n\n## Vergebene Codes\n")

    def anforderungen(self, task):
        steps_ = [{"no": f"{i:02d}", "name": f"Step {i}//Schritt {i}", "data_items": [{"name": "x"}], "equipment": [], "files": []}
                  for i in range(1, 6)]
        self._write(task, "requirements.json", json.dumps({
            "subject": {"name": "Batch//Charge"}, "series": {"definition": "one route"}, "domain_decisions": [],
            "new_objects": "nein", "workflow_steps": steps_}))

    def struktur(self, task):
        self._copy(task, "design.json")
        self._write(task, "design.md", "# Struktur\n")

    def abgleich(self, task):
        design = json.loads((task.inp / "design.json").read_text(encoding="utf-8"))
        self._write(task, "gap-report.md", self.gap or gap_report(design))

    def datenmodell(self, task):
        self._copy(task, "datamodel/object_types.py", "datamodel/vocabularies.py")

    def antragstexte(self, task):
        self._write(task, "request/issue.md", "## Summary\n\nFB 0.0 documents the synthesis of silver nanoparticles.\n")
        self._write(task, "request/mail.txt", "Hallo Data-Store-Team,\n\n<Issue-Link>\n")

    def nachfrage(self, task):
        self._write(task, "request/nachfrage.md", "Still missing:\n\n" + (task.inp / "delivery_check.md").read_text(encoding="utf-8"))

    def objektliste(self, task):
        self._copy(task, "structure.json")

    def gegenpruefung(self, task):          # medium and large projects get a review run; this one finds nothing
        self._write(task, "befunde.json", json.dumps({"befunde": []}))


def new_project(root: Path, done: str = "synthese", name: str = NEW) -> Workspace:
    """A fresh project with the same openBIS settings as the finished one."""
    ws = Workspace(root)
    if name not in ws.project_names():
        cfg = yaml.safe_load((ws.project_dir(done) / "project.yaml").read_text(encoding="utf-8"))
        ws.create_project(name, title=cfg["title"], title_en=cfg["title_en"], division=cfg["division"],
                          instance=cfg["instance"], space=cfg["space"], project=cfg["project"],
                          inventory_projects=cfg["inventory_projects"])
    return ws


def session(root: Path, call) -> Session:
    return Session(instance=Workspace(root).load("synthese")["instance"], call=call, user="anna")


def make_flow(root: Path, script: Script | None = None, **kw) -> steps.Flow:
    ws = new_project(root)
    return steps.open_flow(ws, NEW, FakeProvider(script or Script(ws.project_dir("synthese"))), user="anna", **kw)


def spec_stub(monkeypatch, root: Path) -> None:
    """Import test and checker need bam-masterdata installed. Tests take the finished spec.json and a checker
    that found nothing instead (a checker that did not run is no pass: validators.datamodel)."""
    spec = json.loads((Path(root) / "projects" / "synthese" / "spec.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(backend, "export_spec", lambda datamodel: (spec, ""))
    monkeypatch.setattr(backend, "checker", lambda datamodel, scratch: {"ran": True, "errors": 0, "warnings": 0, "warning_texts": []})


def drive(flow: steps.Flow, stop_at: str | None = None, limit: int = 40) -> steps.Stop:
    """Answer every stop the way a content person would, until the flow ends or reaches stop_at (kind or gate)."""
    for _ in range(limit):
        stop = steps.advance(flow)
        if stop.kind in ("fertig", "fehler", "admin") or (stop_at is not None and stop_at in (stop.kind, stop.gate)):
            return stop
        if stop.kind == "fragen":
            steps.answer_round(flow, {q["id"]: "Antwort" for q in stop.data["fragen"]})
        elif stop.kind == "freigabe":
            assert steps.decide(flow, stop.gate, f"{stop.gate} freigegeben") is None
        elif stop.kind == "vorprojekt":
            steps.choose_precedent(flow, None, "new", "anderer Ablauf")
        elif stop.kind == "senden":
            steps.sent(flow, steps.ISSUES + "123")
        elif stop.kind == "openbis":
            assert flow.session is not None, "the test must provide a session"
            assert stop.data.get("confirm"), stop.text
            flow.confirm_apply = True
    raise AssertionError("the flow does not end")
```

- [ ] **Step 4: Test laufen lassen**

`kit.py` importiert `bam_app.steps`, das erst in Task 5 entsteht. Der Test läuft deshalb erst dort grün.

Run: `python -m pytest app/tests/test_kit.py -q`
Expected: FAIL mit `ImportError: cannot import name 'steps'`

- [ ] **Step 5: Commit**

```bash
git add app/tests/kit.py app/tests/test_kit.py
git commit -m "app tests: scripted fake AI for every task"
```

---

### Task 5: `steps.py`, die Schrittfolge

**Files:**
- Create: `app/bam_app/steps.py`
- Test: `app/tests/test_steps.py`

- [ ] **Step 1: Test schreiben**

```python
import json

import kit

from bam_app import steps


def test_whole_workflow_without_network(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "fertig", stop.text
    s, p = flow.ctx.state, flow.ctx.pdir
    assert [s.gate(g) for g in "ABCDE"] == ["freigegeben"] * 5
    assert all(steps._done(s, n) for n in range(1, 9))
    assert "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples
    assert "| 8 | Struktur anlegen | erledigt |" in (p / "STATUS.md").read_text(encoding="utf-8")
    assert "issues/123" in (p / "request" / "mail.txt").read_text(encoding="utf-8")
    assert s.data["size"]["class"] == "klein" and s.data["precedent"]["mode"] == "new"
    for page in ("prd", "struktur", "antrag", "trockenlauf"):
        assert (p / "review" / f"{page}.html").is_file()
    assert json.loads((p / "spec.json").read_text(encoding="utf-8"))["object_types"]


def test_interview_starts_with_the_persons_own_words(root):
    flow = kit.make_flow(root)
    first = steps.advance(flow)
    assert first.kind == "fragen" and first.data["fragen"][0]["id"] == "ablauf"
    assert flow.ctx.provider.calls == []                       # the first round needs no AI
    steps.answer_round(flow, {"ablauf": "Einwaage, Synthese, Aufreinigung, DLS, TEM"})
    text = (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    assert "## Runde 1: Ablauf in eigenen Worten" in text and "| Einwaage, Synthese, Aufreinigung, DLS, TEM | Person |" in text
    second = steps.advance(flow)
    assert second.kind == "fragen" and second.data["fragen"][0]["frage"] == "Welche Waage benutzen Sie?"
    assert steps.advance(flow).data == second.data and len(flow.ctx.provider.calls) == 1   # asked once, waits for the answer
    steps.answer_round(flow, {"f1": ""})
    assert "| Welche Waage benutzen Sie? | offen | – |" in (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    third = steps.advance(flow)
    assert (third.kind, third.gate) == ("freigabe", "A") and third.page.name == "prd.html"


def test_without_a_session_the_flow_asks_for_openbis(root):
    flow = kit.make_flow(root)
    stop = kit.drive(flow, stop_at="openbis")
    assert stop.kind == "openbis" and stop.data["action"] == "lesen" and stop.data["instance"].startswith("https://")
    assert flow.ctx.state.gate("A") == "freigegeben" and steps._done(flow.ctx.state, 2)

def test_changed_prd_after_approval_redoes_what_was_made_from_it(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    calls = len(flow.ctx.provider.calls)
    with (p / "prd.md").open("a", encoding="utf-8") as f:
        f.write("\nNachtrag: Schritt 06 Lagerung.\n")
    stop = steps.advance(flow)
    assert stop.gate == "A" and s.gate("B") == "offen" and s.gate("E") == "offen"
    assert not (p / "requirements.json").exists() and "size" not in s.data
    assert steps.decide(flow, "A", "A freigegeben") is None
    assert steps.advance(flow).gate == "B"
    again = flow.ctx.provider.calls[calls:]
    assert [task.id for task in again] == ["anforderungen", "struktur"]
    assert "geändert" in (again[-1].inp / "revision.md").read_text(encoding="utf-8")    # revised, not designed from scratch
    assert not (again[-1].inp / "feedback.md").exists()                                 # and not as a wish of the person
    assert any("Schritt 4 wird wiederholt" in e["text"] for e in s.data["log"])


def test_changed_structure_redoes_comparison_request_and_objects(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    design = json.loads((p / "design.json").read_text(encoding="utf-8"))
    design["section_names_de"] = {**design.get("section_names_de", {}), "Extra": "Zusatz"}
    (p / "design.json").write_text(json.dumps(design, ensure_ascii=False, indent=1), encoding="utf-8")
    stop = steps.advance(flow)
    assert stop.gate == "B"                                      # the approval of the structure no longer counts
    assert s.gate("C") == "offen" and s.gate("D") == "offen" and s.gate("E") == "offen"
    assert not s.data["request"]["built"] and not s.data["build"]["structure"]
    assert not any(steps._done(s, n) for n in (4, 5, 6, 7, 8))

def test_steps_done_without_a_record_are_followed_from_now_on(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    flow.ctx.state.data["made_from"] = {}                     # as in a project taken over from variant 2
    flow.ctx.state.save()
    again = kit.make_flow(root, session=kit.session(root, openbis))
    assert sorted(again.ctx.state.data["made_from"]) == ["4", "5", "6", "8"]     # 8: the list of objects exists


def test_no_request_left_means_no_request_is_rebuilt(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    script = kit.Script(kit.new_project(root).project_dir("synthese"))
    flow = kit.make_flow(root, script, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    design = json.loads((p / "design.json").read_text(encoding="utf-8"))
    script.gap = kit.reuse_only(design)                        # the standard now has everything
    s.data["steps"].pop("5")                                   # as after a change of the standard that touches the project
    stop = steps.advance(flow)
    assert s.gate("C") == "entfällt" and s.gate("D") == "entfällt" and "6" not in s.data["made_from"]
    calls = len(flow.ctx.provider.calls)
    steps.advance(flow)
    assert s.gate("C") == "entfällt" and [t.id for t in flow.ctx.provider.calls[calls:]] == []   # no datenmodell run
    assert stop.kind != "fehler", stop.text
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_steps.py app/tests/test_kit.py -q`
Expected: FAIL mit `ImportError: cannot import name 'steps'`

- [ ] **Step 3: Implementieren**

```python
"""The fixed sequence: eight steps, five checkpoints.

advance() does everything that needs no person and returns why it stopped. The caller answers the stop
(answer_round, decide, choose_precedent, sent, a session, a confirmation) and calls advance() again.
Every step function returns None when its step is done, else the Stop.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import backend, openbis, sizing, standard, tasks, validators
from . import profile as profiles
from .catalog import SPECS
from .providers.base import Provider
from .state import GATES, State, is_approval, sha
from .workspace import Workspace

VIEW = {"A": "prd", "B": "struktur", "C": "antrag", "E": "trockenlauf"}
REDO = {"A": "prd", "B": "struktur", "C": "abgleich", "E": "objektliste"}   # task that takes a change request
GATE_STEP = {"A": 2, "B": 4, "C": 6, "D": 6, "E": 8}
# what the result of a step was made from; when one of these files changes later, the step is done again
SOURCES = {4: ("prd.md", "ablauf.md"), 5: ("design.json",), 6: ("design.json", "gap-report.md"), 8: ("design.json", "prd.md")}
PRD_CHANGED = ("Die Anforderungen (in/prd.md, in/ablauf.md, in/requirements.json) wurden nach der letzten Freigabe geändert. "
               "Passen Sie die Struktur an den neuen Stand an und ändern Sie nur, was dafür nötig ist.")
ISSUES = "https://github.com/BAMresearch/bam-masterdata/issues/"
FIRST_ROUND = {"fertig": False, "schritt": "Ablauf in eigenen Worten", "verstanden": "", "fragen": [{
    "id": "ablauf",
    "frage": "Beschreiben Sie Ihren Ablauf in Stichpunkten: Welche Schritte gibt es, in welcher Reihenfolge, "
             "und worum dreht er sich (Probe, Charge, Bauteil …)?"}]}


class NotReady(RuntimeError):
    """The answer cannot be accepted yet; the message says what has to happen first."""


@dataclass
class Stop:
    kind: str                    # fragen | freigabe | vorprojekt | openbis | senden | admin | fehler | fertig
    text: str = ""
    gate: str | None = None
    page: Path | None = None
    data: dict = field(default_factory=dict)


@dataclass
class Flow:
    ctx: tasks.Ctx
    user: str
    session: openbis.Session | None = None
    refresh_standard: Callable[[], standard.Update] | None = None   # None: work with the catalog that is there
    confirm_apply: bool = False
    notes: list[str] = field(default_factory=list)      # for the person since the last stop; the caller shows and clears them
    relogin: str = ""                                   # the action for which a new sign-in was just asked


def _done(s: State, n: int) -> bool:
    return s.data["steps"].get(str(n), {}).get("state") in ("done", "skipped")


def _read(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))     # like the validators: a BOM is tolerated


def _newest(pdir: Path, kind: str) -> dict | None:
    found = sorted((pdir / "reports").glob(f"{kind}_*.json"))
    return _read(found[-1]) if found else None


def open_flow(ws: Workspace, name: str, provider: Provider, user: str, session: openbis.Session | None = None,
              refresh_standard: Callable[[], standard.Update] | None = None) -> Flow:
    pdir = ws.project_dir(name)
    s = State.load(pdir) or State.new(pdir)
    division = ws.load(name)["cfg"].get("division", "")
    ctx = tasks.Ctx(ws=ws, name=name, provider=provider, state=s, profile=profiles.for_division(ws, division),
                    rule=profiles.provider_rule(ws, division))
    # where each step stands inside; projects taken over from variant 2 start from what is already done
    s.data.setdefault("interview", {"round": 0, "pending": False, "done": _done(s, 2)})
    s.data.setdefault("design", {"done": _done(s, 4)})
    s.data.setdefault("request", {"built": _done(s, 6)})
    s.data.setdefault("build", {"structure": (pdir / "structure.json").is_file(), "dryrun": False})
    made = s.data.setdefault("made_from", {})        # see steps.SOURCES
    for step, sources in SOURCES.items():     # done without a record (taken over from variant 2): followed from now on
        done = s.data["steps"].get(str(step), {}).get("state") == "done" or (step == 8 and s.data["build"]["structure"])
        if done and str(step) not in made:
            made[str(step)] = {rel: sha(pdir / rel) for rel in sources if (pdir / rel).is_file()}
    s.data["provider"] = {"id": provider.id}
    return Flow(ctx=ctx, user=user, session=session, refresh_standard=refresh_standard)


def _division(f: Flow) -> str:
    return f.ctx.ws.load(f.ctx.name)["cfg"].get("division", "")


def _task(f: Flow, task_id: str, **kw) -> Stop | None:
    res = tasks.run_task(f.ctx, SPECS[task_id], **kw)
    f.notes += res.notes
    if res.ok:
        return None
    return Stop("fehler", "\n".join(res.errors),
                data={"task": task_id, "provider_error": res.provider_error.value if res.provider_error else None,
                      "setup_problem": res.setup_problem})


def _page(f: Flow, gate: str, text: str) -> Stop:
    try:
        page = backend.render_review(f.ctx.ws.root, f.ctx.name, VIEW[gate])
    except backend.ToolError as e:
        return Stop("fehler", str(e))
    return Stop("freigabe", text, gate=gate, page=page)


def _need_session(f: Flow, action: str, text: str) -> Stop:
    return Stop("openbis", text, data={"action": action, "instance": f.ctx.ws.load(f.ctx.name)["instance"]})


def _openbis(f: Flow, action: str, confirmed: bool = False) -> tuple[int, str] | Stop:
    try:
        res = openbis.run(f.ctx.ws, f.ctx.name, action, f.session, f.ctx.state, confirmed=confirmed)
        f.relogin = ""
        return res
    except openbis.NotAllowed as e:
        return Stop("fehler", str(e))
    except openbis.SessionExpired as e:
        f.session.close()
        f.session = None
        if f.relogin == action:          # a new sign-in did not help: do not ask again and again
            f.relogin = ""
            return Stop("fehler", "openBIS nimmt die Anmeldung für diese Aktion auch nach erneutem Anmelden nicht an. "
                                  "Bitte prüfen Sie Ihr Token und wenden Sie sich sonst an das Data-Store-Team.")
        f.relogin = action
        return _need_session(f, action, str(e))
    except backend.ToolError as e:      # openbis.run has struck the token out of this text
        return Stop("fehler", f"openBIS hat die Aktion nicht ausgeführt. VPN an? Instanz richtig?\n{e}")
    except Exception as e:  # noqa: BLE001 - anything else: only its kind, the text is not ours to show
        return Stop("fehler", f"openBIS ist nicht erreichbar oder hat den Aufruf abgelehnt ({type(e).__name__}). "
                              "VPN an? Instanz richtig?")


# --------------------------------------------------------------------------------------------
# standard: always fresh


def _write_ref(pdir: Path, value: str) -> None:
    path = pdir / "project.yaml"
    text, line = path.read_text(encoding="utf-8"), f"bam_masterdata: {value}"
    new, n = re.subn(r"(?m)^bam_masterdata:.*$", line, text)
    path.write_text(new if n else text.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")


def _standard(f: Flow, force: bool = False) -> Stop | None:
    if f.refresh_standard is None:
        return None
    s, p = f.ctx.state, f.ctx.pdir
    last = s.data.get("standard") or {}
    if not force and last.get("checked_at") and standard.age(last["checked_at"]) < standard.MAX_AGE_CHECK:
        return None
    if not force and last.get("tried_at") and standard.age(last["tried_at"]) < standard.RETRY_AFTER:
        return None                                   # the last attempt just failed: do not hold up every step again
    up = f.refresh_standard()
    catalog = f.ctx.ws.root / "generated" / "catalog.json"
    if not up.fresh:
        s.data["standard"] = {**last, "tried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "problem": up.reason}
        if up.rebuilt:        # no connection, but the catalog was built from the copy that is there: say which state
            s.log(f"Katalog aus der vorhandenen Kopie von bam-masterdata gebaut (Stand {up.sha[:7]} vom {up.date}), "
                  "nicht frisch von GitHub geprüft")
            _write_ref(p, f"{up.ref}@{up.sha[:7]} (nicht frisch geprüft)")
        if not catalog.is_file():
            return Stop("fehler", f"Der Standard (bam-masterdata) liegt noch nicht vor. {up.reason}",
                        data={"standard": up.kind, "detail": up.detail})
        msg = f"Standard nicht aktualisiert: {up.reason} Es gilt der Stand vom {(last.get('checked_at') or 'unbekannt')[:10]}."
        if not s.data["log"] or s.data["log"][-1]["text"] != msg:
            s.log(msg)
        return None
    new_index, index_file = standard.index(_read(catalog)), p / "standard_index.json"
    if index_file.is_file() and last.get("sha") != up.sha:
        hit = standard.touches(standard.diff(_read(index_file), new_index), p)
        if hit["now_in_standard"] or hit["used_changed"]:
            s.data["steps"].pop("5", None)
            s.data["notes"]["standard"] = hit
            s.log("Der Standard hat sich geändert und berührt das Projekt, der Abgleich läuft neu"
                  + (": inzwischen im Standard: " + ", ".join(hit["now_in_standard"]) if hit["now_in_standard"] else ""))
        else:
            s.log(f"Standard aktualisiert auf {up.ref}@{up.sha[:7]}, ohne Auswirkungen auf das Projekt")
    index_file.write_text(json.dumps(new_index, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    s.data["standard"] = {"ref": up.ref, "sha": up.sha, "date": up.date, "checked_at": up.checked_at}
    _write_ref(p, f"{up.ref}@{up.sha[:7]}")
    return None


def _reopen_stale(f: Flow) -> None:
    """An approved file changed: the approval no longer counts and its step is open again."""
    s = f.ctx.state
    for gate in GATES:
        if s.gate(gate) == "veraltet":
            s.log(f"Freigabe {gate} gilt nicht mehr: {', '.join(s.stale_files(gate))} geändert")
            del s.data["gates"][gate]
            s.data["steps"].pop(str(GATE_STEP[gate]), None)
            if gate == "E":
                s.data["build"]["dryrun"] = False


def _made(f: Flow, step: int) -> None:
    """Remember what the result of a step was made from."""
    p = f.ctx.pdir
    f.ctx.state.data["made_from"][str(step)] = {rel: sha(p / rel) for rel in SOURCES[step] if (p / rel).is_file()}


def _follow_sources(f: Flow) -> None:
    """A step whose sources changed since its result was made is done again, with its checkpoints.

    This is what carries a change down the chain: a new PRD gives new requirements and a revised structure, a
    changed structure gives a new comparison, a new request and a new list of objects. Without it, a re-approved
    checkpoint would let the later steps go on with results made from the old state.
    """
    s, p = f.ctx.state, f.ctx.pdir
    made = s.data["made_from"]
    for step in (4, 5, 6, 8):
        was = made.get(str(step))
        if not was:
            continue
        changed = [rel for rel, h in was.items() if not (p / rel).is_file() or sha(p / rel) != h]
        if not changed:
            continue
        del made[str(step)]
        s.log(f"Schritt {step} wird wiederholt: {', '.join(changed)} geändert")
        s.data["steps"].pop(str(step), None)
        if step == 4:
            (p / "requirements.json").unlink(missing_ok=True)      # derived from the PRD, never approved by a person
            size = s.data.pop("size", None)
            if size and size.get("set_by") == "person":
                s.log("Die von Hand gesetzte Projektgröße wird neu gezählt; bei Bedarf bitte erneut verschieben")
            s.data["design"] = {"done": False, "revise": (p / "design.json").is_file()}
            s.data["gates"].pop("B", None)
        elif step == 6:
            s.data["request"] = {"built": False}
            s.data["steps"].pop("7", None)
            for gate in ("C", "D"):
                s.data["gates"].pop(gate, None)
        elif step == 8:
            s.data["build"] = {"structure": False, "dryrun": False}
            s.data["gates"].pop("E", None)


# --------------------------------------------------------------------------------------------
# the eight steps


def _s1(f: Flow) -> Stop | None:
    stop = _standard(f)
    if stop:
        return stop
    s = f.ctx.state
    if not _done(s, 1):
        if not (f.ctx.ws.root / "generated" / "catalog.json").is_file():
            return Stop("fehler", "Im Arbeitsordner fehlt der Katalog des Standards (generated/catalog.json).")
        st = s.data.get("standard") or {}
        s.step_done(1, f"Standard {st['ref']}@{st['sha'][:7]} vom {st['date']}" if st.get("sha") else "Katalog vorhanden")
    return None


def _s2(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 2):
        return None
    if s.gate("A") == "freigegeben":
        s.step_done(2, "prd.md")
        return None
    iv = s.data["interview"]
    if iv["done"]:
        return _page(f, "A", "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?")
    if iv["pending"]:
        return Stop("fragen", data=_read(p / "runde.json"))
    if iv["round"] == 0:
        (p / "runde.json").write_text(json.dumps(FIRST_ROUND, ensure_ascii=False), encoding="utf-8")
        iv.update(round=1, pending=True)
        return Stop("fragen", data=FIRST_ROUND)
    stop = _task(f, "interview_runde")
    if stop:
        return stop
    runde = _read(p / "runde.json")
    if not runde["fertig"]:
        iv.update(round=iv["round"] + 1, pending=True)
        return Stop("fragen", runde.get("verstanden", ""), data=runde)
    stop = _task(f, "prd")
    if stop:
        return stop
    iv["done"] = True
    return _page(f, "A", "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?")


def _inventory_ok(prj: dict) -> bool:
    """The export exists, is at most seven days old and covers the projects named in project.yaml."""
    if not prj["inventory"].is_file():
        return False
    inv = _read(prj["inventory"])
    try:
        collected = datetime.fromisoformat(inv["collected"])
    except (KeyError, ValueError):
        return False
    fresh = datetime.now(timezone.utc) - collected < timedelta(days=7)
    return fresh and {p.upper() for p in inv.get("read_projects", [])} == set(prj["read_projects"])


def _s3(f: Flow) -> Stop | None:
    s = f.ctx.state
    if _done(s, 3):
        return None
    prj = f.ctx.ws.load(f.ctx.name)
    if not _inventory_ok(prj):
        if f.session is None:
            return _need_session(f, "lesen", "Bitte melden Sie sich an openBIS an, damit die App den Stand der Instanz lesen kann. "
                                             "Gelesen werden nur Typen und die Projekte aus den Einstellungen, keine Messdaten.")
        res = _openbis(f, "lesen")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
    stop = _task(f, "inventar_auswertung")
    if stop:
        return stop
    s.step_done(3, prj["inventory"].name)
    return None


def _s4(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 4):
        return None
    if s.gate("B") == "freigegeben":
        s.step_done(4, f"Variante {s.data['gates']['B'].get('variant') or _read(p / 'design.json').get('variant', '')}")
        return None
    question = "Bitte prüfen Sie die Struktur: Würde jemand im Labor die Serientabelle so lesen wollen?"
    if s.data["design"]["done"]:
        return _page(f, "B", question)
    if not (p / "requirements.json").is_file():
        stop = _task(f, "anforderungen")
        if stop:
            return stop
    if not s.data.get("size"):
        s.data["size"] = sizing.measure(_read(p / "requirements.json"))
    if s.data.get("precedent") is None:
        found = profiles.precedents(f.ctx.ws, _division(f), f.ctx.profile, exclude=f.ctx.name)
        if found:
            return Stop("vorprojekt", "Im Fachbereich gibt es Projekte mit freigegebener Struktur. Möchten Sie eine davon "
                                      "übernehmen, anpassen oder neu entwerfen?", data={"precedents": found})
        s.data["precedent"] = {"project": None, "mode": "new", "note": ""}
    pre, extra = s.data["precedent"], {}
    if pre["project"] and pre["mode"] in ("adopt", "adapt"):
        extra["vorprojekt/design.json"] = f.ctx.ws.project_dir(pre["project"]) / "design.json"
        extra["vorprojekt/hinweis.md"] = f"Vorprojekt: {pre['project']}. " + (
            "Die Struktur unverändert auf den neuen Ablauf übertragen." if pre["mode"] == "adopt" else f"Anpassen: {pre['note']}")
    revise = bool(s.data["design"].get("revise")) and (p / "design.json").is_file()
    stop = _task(f, "struktur", extra=extra, revision=PRD_CHANGED if revise else None)   # revise what is there
    if stop:
        return stop
    s.data["design"] = {"done": True}
    _made(f, 4)
    return _page(f, "B", question)


def _s5(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 5):
        return None
    report = p / "gap-report.md"
    before = report.read_text(encoding="utf-8") if report.is_file() else None
    stop = _task(f, "abgleich", extra={"bausteine.json": profiles.building_blocks(f.ctx.ws, _division(f), exclude=f.ctx.name)})
    if stop:
        return stop
    _made(f, 5)
    text = report.read_text(encoding="utf-8")
    if before is not None and text != before:      # a repeated run with another result: the request is built again
        s.data["request"] = {"built": False}
        s.data["made_from"].pop("6", None)
        for key, group in ((("6", "7"), "steps"), (("C", "D"), "gates")):
            for k in key:
                s.data[group].pop(k, None)
    s.step_done(5, ", ".join(f"{k} {v}" for k, v in validators.gap_classes(text).items() if v))
    if not validators.needs_request(text):
        for gate in ("C", "D"):
            s.skip_gate(gate, "nichts zu beantragen")
        for n in (6, 7):
            s.step_done(n, "nichts zu beantragen", skipped=True)
        s.data["made_from"].pop("6", None)          # there is no request any more that could follow its sources
    return None


def _s6(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 6):
        return None
    if not s.data["request"]["built"]:
        stop = _task(f, "datenmodell")
        if stop:
            return stop
        problems = validators.declarative_folder(p / "datamodel")     # these files get loaded: nothing unchecked among them
        if problems:
            return Stop("fehler", "Im Ordner datamodel liegt etwas, das die App nicht laden darf:\n" + "\n".join(problems))
        spec, err = backend.export_spec(p / "datamodel")
        if spec is None:
            return Stop("fehler", f"Die neuen Klassen lassen sich nicht laden: {err}")
        backend.bridge.write_json(p / "spec.json", spec)
        try:
            backend.build_request(f.ctx.ws.root, f.ctx.name)
        except backend.ToolError as e:
            return Stop("fehler", str(e))
        stop = _task(f, "antragstexte")
        if stop:
            return stop
        s.data["request"]["built"] = True
        _made(f, 6)
    if s.gate("C") != "freigegeben":
        return _page(f, "C", "Bitte prüfen Sie den Antrag: Ist jedes neue Element wirklich neu, oder reicht ein vorhandenes?")
    if s.gate("D") != "freigegeben":
        return Stop("senden", "Bitte senden Sie den Antrag selbst: Issue bei bam-masterdata anlegen, dann die Mail an "
                              "datastore@bam.de. Tragen Sie danach den Link des Issues ein.",
                    gate="D", page=p / "review" / "antrag.html",
                    data={"issue": str(p / "request" / "issue.md"), "mail": str(p / "request" / "mail.txt"),
                          "url": ISSUES + "new"})
    s.step_done(6, s.data["gates"]["D"].get("note") or "gesendet")
    return None


def _s7(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 7):
        return None
    if f.session is None:
        return _need_session(f, "pruefen", "Bitte melden Sie sich an openBIS an. Die App prüft, ob alles Beantragte angelegt ist.")
    res = _openbis(f, "pruefen")
    if isinstance(res, Stop):
        return res
    if res[0] == 0:
        s.step_done(7, "bereit")
        return None
    admin = [m for m in (_newest(p, "check") or {"missing": []})["missing"] if m["who"] == "admin"]
    if not admin:
        s.step_done(7, "nur Geräte oder eigene Angaben fehlen")
        return None
    if s.data.get("delivery") != admin or not (p / "request" / "nachfrage.md").is_file():
        stop = _task(f, "nachfrage")
        if stop:
            return stop
        s.data["delivery"] = admin
    return Stop("admin", "Auf der Instanz fehlt noch etwas, das nur das Data-Store-Team anlegen kann. Eine Nachfrage für "
                         "das Issue liegt bereit.", data={"missing": admin, "followup": str(p / "request" / "nachfrage.md")})


def _rights(f: Flow) -> Stop | None:
    """Before the dry run: may the person create this at all? Skipped when the roles cannot be read."""
    def note(text: str) -> None:
        if text not in f.notes:
            f.notes.append(text)

    role_list = openbis.roles(f.session)
    if role_list is None:
        note("Ihre Rechte auf der Instanz ließen sich nicht vorab prüfen. openBIS prüft sie beim Anlegen selbst.")
        return None
    structure = _read(f.ctx.pdir / "structure.json")
    space = structure["space"].upper()
    project = f"/{space}/{structure['project']['code']}".upper()
    may = openbis.can(role_list, space, project)
    prj = f.ctx.ws.load(f.ctx.name)
    exists = project in (_read(prj["inventory"]).get("projects", []) if prj["inventory"].is_file() else [])
    if not exists and not may["create_project"]:
        return Stop("fehler", f"Sie dürfen im Space {space} kein Projekt anlegen. Das können dort nur Data Store Steward "
                              "oder Fachbereichsleitung. Im eigenen Home Space dürfen Sie es selbst.", data={"rights": may})
    if not may["create_objects"]:
        return Stop("fehler", f"Sie haben in {project} kein Schreibrecht. Bitte wenden Sie sich an Ihren Data Store Steward.",
                    data={"rights": may})
    if may["only_by_instance_role"]:
        note("Auf dieser Instanz dürfen Sie das nur, weil Sie dort eine Rolle für die ganze Instanz haben (Test-Instanz). "
             "Auf der Haupt-Instanz des Data Store gelten nur die Rechte in Ihrem eigenen Space.")
    return None


def _s8(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 8):
        return None
    b = s.data["build"]
    if not b["structure"]:
        stop = _task(f, "objektliste")
        if stop:
            return stop
        b.update(structure=True, dryrun=False)
        _made(f, 8)
    if b["structure"] and not (p / "structure.json").is_file():
        b.update(structure=False, dryrun=False)  # the list is gone: it is written again
        s.data["gates"].pop("E", None)
        return _s8(f)
    if b["dryrun"] and not openbis.dry_run_current(f.ctx.ws, f.ctx.name, s):
        b["dryrun"] = False                      # list, attached file or instance changed: the person must see the new plan
        s.data["gates"].pop("E", None)
    if not b["dryrun"]:
        if f.session is None:
            return _need_session(f, "trockenlauf", "Bitte melden Sie sich an openBIS an. Der Trockenlauf zeigt, was angelegt würde, und ändert nichts.")
        stop = _rights(f)
        if stop:
            return stop
        res = _openbis(f, "trockenlauf")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
        b["dryrun"] = True
    if s.gate("E") != "freigegeben":
        return _page(f, "E", "Bitte prüfen Sie den Trockenlauf: richtige Instanz, richtiger Space, genau das Erwartete?")
    if f.session is None:
        return _need_session(f, "anlegen", "Bitte melden Sie sich an openBIS an, um die Struktur anzulegen.")
    stop = _rights(f)                            # again: the person may have signed in anew, as someone else
    if stop:
        return stop
    if not f.confirm_apply:
        plan, prj = _newest(p, "dryrun") or {"created": []}, f.ctx.ws.load(f.ctx.name)
        where = f"/{prj['cfg']['space']}/{prj['cfg']['project']}".upper()
        return Stop("openbis", f"{len(plan['created'])} Einträge auf {prj['instance']} in {where} anlegen? Angelegt wird "
                               "nur, was fehlt; nichts wird geändert oder gelöscht.",
                    data={"action": "anlegen", "confirm": True, "instance": prj["instance"], "space": prj["cfg"]["space"],
                          "project": where, "count": len(plan["created"])})
    f.confirm_apply = False
    res = _openbis(f, "anlegen", confirmed=True)
    if isinstance(res, Stop):
        return res
    if res[0] != 0:
        return Stop("fehler", res[1])
    s.step_done(8, "angelegt")
    return None


def advance(f: Flow) -> Stop:
    _reopen_stale(f)
    _follow_sources(f)
    stop = None
    for step in (_s1, _s2, _s3, _s4, _s5, _s6, _s7, _s8):
        stop = step(f)
        if stop is not None:
            break
    f.ctx.state.save()
    return stop or Stop("fertig", "Alle Schritte sind erledigt. Die Struktur steht auf der Instanz.")


# --------------------------------------------------------------------------------------------
# answers to a stop


def _cell(text: str) -> str:
    return " ".join((text or "").split()).replace("|", "/")


def answer_round(f: Flow, answers: dict[str, str]) -> None:
    """Append the round to interview.md. The app keeps the record, not the AI provider."""
    s, p = f.ctx.state, f.ctx.pdir
    iv, runde = s.data["interview"], _read(p / "runde.json")
    lines = ["", f"## Runde {iv['round']}: {runde.get('schritt', '')} ({date.today().isoformat()})", "",
             "| Frage | Antwort | Quelle |", "|---|---|---|"]
    for q in runde["fragen"]:
        a = _cell(answers.get(q["id"], ""))
        lines.append(f"| {_cell(q['frage'])} | {a or 'offen'} | {'Person' if a else '–'} |")
    lines += ["", f"**Verstanden:** {runde.get('verstanden', '')}", ""]
    with open(p / "interview.md", "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    iv["pending"] = False
    s.save()


def choose_precedent(f: Flow, project: str | None, mode: str, note: str = "") -> None:
    """mode: adopt (take the structure over), adapt (take it over with changes, note says which), new."""
    if mode not in ("adopt", "adapt", "new") or (mode != "new" and not project):
        raise ValueError(mode)
    s = f.ctx.state
    if mode == "new":
        offered = profiles.precedents(f.ctx.ws, _division(f), f.ctx.profile, exclude=f.ctx.name)
        if offered:
            s.deviate("vorprojekt", offered[0]["project"], "neu entwerfen", note or "ohne Angabe")
        project = None
    s.data["precedent"] = {"project": project, "mode": mode, "note": note}
    s.save()


def decide(f: Flow, gate: str, text: str) -> Stop | None:
    """Answer to a checkpoint. An approval is recorded; anything else is a change request and goes back to the AI.

    Returns a Stop only when the revision failed.
    """
    s, p = f.ctx.state, f.ctx.pdir
    wanted = re.search(r"\((?:Variante|variant)\s+([A-Za-z0-9]+)\)", text or "")
    if is_approval(gate, text):
        if gate == "B" and wanted and wanted.group(1) != _read(p / "design.json").get("variant"):
            text = f"Bitte Variante {wanted.group(1)} ausarbeiten."   # approved a variant that is not worked out yet
        else:
            if gate == "E" and not (_newest(p, "check") or {}).get("ready"):
                raise NotReady("Der Trockenlauf meldet noch Lücken. Eine Freigabe ist erst möglich, wenn nichts mehr fehlt.")
            s.approve(gate, by=f.user, text=text, variant=wanted.group(1) if wanted else None)
            s.log(f"◆ {gate}: {text.strip()}")
            s.save()
            return None
    extra = {"bausteine.json": profiles.building_blocks(f.ctx.ws, _division(f), exclude=f.ctx.name)} if gate == "C" else None
    stop = _task(f, REDO[gate], feedback=text, extra=extra)
    if stop:
        return stop
    if gate == "C":
        s.data["request"] = {"built": False}
    if gate == "E":
        s.data["build"]["dryrun"] = False
    s.log(f"◆ {gate}: Änderung verlangt, {REDO[gate]} überarbeitet")
    s.save()
    return None


def sent(f: Flow, link: str) -> None:
    """Checkpoint D: the person has sent the request and gives the link of the issue."""
    s, p = f.ctx.state, f.ctx.pdir
    link = (link or "").strip()
    if not link.startswith(ISSUES) or not link[len(ISSUES):].strip("/").isdigit():
        raise ValueError(f"Das ist kein Link auf ein Issue bei bam-masterdata (erwartet: {ISSUES}<Nummer>).")
    if s.gate("C") != "freigegeben":
        raise NotReady("Prüfpunkt C ist noch nicht freigegeben.")
    if f.refresh_standard is not None:
        stop = _standard(f, force=True)
        st = s.data.get("standard") or {}
        if stop or not st.get("checked_at") or standard.age(st["checked_at"]) > standard.MAX_AGE_SEND:
            raise NotReady("Vor dem Senden muss der Standard frisch von GitHub geprüft sein (höchstens 24 Stunden alt), "
                           "damit Sie nichts beantragen, das es inzwischen gibt. "
                           + (st.get("problem") or "Bitte Verbindung prüfen und erneut versuchen."))
        if not _done(s, 5):
            s.save()
            raise NotReady("Der Standard hat sich inzwischen geändert und berührt Ihren Antrag. Der Abgleich läuft neu; "
                           "bitte prüfen Sie danach erneut.")
    mail = p / "request" / "mail.txt"
    mail.write_text(mail.read_text(encoding="utf-8").replace("<Issue-Link>", link), encoding="utf-8")
    s.approve("D", by=f.user, text="D freigegeben", note=f"gesendet: {link}")
    s.log(f"◆ D: Antrag gesendet, {link}")
    s.save()
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_steps.py app/tests/test_kit.py -q`
Expected: `9 passed`. Hält `test_whole_workflow_without_network` mit `fehler` an, steht in `stop.text`, welches Werkzeug oder welcher Prüfer widersprochen hat; die Abspiel-KI in `kit.py` muss dann für diese Aufgabe eine Datei mehr oder anders liefern.

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/steps.py app/tests/test_steps.py
git commit -m "app: the eight steps with five checkpoints"
```

---

### Task 6: Sonderfälle der Schrittfolge

**Files:**
- Test: `app/tests/test_steps_cases.py`
- Modify: `app/bam_app/steps.py` nur, falls ein Test eine Lücke zeigt

Diese Tests sichern das Verhalten aus Task 5 an den Stellen, an denen ein Fehler teuer wäre. Sie sollen ohne Änderung am Code bestehen. Scheitert einer, ist das ein Fehler in `steps.py`, der dort behoben wird.

- [ ] **Step 1: Test schreiben**

```python
import json
import shutil
from datetime import datetime, timedelta, timezone

import kit
import pytest
import yaml

from bam_app import openbis as ob
from bam_app import standard, steps
from bam_app.state import State
from bam_app.workspace import Workspace


def test_change_request_goes_back_to_the_ai_and_is_no_approval(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="A")
    calls = len(flow.ctx.provider.calls)
    assert steps.decide(flow, "A", "Abschnitt 3: Schritt 04 fehlt") is None
    last = flow.ctx.provider.calls[-1]
    assert len(flow.ctx.provider.calls) == calls + 1 and last.id == "prd"
    assert (last.inp / "feedback.md").read_text(encoding="utf-8") == "Abschnitt 3: Schritt 04 fehlt"
    assert flow.ctx.state.gate("A") == "offen" and steps.advance(flow).gate == "A"


def test_changed_file_reopens_the_approval(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="openbis")
    assert steps._done(flow.ctx.state, 2)
    with open(flow.ctx.pdir / "prd.md", "a", encoding="utf-8") as fh:
        fh.write("\nNachtrag von Hand\n")
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "A") and not steps._done(flow.ctx.state, 2)
    assert "gilt nicht mehr: prd.md" in flow.ctx.state.data["log"][-1]["text"]


def earlier_project(root, name="frueher"):
    ws = Workspace(root)
    shutil.copytree(ws.project_dir("synthese"), ws.project_dir(name))
    s = State.new(ws.project_dir(name))
    s.approve("B", by="ben", text="B freigegeben")
    s.save()


def test_earlier_project_is_offered_and_handed_to_the_design_task(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow, stop_at="vorprojekt")
    assert [x["project"] for x in stop.data["precedents"]] == ["frueher"]
    steps.choose_precedent(flow, "frueher", "adapt", "ohne TEM")
    assert kit.drive(flow, stop_at="B").gate == "B"
    task = next(t for t in flow.ctx.provider.calls if t.id == "struktur")
    assert (task.inp / "vorprojekt" / "design.json").is_file()
    assert "frueher" in (task.inp / "vorprojekt" / "hinweis.md").read_text(encoding="utf-8")
    assert "Anpassen: ohne TEM" in (task.inp / "vorprojekt" / "hinweis.md").read_text(encoding="utf-8")


def test_designing_anew_despite_an_earlier_project_is_recorded(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="B")                      # drive() answers "new"
    d = flow.ctx.state.data["deviations"][0]
    assert (d["setting"], d["recommended"], d["chosen"], d["reason"]) == ("vorprojekt", "frueher", "neu entwerfen", "anderer Ablauf")


def test_nothing_to_request_skips_request_and_delivery(root, openbis):
    ws = kit.new_project(root)
    design = json.loads((ws.project_dir("synthese") / "design.json").read_text(encoding="utf-8"))
    script = kit.Script(ws.project_dir("synthese"), gap=kit.reuse_only(design))     # every code is found in the standard
    flow = kit.make_flow(root, script=script, session=kit.session(root, openbis))
    stop = kit.drive(flow, stop_at="E")
    s = flow.ctx.state
    assert stop.gate == "E" and s.gate("C") == "entfällt" and s.gate("D") == "entfällt"
    assert s.data["steps"]["6"]["state"] == "skipped" and s.data["steps"]["7"]["state"] == "skipped"
    assert not any(t.id == "datenmodell" for t in flow.ctx.provider.calls)


def test_missing_type_on_the_instance_waits_for_the_admin(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    del openbis.types["SAMPLE.NANOPARTICLE_BATCH"]
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "admin" and any("SAMPLE.NANOPARTICLE_BATCH" in m["what"] for m in stop.data["missing"])
    assert "SAMPLE.NANOPARTICLE_BATCH" in (flow.ctx.pdir / "request" / "nachfrage.md").read_text(encoding="utf-8")
    asked = sum(t.id == "nachfrage" for t in flow.ctx.provider.calls)
    assert steps.advance(flow).kind == "admin"
    assert sum(t.id == "nachfrage" for t in flow.ctx.provider.calls) == asked        # same gaps: not written again


def test_checkpoint_e_cannot_be_approved_while_the_check_reports_gaps(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")
    report = sorted((flow.ctx.pdir / "reports").glob("check_*.json"))[-1]
    data = json.loads(report.read_text(encoding="utf-8"))
    report.write_text(json.dumps({**data, "ready": False}), encoding="utf-8")
    with pytest.raises(steps.NotReady, match="Lücken"):
        steps.decide(flow, "E", "E freigegeben")
    assert flow.ctx.state.gate("E") == "offen"


def test_no_right_to_create_the_project_stops_before_the_dry_run(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    monkeypatch.setattr(ob, "roles", lambda session: [{"role": "USER", "level": "SPACE", "space": "TEST_SPACE", "project": None, "via": "FB00"}])
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "fehler" and "kein Projekt anlegen" in stop.text
    assert not list((flow.ctx.pdir / "reports").glob("dryrun_*.json"))


def test_approving_another_variant_is_a_change_request(root, openbis):
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="B")
    assert steps.decide(flow, "B", "B freigegeben (Variante ZZ)") is None
    last = flow.ctx.provider.calls[-1]
    assert last.id == "struktur" and (last.inp / "feedback.md").read_text(encoding="utf-8") == "Bitte Variante ZZ ausarbeiten."
    assert flow.ctx.state.gate("B") == "offen"


# ---- standard: always fresh


class Standard:
    """Plays standard.update: returns what the test sets and can rewrite the workspace catalog."""

    def __init__(self, root):
        self.root, self.sha, self.fresh, self.calls = root, "a" * 40, True, 0

    def change(self, sha, edit):
        path = self.root / "generated" / "catalog.json"
        cat = json.loads(path.read_text(encoding="utf-8"))
        edit(cat["types"])
        cat["sha"] = self.sha = sha
        path.write_text(json.dumps(cat), encoding="utf-8")

    def __call__(self):
        self.calls += 1
        if not self.fresh:
            return standard.Update(fresh=False, ref="main", sha=self.sha, kind="network",
                                   reason="GitHub ist nicht erreichbar (Netz, Proxy oder Zeitüberschreitung).")
        return standard.Update(fresh=True, ref="main", sha=self.sha, date="2026-11-24",
                               checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def age_check(flow, hours):
    st = flow.ctx.state.data["standard"]
    st["checked_at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


def test_standard_is_recorded_and_asked_at_most_once_an_hour(root):
    std = Standard(root)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)
    steps.advance(flow)
    assert std.calls == 1 and flow.ctx.state.data["standard"]["sha"] == "a" * 40
    assert yaml.safe_load((flow.ctx.pdir / "project.yaml").read_text(encoding="utf-8"))["bam_masterdata"] == "main@aaaaaaa"
    assert (flow.ctx.pdir / "standard_index.json").is_file()
    age_check(flow, 2)
    steps.advance(flow)
    assert std.calls == 2


def test_standard_change_that_touches_the_project_repeats_the_comparison(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    assert steps._done(flow.ctx.state, 5)
    std.change("b" * 40, lambda types: types.append({"code": "SAMPLE.NANOPARTICLE_BATCH", "properties": [], "terms": []}))
    age_check(flow, 2)
    before = sum(t.id == "abgleich" for t in flow.ctx.provider.calls)
    steps.advance(flow)
    assert sum(t.id == "abgleich" for t in flow.ctx.provider.calls) == before + 1
    assert flow.ctx.state.data["notes"]["standard"]["now_in_standard"] == ["SAMPLE.NANOPARTICLE_BATCH"]
    assert any("inzwischen im Standard: SAMPLE.NANOPARTICLE_BATCH" in e["text"] for e in flow.ctx.state.data["log"])


def test_standard_change_elsewhere_changes_nothing_in_the_project(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    std.change("c" * 40, lambda types: types.append({"code": "GANZ.ANDERES", "properties": [], "terms": []}))
    age_check(flow, 2)
    before = len(flow.ctx.provider.calls)
    assert steps.advance(flow).gate == "C" and len(flow.ctx.provider.calls) == before
    assert "ohne Auswirkungen" in flow.ctx.state.data["log"][-1]["text"]
    assert flow.ctx.state.data["standard"]["sha"] == "c" * 40


def test_without_github_work_goes_on_but_sending_is_blocked(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="senden")
    std.fresh = False
    age_check(flow, 30)
    assert steps.advance(flow).kind == "senden"                       # still working with the old state
    with pytest.raises(steps.NotReady, match="frisch von GitHub"):
        steps.sent(flow, steps.ISSUES + "7")
    assert flow.ctx.state.gate("D") == "offen"
    std.fresh = True
    steps.sent(flow, steps.ISSUES + "7")
    assert flow.ctx.state.gate("D") == "freigegeben"


def test_sent_needs_a_real_issue_link(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    for bad in ("", "https://example.org/1", steps.ISSUES + "new", "gesendet"):
        with pytest.raises(ValueError):
            steps.sent(flow, bad)


def test_no_catalog_and_no_github_stops_at_step_one(root):
    std = Standard(root)
    std.fresh = False
    (root / "generated" / "catalog.json").unlink()
    stop = steps.advance(kit.make_flow(root, refresh_standard=std))
    assert stop.kind == "fehler" and "GitHub" in stop.text

def test_after_a_failed_check_the_app_waits_before_it_tries_again(root):
    std = Standard(root)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)                                        # the first check succeeds
    std.fresh = False
    age_check(flow, 2)
    steps.advance(flow)
    steps.advance(flow)
    assert std.calls == 2                                      # one failed attempt, then not again within ten minutes
    assert any("GitHub ist nicht erreichbar" in e["text"] for e in flow.ctx.state.data["log"])
    st = flow.ctx.state.data["standard"]
    st["tried_at"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(timespec="seconds")
    steps.advance(flow)
    assert std.calls == 3

def test_sending_names_the_real_reason_when_it_is_not_the_connection(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="senden")
    age_check(flow, 30)
    reason = "Der neue Stand von bam-masterdata lässt sich nicht auswerten. Die App arbeitet mit dem bisherigen Katalog weiter."
    flow.refresh_standard = lambda: standard.Update(fresh=False, ref="main", sha=std.sha, kind="build", reason=reason)
    with pytest.raises(steps.NotReady, match="lässt sich nicht auswerten"):
        steps.sent(flow, steps.ISSUES + "7")

def test_a_second_expired_session_for_the_same_action_stops_asking(root, openbis, monkeypatch):
    from bam_app import openbis as ob

    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")

    def expired(*args, **kw):
        raise ob.SessionExpired("Die Anmeldung an openBIS ist abgelaufen. Bitte melden Sie sich erneut an.")

    monkeypatch.setattr(ob, "run", expired)
    first = steps._openbis(flow, "trockenlauf")
    assert first.kind == "openbis" and flow.session is None      # sign in again
    flow.session = kit.session(root, openbis)
    second = steps._openbis(flow, "trockenlauf")
    assert second.kind == "fehler" and "erneutem Anmelden" in second.text
```

- [ ] **Step 2: Test laufen lassen**

Run: `python -m pytest app/tests/test_steps_cases.py -q`
Expected: `18 passed`. Scheitert ein Test, den Fehler in `app/bam_app/steps.py` beheben und nicht den Test anpassen. Eine Stelle verdient dabei einen zweiten Blick: `test_missing_type_on_the_instance_waits_for_the_admin` (setzt voraus, dass `FakeOpenBIS.types` den Typ unter genau diesem Code führt).

- [ ] **Step 3: Commit**

```bash
git add app/tests/test_steps_cases.py app/bam_app/steps.py
git commit -m "app tests: change requests, stale approvals, precedents, rights, fresh standard"
```

---

### Nacharbeit zu Task 4 bis 6 (nach der Qualitätsprüfung)

Der Code der Tasks 4 bis 6 lief unverändert, die Qualitätsprüfung hat aber mit dem Test-Baukasten zwei kritische und
mehrere wichtige Fehler im Ablauf nachgestellt. `steps.py` wurde überarbeitet (Commit `ff5a517`).
**Maßgeblich ist die Datei im Repository, nicht mehr der Codeblock von Task 5.**

| Befund | Jetzt |
|---|---|
| Die Bestätigung vor dem Anlegen blieb gesetzt, wenn der Durchlauf danach vorher anhielt; ein späteres Anlegen lief dann ohne Rückfrage | `advance()` verbraucht die Bestätigung an seinem Anfang: Sie gilt nur für den unmittelbar folgenden Durchlauf |
| Prüfpunkt E ließ sich freigeben, bevor der zugehörige Trockenlauf gezeigt war | Jeder Trockenlauf verwirft eine frühere Freigabe von E |
| `decide` war nicht an das gebunden, was gezeigt wurde (D ohne Link, B vor der Überarbeitung, Doppelklick nach Änderungswunsch) | Jede Prüfseite hält den Stand ihrer Dateien fest (`state.data["shown"]`); `decide` nimmt eine Antwort nur dafür an. D geht nur über `sent()` |
| Eine Lücke, die die Person auf der Instanz behebt, wurde nie wieder geprüft | Scheitert die Freigabe von E an Lücken, wiederholt der nächste Durchlauf den Trockenlauf |
| Senden ohne Prüfung des Standards, wenn der Ablauf ohne `refresh_standard` lief | Die 24-Stunden-Regel gilt immer |
| `choose_precedent` nahm jedes Projekt | Nur Projekte, die `profiles.precedents` anbietet |
| Kaputte Dateien ließen `advance()` abstürzen, ohne zu speichern | `advance()` wirft nicht; ein Halt „fehler“ nennt die Datei (`steps.Unreadable`); gespeichert wird immer |
| Ein Merker sagte „fertig“, obwohl die Datei fehlte | Fehlt die Datei, wird das Ergebnis neu erzeugt |

Die Nachprüfung hat die überarbeitete Schrittfolge freigegeben und weitere Punkte nachgestellt, die `932600d`
schließt. Das gilt auch für `app/tests/kit.py` (maßgeblich ist die Datei im Repository):

- Die Bestätigung vor dem Anlegen ist ein Kennzeichen des Plans: Der Halt „openbis“ mit `confirm` trägt `data["plan"]`,
  und der Aufrufer antwortet mit `flow.confirm_apply = stop.data["plan"]`. `True` genügt nicht mehr.
- Die Zahl in der Rückfrage steht nach dem Trockenlauf im Status (`build.dryrun_count`), nicht mehr im Bericht.
- Ein Halt „freigabe“ trägt `data["shown"]`; `decide(f, gate, text, shown=…)` nimmt die Antwort nur für diese Anzeige an
  (ein altes Browserfenster kann keine neuere Seite freigeben).
- Scheitert ein Schreibvorgang mitten in der Folgeschritt-Regel, wird sie beim nächsten Durchlauf ganz wiederholt.
- Was gezeigt wurde, gilt nur für diesen Projektordner (eine Kopie des Ordners erbt es nicht).

Für den Test-Baukasten: Ein Ablauf ohne `refresh_standard` gilt in `kit.make_flow` als frisch geprüft. Die Tests der
Regeln stehen in `app/tests/test_steps_guards.py`.

Für Baustufe 2 (Oberfläche): `answer_round`, `choose_precedent`, `decide` und `sent` schreiben Dateien und den Status
außerhalb von `advance()`. Der Status wird einmal in `open_flow` geladen. Ein Server braucht deshalb eine Sperre je
Ablauf (oder einen Arbeiter, über den alle Aufrufe laufen) und lädt den Status bei jeder Anfrage neu.

---

### Task 7: Terminal-Bedienung `cli.py` und `__main__.py`

**Files:**
- Create: `app/bam_app/cli.py`, `app/bam_app/__main__.py`
- Test: `app/tests/test_cli.py`

- [ ] **Step 1: Test schreiben**

```python
import kit
import yaml

from bam_app import cli, steps
from bam_app.__main__ import main


def scripted(answers):
    """ask() that answers by what the question contains; fails on an unexpected question."""
    asked = []

    def ask(prompt):
        asked.append(prompt)
        for key, answer in answers:
            if key in prompt:
                return answer
        raise AssertionError(f"unexpected question: {prompt}")

    return ask, asked


def test_terminal_loop_runs_the_whole_workflow(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root)
    ask, asked = scripted([("Link des Issues", steps.ISSUES + "42"), ("(ja/nein)", "ja"), ("", "Antwort")])

    def approve(prompt):
        """Approvals name the checkpoint, e.g. „A freigegeben“: take the letter from the prompt."""
        return f"{prompt.split('„')[1][0]} freigegeben" if "freigegeben“ oder" in prompt else ask(prompt)

    said = []
    code = cli.loop(flow, ask=approve, say=said.append, login=lambda instance: kit.session(root, openbis))
    assert code == 0 and flow.ctx.state.gate("E") == "freigegeben"
    assert "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples
    assert any("Prüfseite:" in line for line in said) and any("(ja/nein)" in q for q in asked)


def test_declined_confirmation_creates_nothing(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")
    assert steps.decide(flow, "E", "E freigegeben") is None
    code = cli.loop(flow, ask=lambda prompt: "nein", say=lambda line: None, login=None)
    assert code == 1 and "/TEST_SPACE/AG_NANO/AG-01" not in openbis.samples


def test_new_command_creates_a_project(root, capsys):
    code = main(["--workspace", str(root), "new", "korrosion", "--title", "Korrosionsversuche", "--title-en", "Corrosion tests",
                 "--division", "FB 0.0", "--instance", "https://playground.datastore.bam.de", "--space", "anna",
                 "--project", "korrosion", "--inventory", "/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN"])
    cfg = yaml.safe_load((root / "projects" / "korrosion" / "project.yaml").read_text(encoding="utf-8"))
    assert code == 0 and cfg["space"] == "ANNA" and "korrosion" in capsys.readouterr().out


def test_run_without_a_provider_explains_what_is_missing(root, capsys):
    assert main(["--workspace", str(root), "run", "synthese"]) == 2
    assert "--replay" in capsys.readouterr().out

def test_size_command_moves_the_class_and_records_the_deviation(root, capsys):
    from bam_app.state import State

    pdir = root / "projects" / "synthese"
    s = State.load(pdir) or State.new(pdir)
    s.data["size"] = {"class": "klein", "measured": "klein", "set_by": "app"}
    s.save()
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "viele Varianten"]) == 0
    s = State.load(pdir)
    assert s.data["size"]["class"] == "mittel" and s.data["size"]["set_by"] == "person"
    assert s.data["deviations"][-1]["chosen"] == "mittel" and s.data["deviations"][-1]["reason"] == "viele Varianten"
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "noch mehr"]) == 2
    assert State.load(pdir).data["size"]["class"] == "mittel" and "eine Klasse" in capsys.readouterr().out


def test_a_workspace_gets_an_ignore_file_once(tmp_path):
    from bam_app.__main__ import ensure_ignore

    ensure_ignore(tmp_path)
    assert ".work/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    (tmp_path / ".gitignore").write_text("eigene Regeln\n", encoding="utf-8")
    ensure_ignore(tmp_path)
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == "eigene Regeln\n"

def test_a_project_that_does_not_exist_is_named_not_a_traceback(root, capsys):
    assert main(["--workspace", str(root), "run", "gibt_es_nicht", "--offline"]) == 2
    assert main(["--workspace", str(root), "size", "gibt_es_nicht", "größer", "--reason", "x"]) == 2
    out = capsys.readouterr().out
    assert out.count("gibt_es_nicht") == 2 and "synthese" in out

def test_a_failed_sign_in_is_a_message_not_a_traceback(root):
    from bam_app import openbis

    flow = kit.make_flow(root)
    ask, _ = scripted([("", "Antwort")])

    def answer(prompt):
        return f"{prompt.split('„')[1][0]} freigegeben" if "freigegeben“ oder" in prompt else ask(prompt)

    def login(instance):
        raise openbis.LoginError("Anmeldung ging nicht (ConnectionError). VPN an?")

    said = []
    assert cli.loop(flow, ask=answer, say=said.append, login=login) == 1
    assert any("Anmeldung ging nicht" in line for line in said) and flow.session is None
```

- [ ] **Step 2: Test laufen lassen, er muss scheitern**

Run: `python -m pytest app/tests/test_cli.py -q`
Expected: FAIL mit `ImportError: cannot import name 'cli'`

- [ ] **Step 3: Implementieren**

`app/bam_app/cli.py`:

```python
"""The workflow in a terminal. The same stops and answers the browser interface will use."""

from __future__ import annotations

from typing import Callable

from . import openbis, steps


def loop(f: steps.Flow, ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
         login: Callable[[str], object] | None = None) -> int:
    """Run until done (0), an error or a refused answer (1), or waiting for the Data Store team (2)."""
    while True:
        stop = steps.advance(f)
        for note in f.notes:
            say(f"\n[hinweis] {note}")
        f.notes.clear()
        say(f"\n[{stop.kind}] {stop.text}".rstrip())
        if stop.kind == "fertig":
            return 0
        if stop.kind == "fehler":
            return 1
        if stop.kind == "admin":
            say(f"Nachfrage zum Kopieren ins Issue: {stop.data['followup']}")
            return 2
        if stop.kind == "fragen":
            answers = {}
            for q in stop.data["fragen"]:
                hint = f" (Vorschlag: {q['vorschlag']})" if q.get("vorschlag") else ""
                answers[q["id"]] = ask(f"{q['frage']}{hint}\n> ")
            try:
                steps.answer_round(f, answers)
            except steps.NotReady as e:      # the round's file cannot be read
                say(str(e))
                return 1
        elif stop.kind == "freigabe":
            say(f"Prüfseite: {stop.page}")
            text = ask(f"„{stop.gate} freigegeben“ oder Ihre Änderungen:\n> ")
            try:
                failed = steps.decide(f, stop.gate, text, shown=stop.data.get("shown"))
            except steps.NotReady as e:
                say(str(e))
                return 1
            if failed is not None:
                say(failed.text)
                return 1
        elif stop.kind == "vorprojekt":
            found = stop.data["precedents"]
            for i, p in enumerate(found, 1):
                say(f"  {i}. {p['title']}: {p['name_de']}")
            pick = ask("Nummer zum Übernehmen oder „n“ für neu entwerfen:\n> ").strip().lower()
            if pick.isdigit() and 1 <= int(pick) <= len(found):
                note = ask("Was soll anders sein? (leer = unverändert übernehmen)\n> ").strip()
                choice = (found[int(pick) - 1]["project"], "adapt" if note else "adopt", note)
            else:
                choice = (None, "new", ask("Kurze Begründung:\n> ").strip())
            try:
                steps.choose_precedent(f, *choice)
            except ValueError as e:          # the project is no longer on offer
                say(str(e))
                return 1
        elif stop.kind == "senden":
            say(f"Issue-Text: {stop.data['issue']}\nMail: {stop.data['mail']}\nNeues Issue: {stop.data['url']}")
            try:
                steps.sent(f, ask("Link des Issues:\n> "))
            except (ValueError, steps.NotReady) as e:
                say(str(e))
                return 1
        elif stop.kind == "openbis":
            if f.session is None:
                try:
                    f.session = login(stop.data["instance"])
                except openbis.LoginError as e:
                    say(str(e))
                    return 1
            elif stop.data.get("confirm"):
                if ask(f"{stop.text} (ja/nein)\n> ").strip().lower() != "ja":
                    say("Abgebrochen, nichts angelegt.")
                    return 1
                f.confirm_apply = stop.data["plan"]      # the confirmation is for exactly this plan
```

`app/bam_app/__main__.py`:

```python
"""python -m bam_app --workspace <Ordner> new <name> ... | run <name>"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from . import cli, openbis, sizing, standard, steps
from . import profile as profiles
from .providers.fake import FakeProvider, replay
from .state import State
from .workspace import Locked, Workspace


def _login(instance: str) -> openbis.Session:
    if os.environ.get("OPENBIS_TOKEN", "").strip():
        return openbis.login(instance)
    token = getpass.getpass(f"openBIS-Token für {instance} (leer = Benutzername und Passwort): ").strip()
    if token:
        return openbis.login(instance, token=token)
    return openbis.login(instance, user=input("Benutzername: "), password=getpass.getpass("Passwort: "))


WORKSPACE_IGNORE = ".work/\n.lock\nstatus.json.bak\nstatus.json.tmp\n*.restore\n*.alt\n*.neu\nprojects/.neu-*\n"


def ensure_ignore(root: Path) -> None:
    """A workspace that is a git clone must not commit work folders, locks and leftovers. An existing file is kept."""
    path = Path(root) / ".gitignore"
    if not path.exists():
        path.write_text(WORKSPACE_IGNORE, encoding="utf-8")


def _busy(e: Locked) -> int:
    who = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
    print(f"Das Projekt wird gerade bearbeitet (von {who.get('user', 'unbekannt')} seit {who.get('since', 'unbekannt')}). "
          "Bitte später erneut versuchen.")
    return 3


def _size(ws: Workspace, name: str, direction: str, reason: str) -> int:
    """The person moves the measured size class by one (spec 5.1). Recorded as a deviation."""
    with ws.lock(name, getpass.getuser()):
        s = State.load(ws.project_dir(name))
        if s is None or not s.data.get("size"):
            print("Die Projektgröße wird erst in Schritt 4 gezählt. Vorher lässt sie sich nicht verschieben.")
            return 2
        old = s.data["size"]
        try:
            new = sizing.adjust(old, -1 if direction == "kleiner" else 1)
        except ValueError as e:
            print(str(e))
            return 2
        s.data["size"] = new
        s.deviate("Projektgröße", old["measured"], new["class"], reason)
        s.log(f"Projektgröße von {old['class']} auf {new['class']} gesetzt: {reason}")
        s.save()
    print(f"Projektgröße: {new['class']} (gezählt: {new['measured']})")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows consoles: never crash on a character they cannot show
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="bam_app", description="Vom Laborablauf zur openBIS-Struktur")
    ap.add_argument("--workspace", type=Path, default=Path.cwd(), help="Arbeitsordner mit projects/ und profiles/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="neues Projekt anlegen")
    n.add_argument("name")
    for flag in ("--title", "--title-en", "--division", "--instance", "--space", "--project"):
        n.add_argument(flag, required=True)
    n.add_argument("--inventory", action="append", default=[], help="Inventar-Projekt, mehrfach möglich")
    r = sub.add_parser("run", help="ein Projekt Schritt für Schritt durchführen")
    r.add_argument("name")
    r.add_argument("--replay", type=Path, help="fertige Ergebnisse aus diesem Ordner abspielen statt einer KI (Vorführung)")
    r.add_argument("--offline", action="store_true", help="den Standard nicht von GitHub holen")
    z = sub.add_parser("size", help="die gezählte Projektgröße um eine Klasse verschieben")
    z.add_argument("name")
    z.add_argument("direction", choices=["kleiner", "größer"])
    z.add_argument("--reason", required=True, help="warum (wird als Abweichung festgehalten)")
    a = ap.parse_args(argv)
    ws = Workspace(a.workspace)

    if a.cmd == "new":
        pdir = ws.create_project(a.name, title=a.title, title_en=a.title_en, division=a.division, instance=a.instance,
                                 space=a.space, project=a.project, inventory_projects=a.inventory)
        ensure_ignore(ws.root)
        print(f"Projekt angelegt: {pdir}\nWeiter mit: python -m bam_app --workspace {a.workspace} run {a.name}")
        return 0

    if a.name not in ws.project_names():
        print(f"Das Projekt „{a.name}“ gibt es in diesem Arbeitsordner nicht. Vorhanden: {', '.join(ws.project_names()) or 'keines'}.")
        return 2

    if a.cmd == "size":
        try:
            return _size(ws, a.name, a.direction, a.reason)
        except Locked as e:
            return _busy(e)

    if a.replay is None:
        print("Echte KI-Anbieter kommen mit Plan 1c. Bis dahin: --replay <Ordner mit fertigen Ergebnissen>.")
        return 2
    refresh = None
    if not a.offline:
        division = ws.load(a.name)["cfg"].get("division", "")
        prof = profiles.for_division(ws, division)
        ref = ((prof.data.get("standard") or {}).get("ref") if prof else None) or "main"
        refresh = lambda: standard.update(ws.root, ref=ref)  # noqa: E731
    ensure_ignore(ws.root)
    user, flow = getpass.getuser(), None
    try:
        with ws.lock(a.name, user):       # the state is read inside the lock: nobody else can save in between
            flow = steps.open_flow(ws, a.name, FakeProvider(replay(a.replay)), user=user, refresh_standard=refresh)
            return cli.loop(flow, login=_login)
    except Locked as e:
        return _busy(e)
    finally:
        if flow is not None and flow.session is not None:
            flow.session.close()
```

- [ ] **Step 4: Test laufen lassen**

Run: `python -m pytest app/tests/test_cli.py -q`
Expected: `8 passed`

- [ ] **Step 5: Commit**

```bash
git add app/bam_app/cli.py app/bam_app/__main__.py app/tests/test_cli.py
git commit -m "app: terminal loop and commands new / run"
```

---

### Nacharbeit nach der Gesamtprüfung von Plan 1b

Die Gesamtprüfung fand einen Blocker und mehrere Punkte dazu, wie die Person aus einem hängenden oder abgebrochenen Lauf
herauskommt. Behoben in `c2e41fb` und `f236acf`; maßgeblich ist das Repository.

| Befund | Jetzt |
|---|---|
| `python -m bam_app` tat nichts: der Startaufruf am Ende von `__main__.py` fehlte (die Tests rufen `main()` direkt) | Startaufruf ergänzt; ein Test startet das Programm als eigenen Prozess |
| Ein beendeter Lauf ließ die Projektsperre liegen, jeder weitere Start meldete „wird gerade bearbeitet“ | `Workspace.lock_is_stale`; das Terminal fragt, ob die Sperre aufgehoben werden soll, und nennt sonst die Datei |
| Strg+C oder geschlossene Eingabe endeten in einer englischen Fehlerausgabe | Ein Satz, wie es weitergeht, und Rückgabewert 130; vor der Prüfung des Standards erscheint eine Zeile |
| Ein Klon, den git öffnen, aber nicht aktualisieren kann, blieb für immer kaputt | Er wird beiseitegelegt und neu geholt |
| Katalog und geladener Code von bam-masterdata konnten von verschiedenen Ständen stammen | Weicht der Stand des Klons vom Katalog ab, wird der Standard sofort geprüft |
| Export einer anderen Instanz zählte für Schritt 3; Freigabe von E war nur im Ablauf an den Trockenlauf gebunden | `openbis.same_instance`; die Freigabe von E trägt den Plan, `openbis.run` vergleicht ihn |
| Tippfehler beim Issue-Link oder bei der Wahl des Vorprojekts beendeten oder veränderten den Lauf | Das Terminal fragt erneut |

Die Nachprüfung hat das Programm als eigenen Prozess gestartet (Hilfe, unbekannter Befehl, geschlossene Eingabe, hart beendeter Lauf) und alles bestätigt. Ein Nebeneffekt zweier Korrekturen ist mit `7f5f5e0` behoben: Ein Klon, der dauerhaft scheitert, wurde bei jedem Schritt neu geholt; die Wartezeit nach einem Fehlschlag gilt jetzt auch dann, wenn Klon und Katalog voneinander abweichen.

Bewusst offen: Beim Anlegen plant die Brücke gegen den aktuellen Stand der Instanz neu; wurde seit dem Trockenlauf dort
etwas gelöscht, kann mehr angelegt werden, als die Rückfrage nannte (immer innerhalb der freigegebenen Objektliste).
Aufrufe an openBIS haben kein eigenes Zeitlimit.

---

### Task 8: Gesamtlauf und der Standard gegen das echte GitHub

- [ ] **Step 1: Alle Tests**

Run: `python -m pytest app/tests tools/tests -q`
Expected: alle grün.

- [ ] **Step 2: Nur `backend.py` importiert die Werkzeuge**

Run: `grep -rnE "^(import|from) (bruecke|build_request|build_catalog|check_files|openbis_bridge|render_review|export_spec)" app/bam_app`
Expected: Treffer ausschließlich in `app/bam_app/backend.py`.

- [ ] **Step 3: Einmal gegen das echte bam-masterdata (von Hand, braucht Netz)**

```bash
python -c "import sys, tempfile, pathlib; sys.path.insert(0,'app'); from bam_app import standard; ws = pathlib.Path(tempfile.mkdtemp()); up = standard.update(ws); print(up); print(len(standard.index(__import__('json').loads((ws/'generated'/'catalog.json').read_text(encoding='utf-8')))), 'Elemente')"
```

Erwartet: `Update(fresh=True, ref='main', sha='…', …, rebuilt=True, …)` und mehrere hundert Elemente. Der Klon liegt danach unter `~/.bam_app/bam-masterdata`. Ein zweiter Aufruf mit demselben Arbeitsordner meldet `rebuilt=False`.

- [ ] **Step 4: Vorführung im Terminal (von Hand)**

```bash
python -m pip install -e "app[standard]"
python -m bam_app --workspace <leerer Ordner> new demo --title "Demo" --title-en "Demo" --division "FB 0.0" --instance https://playground.datastore.bam.de --space <eigener Home Space> --project DEMO
python -m bam_app --workspace <derselbe Ordner> run demo --replay tools/tests/fixtures/synthese
```

Erwartet: Der Standard wird geholt, die erste Interview-Frage erscheint. Nach den Antworten hält der Lauf bei Prüfpunkt A mit dem Pfad der Prüfseite. Weiter als bis zur Anmeldung an openBIS muss die Vorführung nicht gehen.

- [ ] **Step 4b: Was sich nur im BAM-Netz und an einer echten Instanz klären lässt (von Hand)**

Diese Punkte konnte kein Test und keine Prüfung auf dem Entwicklungsrechner beantworten. Vor der ersten echten Nutzung
einmal durchgehen und das Ergebnis hier eintragen:

1. `python -m bam_app --help` zeigt die Befehle (frische Installation).
2. Git kommt mit der eingeschränkten Umgebung durch den Proxy zu GitHub (Step 3). Braucht der Proxy Zugangsdaten aus dem
   Git Credential Manager, scheitert der Abruf; dann muss `http.proxy` in der Git-Konfiguration der Person stehen. Wie
   lange dauert der erste Klon (Grenze: 600 Sekunden)?
3. Anmeldung an der Instanz: Vertraut pybis dem Zertifikat der Instanz (pybis nutzt nicht den Zertifikatsspeicher von
   Windows)? Beendet das Abmelden am Ende eines Laufs ein persönliches Zugriffstoken? Dann darf die App bei
   Token-Anmeldung nicht abmelden.
4. Rollenabfrage (Task 3 Step 5): Dürfen Nicht-Admins `searchRoleAssignments` aufrufen, wie sieht die Antwort aus, und
   welche Rolle braucht das Anlegen eines Projekts im eigenen Space?
5. Wortlaut des Fehlers bei abgelaufener Sitzung, und was passiert, wenn das VPN mitten in einem Aufruf abbricht (hängt
   die App, während das Projekt gesperrt ist?).
6. Die Adressen von Test- und Haupt-Instanz: Unterscheidet sich der erste Namensteil? Danach heißt die Exportdatei.
7. Lädt der aktuelle Stand von bam-masterdata (`main`) mit den Paketen, die die veröffentlichte Fassung mitbringt, und
   liegt das Programm `bam_masterdata` neben dem benutzten Python (der checker braucht es)? Ein Python mit
   `._pth`-Datei beachtet `PYTHONPATH` nicht und lädt die installierte Fassung statt des Klons.
8. Konsole: Fenster schließen während eines Laufs (bleibt die Sperre liegen, fragt der nächste Start danach?),
   Passwort-Eingabe und Umlaute in der bei der BAM üblichen Konsole.
9. Arbeitsordner in OneDrive oder auf einem Netzlaufwerk: Sperren, Synchronisationskonflikte bei `status.json`.

- [ ] **Step 5: Commit**

```bash
git commit --allow-empty -m "app: plan 1b complete (workflow runs end to end without network)"
```

---

## Abgleich mit der Spezifikation

| Abschnitt der Spezifikation | Wo in diesem Plan |
|---|---|
| 3.2 eigener Arbeitsordner mit `generated/` | Task 1, 7 (`--workspace`) |
| 4 Schrittfolge: was App, KI und Person je Schritt tun; Schritte 6 und 7 entfallen ohne Antrag | Task 5, 6 |
| 4.1 Freigabe veraltet sperrt, Änderungswunsch ist keine Freigabe | Task 5 (`_reopen_stale`, `decide`), Task 6 |
| 4.2 Interview als geführte Runden, Protokoll führt die App | Task 5 (`_s2`, `answer_round`) |
| 4.3 Standard immer frisch: holen, vergleichen, Folgen, ohne Verbindung, Sperre vor D | Task 2, 5 (`_standard`, `sent`), Task 6, 8 |
| 5.1 Größe des Projekts wird nach den Anforderungen gemessen | Task 5 (`_s4`) |
| 7 Vorprojekt übernehmen, anpassen, neu; Bausteine im Abgleich; Abweichung festhalten | Task 5 (`_s4`, `_s5`, `choose_precedent`), Task 6 |
| 8 Anmeldung, Token nur im Speicher, Rollen, wer welche Lücke schließt, Anlegen nur nach E und Bestätigung | Task 3, 5 (`_s7`, `_rights`, `_s8`), Task 6 |
| 10 Fehler: Anbieter, Prüfer, openBIS, Schreibrecht, GitHub | Task 5 (`Stop("fehler")`), Task 6 |
| 11 Durchlauf ohne KI und ohne openBIS | Task 5 (`test_whole_workflow_without_network`), Task 7 |
| 12.5 Rollenabfrage an echter Instanz | Task 3, Step 5 |
| 8 Testinstanz mit Admin-Rechten | Baustufe 4 |
| 6.2 echte Anbieter, 6.3 Verbinden | Plan 1c |
