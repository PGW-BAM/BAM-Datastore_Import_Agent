"""The local web server: the app factory, start and end, one instance per person.

Later tasks add pages by writing a module with `router = APIRouter()` and listing it in ROUTERS; templates go to
web/templates, static files to web/static. Whatever a task needs at run time goes to `app.state` (the worker management
as `app.state.runs`, with `active()` and `stop_all()`, is the one thing this module already knows about).
"""

from __future__ import annotations

import asyncio
import json
import hmac
import logging
import logging.config
import mimetypes
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.background import BackgroundTask
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, RedirectResponse, Response

from .. import backend, settings
from .. import workspace as workspace_module
from . import (flash, jobs, pages, review_docs, views_ki, views_muster, views_projekt, views_rueckblick, views_setup,
               views_start)
from . import security
from .runs import Runs
from .security import SESSION_COOKIE, Gate, SecurityMiddleware
from .pages import error_response, make_environment, render

STATE_FILE = Path.home() / ".bam_app" / "server.json"
LOG_FILE = Path.home() / ".bam_app" / "server.log"
LOG_BYTES = 1024 * 1024
STATIC = Path(__file__).parent / "static"
ROUTERS = [views_start.router, views_projekt.router, views_rueckblick.router, views_setup.router, views_ki.router,
           views_muster.router, jobs.router]
IDLE_LIMIT = 12 * 3600.0        # a working day: sleeping tabs (Edge, Chrome's Memory Saver) stop pulsing for hours
CLOCK_JUMP = 60.0               # seconds more than two watcher ticks may differ before the clock is taken to have jumped
LOG = logging.getLogger("bam_app.web")


def _wall() -> float:
    return time.time()


@dataclass
class Config:
    port: int
    launch_key: str
    server_secret: bytes
    workspace: Path | None = None
    clock: Callable[[], float] = field(default=None)       # filled in with time.monotonic
    idle_limit: float = IDLE_LIMIT
    check_every: float = 5.0
    prefix: str | None = None             # the path of the session pages; None: a new random one (/s/<token>) at each start
    replay: Path | None = None            # demonstrations and tests only (serve --replay): runs play prepared results
    offline: bool = False                 # serve --offline: runs do not fetch the standard
    wall: Callable[[], float] = field(default=None)         # the wall clock (filled in with time.time); a jump of it is noticed

    def __post_init__(self):
        if self.wall is None:
            self.wall = _wall
        if self.clock is None:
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
    # Every session page lives below this random path and the session cookie is limited to it: a program on another
    # local port, to which the browser sends cookies of 127.0.0.1 too, neither gets the cookie for a page of the app
    # nor learns the address of one. (pages.url builds addresses from it.)
    state.prefix = config.prefix if config.prefix is not None else "/s/" + secrets.token_urlsafe(16)
    state.jinja = make_environment(app)
    state.static = load_static()
    _setup_state(app)
    state.last_pulse = config.clock()
    state.tick = (config.clock(), config.wall())     # the clocks at the last watcher tick (idle_check)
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
        """True (and the server is told to stop) when no page has pulsed for the idle limit and no job is working.
        Called by the watcher every few seconds. When a clock has jumped between two calls (the machine slept, the wall clock
        was set), the idle period starts again instead: the tabs could not pulse while it slept."""
        if state.stopping:
            return True
        try:
            now, wall = config.clock(), config.wall()
            moved, wall_moved = now - state.tick[0], wall - state.tick[1]
            state.tick = (now, wall)
            if moved > CLOCK_JUMP or moved < 0 or wall_moved > CLOCK_JUMP or abs(wall_moved - moved) > CLOCK_JUMP:
                state.last_pulse = now
                return False
            if now - state.last_pulse < config.idle_limit:
                return False
            runs = getattr(state, "runs", None)
            if runs is not None and runs.active():
                return False
            if state.jobs.running():               # a check or a trial run in a child process
                return False
        except Exception:       # noqa: BLE001 - one failed check must not end the watch (and so the idle shutdown) for good
            LOG.exception("Prüfung auf Leerlauf fehlgeschlagen")
            return False
        stop()
        return True

    state.stop = stop
    state.idle_check = idle_check

    app.add_middleware(SecurityMiddleware, pages=pages)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _bad_request)
    _open_routes(app)
    session_routes = _session_routes()
    for router in [session_routes, *ROUTERS]:
        app.include_router(router, prefix=state.prefix)
    return app


RUNS_ACTIVE = ("Solange ein Projekt bearbeitet wird, lässt sich der Arbeitsordner nicht wechseln. "
               "Bitte warten Sie, bis der Lauf beendet ist, oder brechen Sie ihn ab.")


