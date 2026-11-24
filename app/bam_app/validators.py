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
