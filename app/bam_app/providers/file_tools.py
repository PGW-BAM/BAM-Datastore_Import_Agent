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