def _setup_state(app: FastAPI) -> None:
    """What the set-up pages and "KI verbinden" need: the jobs in child processes (jobs.py), the messages for the next
    page (flash.py), the last model list per provider, the console starter for `claude auth login`, set_workspace."""
    state = app.state
    state.model_lists = {}
    state.flash = flash.Store()
    state.review_docs = review_docs.Store(state.config.clock)
    state.jobs = jobs.Jobs(on_done=views_ki.remember_models(app))
    state.open_console = views_ki.open_console
    state.probe_stale = False
    cfg = state.config
    # the worker management of the current work folder; replay and offline come only from the command line (serve)
    state.make_runs = lambda folder: Runs(Path(folder), replay=cfg.replay, offline=cfg.offline)
    state.runs = state.make_runs(cfg.workspace) if cfg.workspace is not None else None

    def set_workspace(path) -> str:
        """Make a work folder effective at once. "" or a German sentence (refused while a run is active). A worker
        management bound to the old folder is replaced by one for the new folder."""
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
        if runs is None or Path(getattr(runs, "workspace", new)) != new:
            state.runs = state.make_runs(new)
        return ""

    state.set_workspace = set_workspace


@asynccontextmanager
async def _lifespan(app: FastAPI):
    async def watch():
        while True:
            await asyncio.sleep(app.state.config.check_every)
            try:
                if await asyncio.to_thread(app.state.idle_check):
                    return
            except Exception:       # noqa: BLE001 - the watch goes on
                LOG.exception("Prüfung auf Leerlauf fehlgeschlagen")
    task = asyncio.create_task(watch())
    try:
        yield
    finally:
        task.cancel()


async def _http_error(request: Request, exc: StarletteHTTPException):
    return error_response(request.app, request.scope, exc.status_code)


async def _bad_request(request: Request, exc: RequestValidationError):
    return error_response(request.app, request.scope, 400)


def _open_routes(app: FastAPI) -> None:
    """The routes at the root that need no session: /launch, /enter and /static (the allowlist of security.py)."""
    @app.post("/launch")
    def launch(request: Request):
        gate = request.app.state.gate
        nonce = request.headers.get("x-launch-nonce")
        if not gate.check_launch(nonce, request.headers.get("x-launch-time"), request.headers.get("x-launch-proof")):
            return JSONResponse({"error": "forbidden"}, status_code=403)
        ticket = gate.new_ticket()
        return JSONResponse({"ticket": ticket, "proof": gate.server_proof(nonce, ticket)})

    @app.get("/enter")
    def enter(request: Request):
        session = request.app.state.gate.redeem(request.query_params.get("ticket"))
        if session is None:
            return error_response(request.app, request.scope, 401)
        response = pages.redirect(request, "/")
        response.set_cookie(SESSION_COOKIE, session, httponly=True, samesite="strict", path=pages.url(request, "/"))
        return response

    @app.api_route("/r/{token}", methods=["GET", "HEAD"])
    def review_document(token: str, request: Request):
        """A review page for the frame of a project page (review_docs.py). Unknown, expired or no longer open: a bare 404."""
        return views_projekt.review_document(request.app, token)

    @app.api_route("/static/{name:path}", methods=["GET", "HEAD"])
    def static(name: str, request: Request):
        found = request.app.state.static.get(name)
        if found is None:
            raise HTTPException(404)
        body, kind = found
        return Response(body, media_type=kind, headers={"cache-control": "max-age=300"})


def _session_routes() -> APIRouter:
    """Pulse and quit: session routes like all others (included below the prefix)."""
    router = APIRouter()

    @router.post("/puls")
    def pulse(request: Request):
        request.app.state.last_pulse = request.app.state.config.clock()
        return Response(status_code=204)

    @router.post("/beenden")
    def quit_(request: Request):
        response = render(request, "quit.html")
        response.background = BackgroundTask(request.app.state.stop)
        return response

    return router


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
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError("only 127.0.0.1")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, method=method, headers=headers or {}, data=b"" if method == "POST" else None)
    try:
        with opener.open(request, timeout=timeout) as answer:
            return answer.read(65536)
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _request_ticket(port: int, launch_key: str) -> str | None:
    """Ask the server on this port for a ticket and prove both ways who is who. The launch key is never sent: the client
    sends a nonce and HMAC(key, "c"+nonce); only a server that knows the key can answer with HMAC(key, "s"+nonce+ticket).
    Whatever else holds the port (the process of the state file died and the port was reused) gets nothing it could use,
    and nothing is opened for it. None for any failure or a wrong proof."""
    nonce = secrets.token_urlsafe(16)
    stamp = int(_wall())
    body = _local(f"http://127.0.0.1:{port}/launch", method="POST", timeout=5.0, headers={
        "X-Launch-Nonce": nonce, "X-Launch-Time": str(stamp),
        "X-Launch-Proof": security.launch_client_proof(launch_key, nonce, stamp)})
    try:
        answer = json.loads(body) if body else None
        ticket, proof = answer["ticket"], answer["proof"]
    except (ValueError, KeyError, TypeError):
        return None
    if not (isinstance(ticket, str) and ticket and isinstance(proof, str)):
        return None
    expected = security.launch_server_proof(launch_key, nonce, ticket)
    return ticket if hmac.compare_digest(proof.encode("utf-8"), expected.encode("utf-8")) else None


