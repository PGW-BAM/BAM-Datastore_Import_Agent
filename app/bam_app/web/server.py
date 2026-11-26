"""The local web server: the app factory, start and end, one instance per person.

Later tasks add pages by writing a module with `router = APIRouter()` and listing it in ROUTERS; templates go to
web/templates, static files to web/static. Whatever a task needs at run time goes to `app.state` (the worker management
as `app.state.runs`, with `active()` and `stop_all()`, is the one thing this module already knows about).
"""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import secrets
import socket
import sys
import urllib.error
import urllib.request
import webbrowser
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, RedirectResponse, Response

from .. import backend, settings
from .. import workspace as workspace_module
from . import flash, jobs, pages, views_ki, views_muster, views_setup, views_start
from .security import SESSION_COOKIE, Gate, SecurityMiddleware
from .pages import error_response, make_environment, render

STATE_FILE = Path.home() / ".bam_app" / "server.json"
LOG_FILE = Path.home() / ".bam_app" / "server.log"
LOG_BYTES = 1024 * 1024
MARKER = {"app": "bam_app"}
STATIC = Path(__file__).parent / "static"
ROUTERS = [views_start.router, views_setup.router, views_ki.router, views_muster.router, jobs.router]
IDLE_LIMIT = 600.0
LOG = logging.getLogger("bam_app.web")


@dataclass
class Config:
    port: int
    launch_key: str
    server_secret: bytes
    workspace: Path | None = None
    clock: Callable[[], float] = field(default=None)       # filled in with time.monotonic
    idle_limit: float = IDLE_LIMIT
    check_every: float = 5.0

    def __post_init__(self):
        if self.clock is None:
            import time
            self.clock = time.monotonic


def load_static() -> dict[str, tuple[bytes, str]]:
    """Every static file, read once at start: web/static/** and the design tokens of the repository (tools/bam_tokens.css)."""
    files: dict[str, tuple[bytes, str]] = {}
    sources = {str(p.relative_to(STATIC).as_posix()): p for p in STATIC.rglob("*") if p.is_file()}
    tokens = backend.REPO / "tools" / "bam_tokens.css"
    if tokens.is_file():
        sources["bam_tokens.css"] = tokens
    kinds = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8"}
    for name, path in sources.items():
        kind = kinds.get(path.suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        files[name] = (path.read_bytes(), kind)
    return files


def create_app(config: Config) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=_lifespan)
    state = app.state
    state.config = config
    state.gate = Gate(config.launch_key, config.server_secret, config.clock)
    state.prefix = ""                            # the path prefix of the session pages (pages.url)
    state.jinja = make_environment(app)
    state.static = load_static()
    _setup_state(app)
    state.last_pulse = config.clock()
    state.stopping = False
    state.request_exit = lambda: None            # serve() replaces it by the call that ends uvicorn

    def stop() -> None:
        """End the server: running jobs first, then the web server itself. Safe to call twice."""
        if state.stopping:
            return
        state.stopping = True
        runs = getattr(state, "runs", None)
        if runs is not None:
            try:
                runs.stop_all()
            except Exception:       # noqa: BLE001 - the server ends in any case
                LOG.exception("Arbeitsprozesse ließen sich nicht beenden")
        state.request_exit()

    def idle_check() -> bool:
        """True (and the server is told to stop) when no page has pulsed for the idle limit and no job is working."""
        if state.stopping:
            return True
        if config.clock() - state.last_pulse < config.idle_limit:
            return False
        runs = getattr(state, "runs", None)
        if runs is not None and runs.active():
            return False
        if state.jobs.running():               # a check or a trial run in a child process
            return False
        stop()
        return True

    state.stop = stop
    state.idle_check = idle_check

    app.add_middleware(SecurityMiddleware, pages=pages)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _bad_request)
    _core_routes(app)
    for router in ROUTERS:
        app.include_router(router)
    return app


RUNS_ACTIVE = ("Solange ein Projekt bearbeitet wird, lässt sich der Arbeitsordner nicht wechseln. "
               "Bitte warten Sie, bis der Lauf beendet ist, oder brechen Sie ihn ab.")


