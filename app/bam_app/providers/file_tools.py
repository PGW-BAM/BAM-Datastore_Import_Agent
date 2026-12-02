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

import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path


from .base import Task, close_job, is_link, kill_with_me

READ_LINES = 400       # default and maximum per call
LINE_CHARS = 2000
MAX_HITS = 100
SEARCH_SECONDS = 10                  # a search that takes longer is stopped
START_SECONDS = 30                   # on top, for starting the child: a virus scanner can hold a new python.exe for seconds
MAX_RESULT_CHARS = 100_000           # what one call returns at most
MAX_LISTED = 500
CAP_NOTE = "(Ausgabe gekürzt; bitte gezielter lesen oder suchen)"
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
                            "zeilen": {"type": "integer", "minimum": 1, "maximum": READ_LINES},
                            "spalte": {"type": "integer", "minimum": 1,
                                       "description": f"erstes Zeichen jeder Zeile, Standard 1; Zeilen werden nach {LINE_CHARS} Zeichen gekürzt"}},
                           ["pfad"])},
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


_is_link = is_link      # one definition, in base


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
    if not all(_name_ok(p) for p in parts):
        raise bad
    return parts


def _name_ok(part: str) -> bool:
    """One part of a path. ".." leads out of the folder. A device name opens a device. A trailing dot or space is
    dropped by Windows, so the name would mean another file than the one that was checked. ":" opens a data stream.
    _parts and _files both use this, so that liste, suche and lies agree on what a file is."""
    return not (part == ".." or DEVICE.fullmatch(part) or part != part.rstrip(". ") or ":" in part
                or any(ord(c) < 32 for c in part))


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
    """The plain files below a folder, sorted. Links are neither listed nor followed, and neither is a name that
    the path check would refuse (so that liste and suche do not show what lies refuses)."""
    found: list[Path] = []
    try:
        entries = sorted(os.scandir(folder), key=lambda e: e.name)
    except OSError:
        return found
    for entry in entries:
        if not _name_ok(entry.name) or _is_link(entry.path):
            continue
        if entry.is_dir(follow_symlinks=False):
            found += _files(Path(entry.path))
        elif _plain(entry.path):
            found.append(Path(entry.path))
    return found


def _text_lines(data: bytes) -> list[str]:
    """Lines as the validators count them: split at \\n only, after \\r\\n and \\r became \\n; a BOM is dropped."""
    text = data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _lines(path: Path) -> list[str] | None:
    """The lines of a file; None when it is too large to read."""
    if os.lstat(path).st_size > MAX_FILE_BYTES:
        return None
    return _text_lines(Path(path).read_bytes())


def _fit(rows: list[str]) -> tuple[list[str], bool]:
    """The rows that fit into one result, cut at a line boundary; and whether some were left out."""
    budget, used, kept = MAX_RESULT_CHARS - 300, 0, []
    for row in rows:
        if used + len(row) + 1 > budget:
            return kept, True
        kept.append(row)
        used += len(row) + 1
    return kept, False


def _count_lines(path: Path) -> str:
    if os.lstat(path).st_size > MAX_FILE_BYTES:
        return "zu groß zum Lesen"
    data = Path(path).read_bytes()
    count = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
    return f"{count} Zeilen"


def _liste(task: Task) -> str:
    root = task.workdir.resolve()
    files = _files(root)
    rows = [f"{p.relative_to(root).as_posix()} ({_count_lines(p)})" for p in files[:MAX_LISTED]]
    if len(files) > MAX_LISTED:
        rows.append(f"(… und {len(files) - MAX_LISTED} weitere Dateien)")
    rows, cut = _fit(rows)
    return "\n".join(rows + ([CAP_NOTE] if cut else [])) or "Der Ordner ist leer."


def _lies(task: Task, pfad: str, ab: int = 1, zeilen: int = READ_LINES, spalte: int = 1) -> str:
    ab, zeilen, spalte = int(ab), int(zeilen), int(spalte)      # the schema lets 1.0 pass
    path = _inside(task, pfad)
    if not _plain(path):
        raise ToolError(f"Datei „{pfad}“ gibt es nicht. Vorhandene Dateien zeigt das Werkzeug liste.")
    lines = _lines(path)
    if lines is None:
        raise ToolError(f"Datei „{pfad}“ ist zu groß zum Lesen (mehr als {MAX_FILE_BYTES // (1024 * 1024)} MB).")
    if ab > max(len(lines), 1):
        raise ToolError(f"Datei „{pfad}“ hat nur {len(lines)} Zeilen.")
    last = min(ab - 1 + min(zeilen, READ_LINES), len(lines))
    rows = []
    for i in range(ab, last + 1):
        part = lines[i - 1][spalte - 1:]
        if len(part) > LINE_CHARS:
            part = (part[:LINE_CHARS] + f" … (Zeile gekürzt: {len(lines[i - 1])} Zeichen, "
                                        f"weiter mit spalte={spalte + LINE_CHARS})")
        rows.append(f"{i}: {part}")
    rows, cut = _fit(rows)
    end = ab - 1 + len(rows)
    return "\n".join(rows + [f"(Zeilen {ab} bis {end} von {len(lines)})"] + ([CAP_NOTE] if cut else []))