def running_instance() -> dict | None:
    """A server of this person that is really there: the state file, a live process (not enough alone: pids and ports
    are reused) and the proof of the key. The result is the state plus a first ticket for a new window ("ticket")."""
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
    if not _alive(pid):
        return None
    ticket = _request_ticket(port, key)
    if ticket is None:
        return None
    return {**data, "ticket": ticket}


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
        "filters": {"mask": {"()": "bam_app.web.security.SecretMask"}},
        "handlers": {"file": {"class": "logging.handlers.RotatingFileHandler", "filename": str(path), "maxBytes": LOG_BYTES,
                              "backupCount": 1, "encoding": "utf-8", "delay": True, "formatter": "plain",
                              "filters": ["mask"]}},
        "loggers": {
            "uvicorn": {"handlers": ["file"], "level": "WARNING", "propagate": False},
            "uvicorn.error": {"handlers": [], "level": "WARNING", "propagate": True},
            "uvicorn.access": {"handlers": [], "level": 60, "propagate": False},
            "bam_app.web": {"handlers": ["file"], "level": "INFO", "propagate": False},
        },
    }


def serve(workspace: Path | None = None, *, open_browser: bool = True, say: Callable[[str], None] | None = None,
          replay: Path | None = None, offline: bool = False) -> int:
    """Start the server on 127.0.0.1 (or ask the running one for a new window) and wait until it ends.
    replay / offline (demonstrations): every run plays the results of that folder and does not fetch the standard.

    Exit code: 0 when the server ran and ended (or a running one was asked for a new window), non-zero when it could not
    start: the launcher reads 0 as "a server was already running"."""
    say = say or _say
    from ..quiet import no_console_windows
    no_console_windows()    # the server has no console: nothing it starts may open one (see bam_app/quiet.py)
    try:                # the file log first: whatever fails below, also in settings or create_app, lands in server.log
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        logging.config.dictConfig(log_config(LOG_FILE))
    except Exception:       # noqa: BLE001 - no log is no reason not to start
        pass
    try:
        return _serve(workspace, open_browser, say, replay, offline)
    except Exception:       # noqa: BLE001 - a sentence for the person, the traceback for the log
        LOG.exception("Der Server konnte nicht gestartet werden")
        say("Die App konnte nicht gestartet werden. Einzelheiten stehen in der Datei server.log im Ordner .bam_app.")
        return 1


def _serve(workspace, open_browser, say, replay, offline) -> int:
    import uvicorn
    existing = running_instance()
    if existing is not None:
        _announce(f"http://127.0.0.1:{existing['port']}/enter?ticket={existing['ticket']}", open_browser, say)
        return 0

    if workspace is None:
        saved = settings.load().get("workspace")
        workspace = Path(saved) if saved else None

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))                 # the port is ours from here on: no race for it
    sock.listen(64)
    port = sock.getsockname()[1]
    config = Config(port=port, launch_key=secrets.token_urlsafe(32), server_secret=secrets.token_bytes(32), workspace=workspace,
                    replay=Path(replay) if replay is not None else None, offline=bool(offline))
    app = create_app(config)
    server = uvicorn.Server(uvicorn.Config(
        app, log_config=log_config(LOG_FILE), access_log=False, lifespan="on", ws="none", http="h11", loop="asyncio",
        proxy_headers=False, server_header=False, date_header=False))
    app.state.request_exit = lambda: setattr(server, "should_exit", True)
    finished = threading.Event()

    def announce_when_started():
        """The state file and the browser only once the server really serves: a failed start must not leave a state file
        that a second start would take for a running server, nor a browser window on a dead address."""
        while not finished.is_set() and not getattr(server, "started", False):
            finished.wait(0.05)
        if getattr(server, "started", False):
            write_state(port, config.launch_key)
            _announce(f"http://127.0.0.1:{port}/enter?ticket={app.state.gate.new_ticket()}", open_browser, say)

    announcer = threading.Thread(target=announce_when_started, daemon=True)
    announcer.start()
    try:
        server.run(sockets=[sock])
    finally:
        finished.set()
        announcer.join(timeout=10)
        remove_state()
        sock.close()
    if not getattr(server, "started", False):
        LOG.error("Der Server (uvicorn) hat nicht gestartet; Einzelheiten stehen davor im Protokoll.")
        say("Die App konnte nicht gestartet werden. Einzelheiten stehen in der Datei server.log im Ordner .bam_app.")
        return 1
    return 0