def _setup_state(app: FastAPI) -> None:
    """What the set-up pages and "KI verbinden" need: the jobs in child processes (jobs.py), the messages for the next
    page (flash.py), the last model list per provider, the console starter for `claude auth login`, set_workspace."""
    state = app.state
    state.model_lists = {}
    state.flash = flash.Store()
    state.jobs = jobs.Jobs(on_done=views_ki.remember_models(app))
    state.open_console = views_ki.open_console
    state.probe_stale = False

    def set_workspace(path) -> str:
        """Make a work folder effective at once. "" or a German sentence (refused while a run is active). A worker
        management bound to the old folder is dropped."""
        runs = getattr(state, "runs", None)
        if runs is not None:
            try:
                active = runs.active()
            except Exception:       # noqa: BLE001 - unknown: refuse rather than pull the folder from under a run
                active = True
            if active:
                return RUNS_ACTIVE
        new = Path(path)
        state.config.workspace = new
        if runs is not None and Path(getattr(runs, "workspace", new)) != new:
            state.runs = None
        return ""

    state.set_workspace = set_workspace


@asynccontextmanager
async def _lifespan(app: FastAPI):
    async def watch():
        while True:
            await asyncio.sleep(app.state.config.check_every)
            if await asyncio.to_thread(app.state.idle_check):
                return
    task = asyncio.create_task(watch())
    try:
        yield
    finally:
        task.cancel()


async def _http_error(request: Request, exc: StarletteHTTPException):
    return error_response(request.app, request.scope, exc.status_code)


async def _bad_request(request: Request, exc: RequestValidationError):
    return error_response(request.app, request.scope, 400)


def _core_routes(app: FastAPI) -> None:
    @app.get("/ping")
    def ping():
        return JSONResponse(MARKER)

    @app.post("/launch")
    def launch(request: Request):
        if not request.app.state.gate.check_launch_key(request.headers.get("x-launch-key")):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        return JSONResponse({"ticket": request.app.state.gate.new_ticket()})

    @app.get("/enter")
    def enter(request: Request):
        session = request.app.state.gate.redeem(request.query_params.get("ticket"))
        if session is None:
            return error_response(request.app, request.scope, 401)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(SESSION_COOKIE, session, httponly=True, samesite="strict", path="/")
        return response

    @app.api_route("/static/{name:path}", methods=["GET", "HEAD"])
    def static(name: str, request: Request):
        found = request.app.state.static.get(name)
        if found is None:
            raise HTTPException(404)
        body, kind = found
        return Response(body, media_type=kind, headers={"cache-control": "max-age=300"})

    @app.post("/puls")
    def pulse(request: Request):
        request.app.state.last_pulse = request.app.state.config.clock()
        return Response(status_code=204)

    @app.post("/beenden")
    def quit_(request: Request):
        response = render(request, "quit.html")
        response.background = BackgroundTask(request.app.state.stop)
        return response


# --- state file, one instance per person -------------------------------------------------------------------------

def write_state(port: int, launch_key: str) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps({"pid": os.getpid(), "port": port, "launch_key": launch_key,
                       "started": datetime.now().isoformat(timespec="seconds")})
    tmp = STATE_FILE.with_name(f"{STATE_FILE.name}.{os.getpid()}.tmp")
    tmp.write_text(body, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, STATE_FILE)


def remove_state() -> None:
    """Remove the state file, but only our own: a newer server may have replaced it."""
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("pid") == os.getpid():
            STATE_FILE.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def _alive(pid: int) -> bool:
    return workspace_module._process_runs(pid)


def _local(url: str, *, method: str = "GET", headers: dict | None = None, timeout: float = 2.0) -> bytes | None:
    """One request to 127.0.0.1 (never through a proxy, never anywhere else). None for any failure."""
    assert url.startswith("http://127.0.0.1:")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, method=method, headers=headers or {}, data=b"" if method == "POST" else None)
    try:
        with opener.open(request, timeout=timeout) as answer:
            return answer.read(65536)
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _ping(port: int) -> bool:
    body = _local(f"http://127.0.0.1:{port}/ping", timeout=2.0)
    try:
        return body is not None and json.loads(body) == MARKER
    except ValueError:
        return False