def _find(pattern: str, paths: list[str], root: str, limits: tuple[int, int]) -> tuple[list[str], bool]:
    """The hit lines, and whether the hit limit was reached. Runs in the child of _suche."""
    max_hits, line_chars = limits
    hits: list[str] = []
    rx = re.compile(pattern)
    for name in paths:
        path = Path(name)
        try:
            lines = _lines(path) or []
        except OSError:
            continue
        for n, line in enumerate(lines, 1):
            if rx.search(line):
                shown = line[:line_chars] + (" … (gekürzt)" if len(line) > line_chars else "")
                hits.append(f"{path.relative_to(root).as_posix()}:{n}: {shown}")
                if len(hits) == max_hits:
                    return hits, True
    return hits, False


def _search_child() -> None:
    """The child: the search as JSON on its input, the result as JSON on its output."""
    pattern, paths, root, limits = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdout.buffer.write(json.dumps(_find(pattern, paths, root, tuple(limits))).encode("utf-8"))
    sys.stdout.buffer.flush()


# A pattern that backtracks for minutes holds the GIL and cannot be interrupted in the process of the app, but a child
# can be killed. A plain child that loads only this module: a "spawn" child of multiprocessing loads the main module
# again, which is the whole app in the web worker (20 s on a machine with a virus scanner, longer than the time limit).
_CHILD = "import sys; sys.path.insert(0, sys.argv[1]); from bam_app.providers.file_tools import _search_child; _search_child()"
_PACKAGE_ROOT = str(Path(__file__).resolve().parents[2])


def _suche(task: Task, muster: str, pfad: str = "in") -> str:
    if len(muster) > MAX_PATTERN:
        raise ToolError(f"Das Muster ist zu lang (höchstens {MAX_PATTERN} Zeichen).")
    try:
        re.compile(muster)
    except re.error as e:
        raise ToolError(f"„{muster}“ ist kein gültiger regulärer Ausdruck: {e}") from None
    start, root = _inside(task, pfad), task.workdir.resolve()
    if _plain(start):
        paths = [start]
    elif start.is_dir():
        paths = _files(start)
    else:
        raise ToolError(f"„{pfad}“ gibt es nicht.")
    request = json.dumps([muster, [str(p) for p in paths], str(root), [MAX_HITS, LINE_CHARS]]).encode("utf-8")
    child = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-c", _CHILD, _PACKAGE_ROOT], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    job, result, late = None, None, False
    try:
        job = kill_with_me(child)      # Windows: the child ends with the app, also when the app is killed hard
        try:
            out, _ = child.communicate(request, timeout=SEARCH_SECONDS + START_SECONDS)
            if child.returncode == 0:
                result = json.loads(out.decode("utf-8"))
        except subprocess.TimeoutExpired:
            late = True
        except (OSError, ValueError):
            result = None
    finally:
        if child.poll() is None:
            child.kill()
        try:
            child.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        close_job(job)
    if late:
        raise ToolError("Die Suche dauert zu lange. Bitte ein einfacheres Muster verwenden "
                        "(keine verschachtelten Wiederholungen).")
    if result is None:
        raise ToolError("Die Suche ist fehlgeschlagen.")
    hits, reached = result
    if reached:
        hits = hits + [f"(nur die ersten {MAX_HITS} Treffer; Muster enger fassen)"]
    hits, cut = _fit(hits)
    return "\n".join(hits + ([CAP_NOTE] if cut else [])) or "Keine Treffer."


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
    # Between the check above and the write only another process could swap a parent folder for a link; a model
    # cannot: its calls run one after another and no tool creates links. mkstemp creates the file exclusively and
    # os.replace acts on the entry itself, so neither follows a link that sits at the name.
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".~", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(inhalt)
        try:
            os.replace(tmp, path)
        except PermissionError:        # Windows does not replace a read-only file
            if os.lstat(path).st_nlink != 1:       # the read-only bit would be cleared on the other name, too
                raise ToolError(f"„{pfad}“ lässt sich nicht ersetzen (schreibgeschützt und mit einer anderen "
                                f"Datei verbunden).") from None
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            os.replace(tmp, path)
    except UnicodeEncodeError:
        raise ToolError("Der Inhalt enthält ein ungültiges Zeichen (einzelnes Surrogat) und lässt sich "
                        "nicht speichern.") from None
    finally:
        if os.path.lexists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return f"{pfad} geschrieben ({len(inhalt.splitlines())} Zeilen)."


_RUN = {"liste": _liste, "lies": _lies, "suche": _suche, "schreibe": _schreibe}


def execute(task: Task, name: str, args: dict) -> tuple[str, bool]:
    """Run one tool call. Returns (text for the model, is_error). Never raises: the model gets the reason."""
    try:
        if not isinstance(name, str) or name not in _RUN:
            return f"Das Werkzeug „{name}“ gibt es nicht. Vorhanden: {', '.join(_RUN)}", True
        import jsonschema        # here, not at the top: the search child loads this module and has a time limit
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
