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
