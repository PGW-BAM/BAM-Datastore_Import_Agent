"""The only module that imports tools/*. Everything else in the app goes through here."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
if not (TOOLS / "openbis_bridge.py").is_file():
    raise ImportError(f"bam_app needs the repository's tools/ folder next to app/ (looked in {TOOLS}). Install with: pip install -e app")
STANDARD_REF = "main"  # bam-masterdata is a living project: the app follows this branch, never a frozen release
# The tools are plain scripts imported by bare name (bruecke, check_files, ...), so the app must never add
# top-level modules with those names.
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import bruecke as _bruecke  # noqa: E402
import build_request as _build_request  # noqa: E402
import check_files as _check_files  # noqa: E402
import openbis_bridge as bridge  # noqa: E402,F401  (re-exported: read_inventory, check, apply, ...)
import render_review as _render_review  # noqa: E402


class ToolError(RuntimeError):
    """A tool refused to work; the message is what it printed."""


_LOCK = threading.RLock()   # redirect_stdout swaps the process-wide sys.stdout; the tools also write project files unlocked


def _quiet(fn, *args, **kwargs):
    """Run a tool function with its prints captured. Any failure becomes a ToolError that carries what it printed."""
    buf = io.StringIO()
    with _LOCK, contextlib.redirect_stdout(buf):
        try:
            result = fn(*args, **kwargs)
        except ToolError:
            raise
        except SystemExit as e:      # argparse in a tool's main()
            raise ToolError((buf.getvalue() + f"\n{e.code}").strip()) from e
        except Exception as e:       # noqa: BLE001 - the tools raise plain exceptions for missing or broken files
            raise ToolError((buf.getvalue() + f"\n{type(e).__name__}: {e}").strip()) from e
    return result, buf.getvalue().strip()


def _safe(name: str) -> str:
    if not name or Path(name).name != name or name.startswith(("-", ".")):
        raise ToolError(f"Ungültiger Projektname: {name!r}")
    return name


def load_project(root: Path, name: str) -> dict:
    return bridge.load_project(Path(root), _safe(name))


def check_project(root: Path, name: str, kinds=_check_files.KINDS, required=()) -> tuple[list[str], list[str]]:
    return _check_files.check_project(Path(root), _safe(name), tuple(kinds), tuple(required))


def schema_errors(data, kind: str) -> list[str]:
    """Problems of a dict against schemas/<kind>.schema.json (kind: project | design | structure)."""
    return _check_files._schema_errors(data, kind)


def render_review(root: Path, name: str, view: str) -> Path:
    """Write review/<view>.html and .md. view: prd | struktur | antrag | trockenlauf."""
    _safe(name)
    if view not in _render_review.VIEWS:
        raise ToolError(f"Unbekannte Prüfseite {view!r} (möglich: {', '.join(sorted(_render_review.VIEWS))})")
    code, text = _quiet(_render_review.main, [name, view, "--repo", str(root)])
    if code != 0:
        raise ToolError(text)
    return Path(root) / "projects" / name / "review" / f"{view}.html"


def build_request(root: Path, name: str, with_tools: bool = True) -> dict:
    argv = [_safe(name), "--repo", str(root)] + ([] if with_tools else ["--ohne-werkzeuge"])
    with _no_secrets():      # the tools load the project's Python files
        code, text = _quiet(_build_request.main, argv)
        if code != 0:
            raise ToolError(text)
        return json.loads((Path(root) / "projects" / name / "request" / "request.json").read_text(encoding="utf-8"))


SECRET_MARKS = ("TOKEN", "API_KEY", "APIKEY", "SECRET", "PASSWORD", "PASSWD")


def _is_secret(key: str) -> bool:
    return any(mark in key.upper() for mark in SECRET_MARKS)


def _tool_env() -> dict:
    """The environment for code that loads generated modules: no token, key or password of the person."""
    return {k: v for k, v in os.environ.items() if not _is_secret(k)}


@contextlib.contextmanager
def _no_secrets():
    """Tools that start processes inherit os.environ and take no env: hide the secrets while they run."""
    with _LOCK:
        hidden = {k: os.environ.pop(k) for k in [k for k in os.environ if _is_secret(k)]}
        try:
            yield
        finally:
            os.environ.update(hidden)


def checker(datamodel: Path, scratch: Path) -> dict:
    """bam-masterdata checker. {"ran": True, "errors": int, "warnings": int, "warning_texts": [...]} or
    {"ran": False, "reason": str} when the command is not installed or failed to start."""
    exe_dir = Path(sys.executable).parent
    for folder in (exe_dir, exe_dir / "Scripts"):      # the command sits next to the interpreter, activated venv or not
        if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    Path(scratch).mkdir(parents=True, exist_ok=True)
    with _no_secrets():
        try:
            return _build_request.run_tools(Path(datamodel), Path(scratch))
        except Exception as e:  # noqa: BLE001
            return {"ran": False, "reason": f"{type(e).__name__}: {e}"}


def export_spec(datamodel: Path) -> tuple[dict | None, str]:
    """Import test and target state of the masterdata. Runs in its own process: generated code is imported."""
    with _LOCK:      # a concurrent _no_secrets must not be half-way through changing os.environ while it is copied
        env = {**_tool_env(), "PYTHONUTF8": "1"}
    try:
        r = subprocess.run([sys.executable, str(TOOLS / "export_spec.py"), str(datamodel)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=env, timeout=120)
    except subprocess.TimeoutExpired:
        return None, "Zeitüberschreitung beim Laden der Klassen (120 Sekunden)"
    if r.returncode != 0:
        return None, (r.stderr or r.stdout).strip()
    try:
        return json.loads(r.stdout), ""
    except json.JSONDecodeError:
        return None, "export_spec lieferte kein JSON:\n" + (r.stderr or r.stdout).strip()[-2000:]


def bridge_run(project: dict, action: str, call, yes: bool = False, ask=None) -> tuple[int, str]:
    """lesen | pruefen | trockenlauf | anlegen, same files as tools/bruecke.py. Returns (exit code, output).
    Creating needs yes=True or an own ask; without either it declines (never prompts on the console)."""
    return _quiet(_bruecke.run, project, action, call, yes=yes, ask=ask or (lambda _question: "nein"))
