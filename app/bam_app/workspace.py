"""The work folder: projects/ and profiles/. May be a folder on a shared drive or a git clone."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from . import backend

NAME_RE = re.compile(r"[a-z][a-z0-9_]{1,40}")
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}
CODE_RE = re.compile(r"[A-Z0-9_.\-]+")      # what openBIS accepts as the code of a space or project


def code_error(value: str, label: str) -> str:
    """'' for a code openBIS accepts, else a sentence. The name shown in openBIS may differ from the code
    ("7.2 PGERARDS" shown, a code without the blank): the first read then fails with "illegal characters"."""
    if CODE_RE.fullmatch(value or ""):
        return ""
    return (f"{label} „{value}“ ist kein gültiger openBIS-Code: erlaubt sind nur Großbuchstaben, Ziffern, Unterstrich, "
            "Bindestrich und Punkt, keine Leerzeichen. Bitte den Code so eintragen, wie openBIS ihn im Pfad zeigt "
            "(zum Beispiel /7.2_MEIN_SPACE/MEIN_PROJEKT), nicht den angezeigten Namen.")


def code_problems(cfg: dict) -> list[str]:
    """The sentences for every space, project and inventory path of project.yaml that openBIS would refuse."""
    problems = [e for e in (code_error(str(cfg.get("space") or ""), "Space"),
                            code_error(str(cfg.get("project") or ""), "Projektcode")) if e]
    for path in cfg.get("inventory_projects") or []:
        parts = str(path).strip("/").split("/")
        if len(parts) != 2 or not str(path).startswith("/") or not all(CODE_RE.fullmatch(p) for p in parts):
            problems.append(f"Inventar-Projekt „{path}“: erwartet wird /SPACE/PROJEKT aus openBIS-Codes (Großbuchstaben, "
                            "Ziffern, Unterstrich, Bindestrich, Punkt; keine Leerzeichen).")
    return problems
STARTER_FILES = ("interview.md", "ablauf.md")   # everything else in templates/ the app writes when its step comes


UNREADABLE_STALE_SECONDS = 30      # an empty or unreadable lock file older than this is a leftover, not a start in progress
_now = time.time                   # replaced by tests


class Locked(RuntimeError):
    """Someone is running a task in this project. args[0]: {"user": ..., "since": ..., "host": ..., "pid": ...}."""


def _process_runs(pid: int) -> bool:
    """Does a process with this id exist? Never signals the process on Windows (os.kill(pid, 0) can end it there)."""
    if os.name == "nt":
        import ctypes

        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return kernel.GetLastError() == 5                # access denied: it runs, we may not look at it
        try:
            code = ctypes.c_ulong()
            if not kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)):
                return True
            return code.value == 259                         # STILL_ACTIVE
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def _text(value, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field}: Text erwartet")
    return value.strip()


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
        """Folder of a project. Names are single path segments; everything else is refused here, once."""
        if not isinstance(name, str) or not name or Path(name).name != name or name.startswith((".", "-")):
            raise ValueError(f"Ungültiger Projektname: {name!r}")
        return self.projects_dir / name

    def project_names(self) -> list[str]:
        if not self.projects_dir.is_dir():
            return []
        return sorted(p.name for p in self.projects_dir.iterdir()
                      if p.is_dir() and not p.name.startswith((".", "-")) and (p / "project.yaml").is_file())

    def load(self, name: str) -> dict:
        """Paths and settings of one project (tools/openbis_bridge.load_project)."""
        return backend.load_project(self.root, name)

    def create_project(self, name: str, *, title: str, title_en: str, division: str, instance: str, space: str,
                       project: str, inventory_projects: list[str] | tuple[str, ...] = (), summary_en: str = "",
                       language: str = "de") -> Path:
        """Create projects/<name>/ with project.yaml and the starter files. Nothing is left behind when it fails."""
        if not isinstance(name, str) or not NAME_RE.fullmatch(name) or name in RESERVED:
            raise ValueError(f"Projektname „{name}“: 2 bis 41 Zeichen, nur Kleinbuchstaben, Ziffern und Unterstrich, beginnend "
                             "mit einem Buchstaben; keine von Windows reservierten Namen wie „con“ oder „nul“")
        if language not in ("de", "en"):        # the language of the whole run (bam_app.i18n), chosen once here
            raise ValueError(f"Sprache „{language}“: erlaubt sind de und en")
        if isinstance(inventory_projects, str):
            raise ValueError("inventory_projects: Liste erwartet, nicht ein einzelner Text")
        pdir = self.project_dir(name)
        if pdir.exists():
            raise FileExistsError(f"Projekt „{name}“ gibt es schon")
        title_en = _text(title_en, "title_en")
        cfg = {
            "name": name, "title": _text(title, "title"), "title_en": title_en, "division": _text(division, "division"),
            "summary_en": _text(summary_en, "summary_en") or title_en, "instance": _text(instance, "instance").rstrip("/"),
            "space": _text(space, "space").upper(), "project": _text(project, "project").upper(),
            "inventory_projects": [_text(p, "inventory_projects").rstrip("/").upper() for p in inventory_projects],
            "bam_masterdata": f"{backend.STANDARD_REF} (noch nicht geprüft)",
            "language": language,
        }
        problems = code_problems(cfg) + backend.schema_errors(cfg, "project")
        if problems:
            raise ValueError("Die Angaben zum Projekt passen nicht: " + "; ".join(problems))
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.projects_dir / f".neu-{name}-{uuid.uuid4().hex[:8]}"   # built aside, then renamed into place
        try:
            tmp.mkdir()
            for rel in STARTER_FILES:
                text = (backend.REPO / "templates" / rel).read_text(encoding="utf-8")
                (tmp / rel).write_text(text.replace("<name>", name), encoding="utf-8")
            (tmp / "project.yaml").write_text(
                "# Projekt-Einstellungen, angelegt von der App. Keine Zugangsdaten hier eintragen.\n"
                + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
            os.rename(tmp, pdir)     # atomic; fails when someone else created the project in the meantime
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return pdir

    def settings_candidate(self, name: str, space: str, inventory_projects: list[str]) -> tuple[dict, dict, list[str]]:
        """(old cfg, new cfg, problems) for a change of the space and the inventory projects. Nothing is written."""
        path = self.project_dir(name) / "project.yaml"
        old = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(old, dict):
            raise ValueError("project.yaml: ganz oben muss eine Zuordnung stehen")
        new = dict(old)
        new["space"] = (space or "").strip().upper()
        new["inventory_projects"] = [p.strip().rstrip("/").upper() for p in inventory_projects if p and p.strip()]
        return old, new, code_problems(new) + backend.schema_errors(new, "project")

    def update_settings(self, name: str, space: str, inventory_projects: list[str]) -> tuple[dict, dict]:
        """Write the new space and inventory projects into project.yaml (the caller holds the project lock). The file is
        replaced in one step; every other setting stays as it was. Returns (old cfg, new cfg)."""
        old, new, problems = self.settings_candidate(name, space, inventory_projects)
        if problems:
            raise ValueError("Die Angaben zum Projekt passen nicht: " + "; ".join(problems))
        path = self.project_dir(name) / "project.yaml"
        tmp = path.with_name(f".project.yaml.{uuid.uuid4().hex[:8]}")
        tmp.write_text("# Projekt-Einstellungen, angelegt von der App. Keine Zugangsdaten hier eintragen.\n"
                       + yaml.safe_dump(new, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.replace(tmp, path)
        return old, new

    def locked_by(self, name: str) -> dict | None:
        """Who holds the lock, or None. A lock file that cannot be read (crash while writing) still counts as a lock."""
        path = self.project_dir(name) / ".lock"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            pass
        try:
            since = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
        except OSError:
            return None
        return {"user": "unbekannt", "host": "unbekannt", "since": since}

    def unreadable_lock_mtime(self, name: str) -> float | None:
        """The modification time of a lock file that is empty or cannot be read as a lock (a start that was cut off while the
        file was written), else None (no file, or a readable lock)."""
        path = self.project_dir(name) / ".lock"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            pass
        try:
            return path.stat().st_mtime
        except OSError:
            return None

    def lock_is_stale(self, name: str) -> bool:
        """True when the lock names this machine and a process that no longer runs, or when it is an empty or unreadable file
        older than UNREADABLE_STALE_SECONDS (nobody is writing it any more). Every other doubt: False."""
        mtime = self.unreadable_lock_mtime(name)
        if mtime is not None:
            return _now() - mtime > UNREADABLE_STALE_SECONDS
        try:
            data = json.loads((self.project_dir(name) / ".lock").read_text(encoding="utf-8"))
            pid = data["pid"]
            if not isinstance(data, dict) or data.get("host") != socket.gethostname() or isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid < 2**32:
                return False
            return not _process_runs(pid)
        except Exception:  # noqa: BLE001 - any doubt, also about the process check itself: the lock counts as held
            return False

    def clear_lock(self, name: str) -> None:
        """Remove a lock left behind by a crash. The caller asks the person first."""
        (self.project_dir(name) / ".lock").unlink(missing_ok=True)

    @contextmanager
    def lock(self, name: str, user: str):
        """Hold the project while a task runs. Not re-entrant: a second call, also by the same person, raises Locked.

        Released only if the lock is still ours: when someone cleared a stale lock and took it, theirs is left alone.
        """
        pdir = self.project_dir(name)
        if not pdir.is_dir():
            raise FileNotFoundError(f"Projekt „{name}“ gibt es nicht")
        path, token = pdir / ".lock", uuid.uuid4().hex
        body = json.dumps({"user": user, "since": datetime.now().isoformat(timespec="seconds"),
                           "host": socket.gethostname(), "pid": os.getpid(), "token": token})
        created = written = False
        try:        # from the creation of the file to the yield: an interrupt anywhere removes the file this call made
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                raise Locked(self.locked_by(name) or {"user": "unbekannt", "host": "unbekannt", "since": ""}) from None
            created = True
            try:
                os.write(fd, body.encode("utf-8"))
                os.fsync(fd)
                written = True
            finally:
                os.close(fd)
            yield
        finally:
            # only a file this call created: an empty one (never written) or one that still carries our token
            if created and (not written or (self.locked_by(name) or {}).get("token") == token):
                path.unlink(missing_ok=True)
