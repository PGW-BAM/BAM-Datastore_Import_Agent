"""Checks for the result of an AI task. Each returns a list of problems in plain German (empty = fine)."""

from __future__ import annotations

import json
import re
import shutil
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
