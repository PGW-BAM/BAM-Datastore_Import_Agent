"""Four file tools for API providers. Every path is confined to the work folder of the task.

CLI providers bring their own file tools; an API model gets these. The model can read in/ and AUFGABE.md,
search them, and write the files the task names under out/. Nothing else, no shell, no network.

What a model asks for is untrusted input, and the tools run while the task runs, before the engine cleans the folder.
So they hold the boundary themselves:
- a path is judged by its parts first (no "..", no drive, no device name, no name Windows would silently rename),
- no part of a path may be a link (symbolic link, junction), and a file with a second name elsewhere (hard link) is
  neither listed nor read,
- writing replaces the entry in the folder and never writes through whatever was there before.
"""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path

import jsonschema

from .base import Task

READ_LINES = 400       # default and maximum per call
LINE_CHARS = 2000
MAX_HITS = 100
MAX_FILE_BYTES = 5 * 1024 * 1024     # a larger file is not read into memory
MAX_WRITE_CHARS = 2_000_000
MAX_PATTERN = 500
DEVICE = re.compile(r"(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?", re.I)   # Windows device names, with any extension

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


def _is_link(path) -> bool:
    """A symbolic link, a Windows junction or any other reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


def _plain(path) -> bool:
    """A regular file that is no link and has no second name elsewhere (hard link)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not _is_link(path) and st.st_nlink == 1


def _parts(rel) -> list[str]:
    """The parts of a path a model named, or ToolError. Judged as text, before the file system is asked."""
    bad = ToolError(f"Pfad „{rel}“: nur Pfade im Arbeitsordner, z. B. in/prd.md")
    if not isinstance(rel, str) or not rel or ":" in rel or rel.startswith(("/", "\\")) or any(ord(c) < 32 for c in rel):
        raise bad
    parts = [p for p in rel.replace("\\", "/").split("/") if p not in ("", ".")]
    for p in parts:
        # "..": out of the folder. A device name opens a device. A trailing dot or space is dropped by Windows,
        # so the name would mean another file than the one that was checked.
        if p == ".." or DEVICE.fullmatch(p) or p != p.rstrip(". "):
            raise bad
    return parts


def _inside(task: Task, rel: str) -> Path:
    """The place in the work folder that a model named. No part of the way there may be a link."""
    root = task.workdir.resolve()
    path = root
    for p in _parts(rel):
        path = path / p
        if _is_link(path):
            raise ToolError(f"Pfad „{rel}“ führt über eine Verknüpfung. Das ist im Arbeitsordner nicht erlaubt.")
    resolved = path.resolve()          # and once more with the eyes of the file system
    if resolved != root and root not in resolved.parents:
        raise ToolError(f"Pfad „{rel}“ liegt außerhalb des Arbeitsordners.")
    return path


def _files(folder: Path) -> list[Path]:
    """The plain files below a folder, sorted. Links are neither listed nor followed."""
    found: list[Path] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return found
    for entry in entries:
        if _is_link(entry.path):
            continue
        if entry.is_dir(follow_symlinks=False):
            found += _files(Path(entry.path))
        elif _plain(entry.path):
            found.append(Path(entry.path))
    return found


def _lines(path: Path) -> list[str] | None:
    """The lines of a file; None when it is too large to read."""
    if os.lstat(path).st_size > MAX_FILE_BYTES:
        return None
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _liste(task: Task) -> str:
    root = task.workdir.resolve()
    rows = []
    for p in _files(root):
        lines = _lines(p)
        rows.append(f"{p.relative_to(root).as_posix()} ({'zu groß zum Lesen' if lines is None else f'{len(lines)} Zeilen'})")
    return "\n".join(rows) or "Der Ordner ist leer."


