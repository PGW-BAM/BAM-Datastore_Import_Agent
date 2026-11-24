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