def _request_ticket(port: int, launch_key: str) -> str | None:
    body = _local(f"http://127.0.0.1:{port}/launch", method="POST", headers={"X-Launch-Key": launch_key}, timeout=5.0)
    try:
        ticket = json.loads(body)["ticket"] if body else None
    except (ValueError, KeyError, TypeError):
        return None
    return ticket if isinstance(ticket, str) and ticket else None


def running_instance() -> dict | None:
    """The state of a server of this person that is really there: the file, a live process, and the app's own answer."""
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid, port, key = data.get("pid"), data.get("port"), data.get("launch_key")
    if (isinstance(pid, bool) or not isinstance(pid, int) or isinstance(port, bool) or not isinstance(port, int)
            or not 0 < port < 65536 or not isinstance(key, str) or not key):
        return None
    if not _alive(pid) or not _ping(port):
        return None
    return data


# --- start --------------------------------------------------------------------------------------------------------

def _say(text: str) -> None:
    if sys.stdout is not None:          # pythonw.exe has no console
        try:
            print(text, flush=True)
        except (OSError, ValueError):
            pass


def _open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception:       # noqa: BLE001 - no browser: the person can still use the printed address
        pass


def _announce(url: str, open_browser: bool, say: Callable[[str], None]) -> None:
    if open_browser:
        _open_browser(url)
    else:
        say(f"Die App ist erreichbar unter: {url}")


def log_config(path: Path) -> dict:
    """uvicorn's logging without any stream: errors go to a rotating file, the access log is off altogether."""
    return {
        "version": 1, "disable_existing_loggers": False,
        "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
        "handlers": {"file": {"class": "logging.handlers.RotatingFileHandler", "filename": str(path), "maxBytes": LOG_BYTES,
                              "backupCount": 1, "encoding": "utf-8", "delay": True, "formatter": "plain"}},
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "WARNING", "propagate": False},
            "uvicorn.error": {"handlers": [], "level": "WARNING", "propagate": True},
            "uvicorn.access": {"handlers": [], "level": 60, "propagate": False},
            "bam_app.web": {"handlers": ["file"], "level": "INFO", "propagate": False},
        },
    }


def serve(workspace: Path | None = None, *, open_browser: bool = True, say: Callable[[str], None] | None = None) -> int:
    """Start the server on 127.0.0.1 (or ask the running one for a new window) and wait until it ends."""
    import uvicorn
    say = say or _say
    existing = running_instance()
    if existing is not None:
        ticket = _request_ticket(existing["port"], existing["launch_key"])
        if ticket is None:
            say("Die App läuft schon, ließ sich aber nicht ansprechen. Bitte beenden Sie sie und starten Sie neu.")
            return 1
        _announce(f"http://127.0.0.1:{existing['port']}/enter?ticket={ticket}", open_browser, say)
        return 0

    if workspace is None:
        saved = settings.load().get("workspace")
        workspace = Path(saved) if saved else None

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))                 # the port is ours from here on: no race for it
    sock.listen(64)
    port = sock.getsockname()[1]
    config = Config(port=port, launch_key=secrets.token_urlsafe(32), server_secret=secrets.token_bytes(32), workspace=workspace)
    app = create_app(config)
    server = uvicorn.Server(uvicorn.Config(
        app, log_config=log_config(LOG_FILE), access_log=False, lifespan="on", ws="none", http="h11", loop="asyncio",
        proxy_headers=False, server_header=False, date_header=False))
    app.state.request_exit = lambda: setattr(server, "should_exit", True)
    try:
        write_state(port, config.launch_key)
        _announce(f"http://127.0.0.1:{port}/enter?ticket={app.state.gate.new_ticket()}", open_browser, say)
        server.run(sockets=[sock])
    finally:
        remove_state()
        sock.close()
    return 0