def _lies(task: Task, pfad: str, ab: int = 1, zeilen: int = READ_LINES) -> str:
    path = _inside(task, pfad)
    if not _plain(path):
        raise ToolError(f"Datei „{pfad}“ gibt es nicht. Vorhandene Dateien zeigt das Werkzeug liste.")
    lines = _lines(path)
    if lines is None:
        raise ToolError(f"Datei „{pfad}“ ist zu groß zum Lesen (mehr als {MAX_FILE_BYTES // (1024 * 1024)} MB).")
    if ab > max(len(lines), 1):
        raise ToolError(f"Datei „{pfad}“ hat nur {len(lines)} Zeilen.")
    end = min(ab - 1 + min(zeilen, READ_LINES), len(lines))
    body = [f"{i}: {lines[i - 1][:LINE_CHARS]}" for i in range(ab, end + 1)]
    return "\n".join(body + [f"(Zeilen {ab} bis {end} von {len(lines)})"])


def _suche(task: Task, muster: str, pfad: str = "in") -> str:
    if len(muster) > MAX_PATTERN:
        raise ToolError(f"Das Muster ist zu lang (höchstens {MAX_PATTERN} Zeichen).")
    try:
        rx = re.compile(muster)
    except re.error as e:
        raise ToolError(f"„{muster}“ ist kein gültiger regulärer Ausdruck: {e}") from None
    start, root = _inside(task, pfad), task.workdir.resolve()
    if _plain(start):
        paths = [start]
    elif start.is_dir():
        paths = _files(start)
    else:
        raise ToolError(f"„{pfad}“ gibt es nicht.")
    hits = []
    for path in paths:
        for n, line in enumerate(_lines(path) or [], 1):
            if rx.search(line):
                hits.append(f"{path.relative_to(root).as_posix()}:{n}: {line[:LINE_CHARS]}")
                if len(hits) == MAX_HITS:
                    return "\n".join(hits + [f"(nur die ersten {MAX_HITS} Treffer; Muster enger fassen)"])
    return "\n".join(hits) or "Keine Treffer."


def _schreibe(task: Task, pfad: str, inhalt: str) -> str:
    allowed = [f"out/{w}" for w in task.writable]
    if not isinstance(pfad, str) or pfad.replace("\\", "/") not in allowed:
        raise ToolError(f"„{pfad}“ darf nicht geschrieben werden. Erlaubt sind nur: {', '.join(allowed)}")
    if len(inhalt) > MAX_WRITE_CHARS:
        raise ToolError(f"Der Inhalt ist zu groß (höchstens {MAX_WRITE_CHARS} Zeichen je Datei).")
    path = _inside(task, pfad)
    if path.is_dir():
        raise ToolError(f"„{pfad}“ ist ein Ordner.")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Written next to the target and then put in its place: that replaces the entry in the folder. Writing into
    # the file that is there would write through a hard link to wherever its other name lies.
    tmp = path.with_name(path.name + ".schreibt")
    if os.path.lexists(tmp):
        os.unlink(tmp)
    with open(tmp, "x", encoding="utf-8", newline="") as fh:
        fh.write(inhalt)
    try:
        os.replace(tmp, path)
    except PermissionError:            # Windows does not replace a read-only file
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        os.replace(tmp, path)
    return f"{pfad} geschrieben ({len(inhalt.splitlines())} Zeilen)."


_RUN = {"liste": _liste, "lies": _lies, "suche": _suche, "schreibe": _schreibe}


def execute(task: Task, name: str, args: dict) -> tuple[str, bool]:
    """Run one tool call. Returns (text for the model, is_error). Never raises: the model gets the reason."""
    if name not in _RUN:
        return f"Das Werkzeug „{name}“ gibt es nicht. Vorhanden: {', '.join(_RUN)}", True
    try:
        problems = sorted(e.message for e in jsonschema.Draft202012Validator(_BY_NAME[name]["parameters"]).iter_errors(args))
        if problems:      # also catches an input that was cut off while streaming
            return "Der Aufruf passt nicht zum Werkzeug: " + "; ".join(problems), True
        return _RUN[name](task, **args), False
    except ToolError as e:
        return str(e), True
    except OSError as e:
        return f"Dateifehler: {e.strerror or type(e).__name__}", True
    except Exception as e:  # noqa: BLE001 - whatever a model sends, the run goes on with an answer
        return f"Das Werkzeug konnte den Aufruf nicht ausführen ({type(e).__name__}).", True
