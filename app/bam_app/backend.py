"""The only module that imports tools/*. Everything else in the app goes through here."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools"
if not (TOOLS / "openbis_bridge.py").is_file():
    raise ImportError(f"bam_app needs the repository's tools/ folder next to app/ (looked in {TOOLS}). Install with: pip install -e app")
STANDARD_REF = "main"  # bam-masterdata is a living project: the app follows this branch, never a frozen release
STANDARD_CLONE = Path.home() / ".bam_app" / "bam-masterdata"      # the app's checkout of it
# The tools are plain scripts imported by bare name (bruecke, check_files, ...), so the app must never add
# top-level modules with those names.
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import bruecke as _bruecke  # noqa: E402
import build_catalog as _build_catalog  # noqa: E402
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


def render_review(root: Path, name: str, view: str, embedded: bool = False, out: Path | None = None) -> Path:
    """Write review/<view>.html and .md. view: prd | struktur | antrag | trockenlauf.

    embedded: the page also reports its answer, height and readiness to the page that embeds it (iframe).
    out: the page goes there (the .md beside it) instead of review/<view>.html. Without both, nothing changes."""
    _safe(name)
    if view not in _render_review.VIEWS:
        raise ToolError(f"Unbekannte Prüfseite {view!r} (möglich: {', '.join(sorted(_render_review.VIEWS))})")
    argv = [name, view, "--repo", str(root)]
    if embedded:
        argv.append("--embedded")
    if out is not None:
        argv += ["--out", str(Path(out).resolve())]
    code, text = _quiet(_render_review.main, argv)
    if code != 0:
        raise ToolError(text)
    return Path(out) if out is not None else Path(root) / "projects" / name / "review" / f"{view}.html"


def build_request(root: Path, name: str, with_tools: bool = True) -> dict:
    root = Path(root).resolve()         # the tools run in another working directory: every path must be absolute
    argv = [_safe(name), "--repo", str(root)] + ([] if with_tools else ["--ohne-werkzeuge"])
    _drop_bytecode(root / "projects" / name / "datamodel")
    with _tool_context():      # the tools load the project's Python files
        code, text = _quiet(_build_request.main, argv)
        if code != 0:
            raise ToolError(text)
        return json.loads((root / "projects" / name / "request" / "request.json").read_text(encoding="utf-8"))


SECRET_MARKS = ("TOKEN", "API_KEY", "APIKEY", "SECRET", "PASSWORD", "PASSWD")


def _is_secret(key: str) -> bool:
    return any(mark in key.upper() for mark in SECRET_MARKS)


def _standard_path(current: str | None) -> str | None:
    """PYTHONPATH with the app's checkout of bam-masterdata in front, so that tools import the state the catalog was
    made from. Unchanged when there is no checkout."""
    if not (Path(STANDARD_CLONE) / "bam_masterdata").is_dir():
        return current
    parts = (current or "").split(os.pathsep) if current else []
    return os.pathsep.join([str(STANDARD_CLONE)] + [p for p in parts if p != str(STANDARD_CLONE)])


def _tool_env() -> dict:
    """The environment for code that loads generated modules: no token, key or password of the person."""
    env = {k: v for k, v in os.environ.items() if not _is_secret(k)}
    path = _standard_path(env.get("PYTHONPATH"))
    if path is not None:
        env["PYTHONPATH"] = path
    return env


def _drop_bytecode(folder: Path) -> None:
    """Remove every __pycache__ below a folder: Python prefers a matching .pyc to the source that was checked.
    Links are never followed; a link named __pycache__ is removed as a link."""
    for here, dirs, _files in os.walk(folder, followlinks=False):
        for x in list(dirs):
            path = os.path.join(here, x)
            link = os.path.islink(path) or bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)
            if x != "__pycache__":
                if link:
                    dirs.remove(x)          # not followed
                continue
            dirs.remove(x)
            if link:
                try:
                    os.unlink(path)
                except OSError:
                    os.rmdir(path)
                continue
            for sub, _d, names in os.walk(path):
                for n in names:
                    os.chmod(os.path.join(sub, n), stat.S_IREAD | stat.S_IWRITE)
            shutil.rmtree(path)


@contextlib.contextmanager
def _tool_context():
    """Tools that start processes inherit os.environ and the working directory and take neither as a parameter:
    hide the secrets and run in an empty working directory while they run. Paths handed in must be absolute."""
    with _LOCK:
        hidden = {k: os.environ.pop(k) for k in [k for k in os.environ if _is_secret(k)]}
        python_path = os.environ.get("PYTHONPATH")
        path = _standard_path(python_path)
        if path is not None:
            os.environ["PYTHONPATH"] = path
        before = os.getcwd()
        try:
            with tempfile.TemporaryDirectory() as empty:
                os.chdir(empty)
                try:
                    yield
                finally:
                    os.chdir(before)
        finally:
            os.environ.update(hidden)
            if python_path is None:
                os.environ.pop("PYTHONPATH", None)
            else:
                os.environ["PYTHONPATH"] = python_path


def checker(datamodel: Path, scratch: Path) -> dict:
    """bam-masterdata checker. {"ran": True, "errors": int, "warnings": int, "warning_texts": [...]} or
    {"ran": False, "reason": str} when the command is not installed or failed to start."""
    exe_dir = Path(sys.executable).parent
    for folder in (exe_dir, exe_dir / "Scripts"):      # the command sits next to the interpreter, activated venv or not
        if str(folder) not in os.environ.get("PATH", "").split(os.pathsep):
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")
    datamodel, scratch = Path(datamodel).resolve(), Path(scratch).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    _drop_bytecode(datamodel)
    with _tool_context():
        try:
            res = _build_request.run_tools(datamodel, scratch)
        except Exception as e:  # noqa: BLE001
            return {"ran": False, "reason": f"{type(e).__name__}: {e}"}
    if res.get("ran"):
        # run_tools counts "[error" lines and ignores the exit code: a checker that crashed, or wrote nothing, passes
        try:
            lines = [ln.strip() for ln in (scratch / "checker.log").read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        except OSError:
            lines = []
        if not lines:
            return {"ran": False, "reason": "kein Protokoll"}
        if any("Traceback (most recent call last)" in ln for ln in lines):
            return {"ran": False, "reason": lines[-1]}
    return res


def export_spec(datamodel: Path) -> tuple[dict | None, str]:
    """Import test and target state of the masterdata. Runs in its own process: generated code is imported."""
    datamodel = Path(datamodel).resolve()
    _drop_bytecode(datamodel)
    with _LOCK:      # a concurrent _tool_context must not be half-way through changing os.environ while it is copied
        env = {**_tool_env(), "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        with tempfile.TemporaryDirectory() as empty:      # the checker of bam_masterdata also reads ./datamodel
            r = subprocess.run([sys.executable, str(TOOLS / "export_spec.py"), str(datamodel)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", env=env, cwd=empty, timeout=120)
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


def _replace(tmp: Path, target: Path) -> None:
    for attempt in range(5):        # a virus scanner or an open viewer may hold the file for a moment
        try:
            os.replace(tmp, target)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1)


def build_catalog(clone: Path, root: Path) -> dict:
    """Catalog of the standard from a bam-masterdata checkout, written to <root>/generated/. Only datamodel/v0.
    The tool's git calls run without secrets; both files are written whole (catalog.json last: its sha marks the
    catalog as complete)."""
    clone, root = Path(clone).resolve(), Path(root).resolve()
    with _tool_context():
        cat = _build_catalog.build(clone)
    if not cat.get("sha"):
        raise ToolError("Der Stand der lokalen Kopie von bam-masterdata lässt sich nicht bestimmen.")
    out = root / "generated"
    out.mkdir(parents=True, exist_ok=True)
    for name, text in (("CATALOG.md", _build_catalog.render_md(cat)),
                       ("catalog.json", json.dumps(cat, indent=1, ensure_ascii=False, sort_keys=True))):
        tmp = out / (name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        _replace(tmp, out / name)
    return cat
