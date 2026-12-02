"""Short jobs of the server in a child process: probing the AI providers, asking an endpoint for its models, the trial
run, the folder dialog. The server itself never does provider work (it would change its own environment for a moment
and could wait for minutes).

    jobs = Jobs()                       # on app.state.jobs
    job_id = jobs.start("models", "api_openai")
    jobs.get(job_id)                    # Job: status "running" or "done", result (a dict) when done

A child is `python -X utf8 -m <module> <action> [<provider id>]`: no console window, stdin from the null device, a time
limit per action after which the whole process tree ends. It prints one JSON object. Its arguments are an action and
a provider id only: no key or other secret is ever on a command line (the child reads settings and key store itself).
At most one job per action runs at a time; a result is kept for KEEP seconds. A page polls GET /auftrag/<id>.

Tests hand in a runner (argv, timeout) -> Outcome and a background function; no test starts a real child.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import APIRouter, HTTPException, Request
from starlette.responses import JSONResponse

from ..providers import base

KEEP = 600.0                     # seconds a finished job's result is kept
MAX_OUTPUT = 1024 * 1024         # bytes of the child's answer that are read
PROVIDER_IDS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai")
# action: (module, time limit in seconds, does it take a provider id)
ACTIONS = {
    "probe_all": ("bam_app.web.probe", 60.0, False),
    "models": ("bam_app.web.probe", 30.0, True),
    "try": ("bam_app.web.probe", 240.0, True),
    "pick_folder": ("bam_app.web.pick_folder", 300.0, False),
}
PACKAGE_ROOT = Path(__file__).resolve().parents[2]       # the folder that holds bam_app: the child's working folder


@dataclass
class Outcome:
    code: int | None
    stdout: str = ""
    timed_out: bool = False


@dataclass
class Job:
    id: str
    action: str
    args: tuple[str, ...]
    started: float
    status: str = "running"          # running | done
    result: dict = field(default_factory=dict)
    ended: float | None = None

    def elapsed(self, now: float) -> int:
        return max(0, int((self.ended if self.ended is not None else now) - self.started))


class Busy(Exception):
    """A job of this action is already running with other arguments."""


def python_for_children() -> str:
    """The Python of the server; for pythonw.exe the python.exe beside it (the child gets no window either way)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.is_file():
            return str(console)
    return str(exe)


class ProcessRunner:
    """Starts the child and waits for it. The parts that touch the system can be replaced (tests)."""

    def __init__(self, popen=subprocess.Popen, stop_tree=base._stop_tree, clock=time.monotonic, poll: float = 0.2):
        self.popen, self.stop_tree, self.clock, self.poll = popen, stop_tree, clock, poll

    def __call__(self, argv: list[str], timeout: float) -> Outcome:
        try:
            tmp = Path(tempfile.mkdtemp(prefix="bam_job_"))
        except OSError:
            return Outcome(None)
        proc = job = None
        try:
            out_path = tmp / "stdout.txt"
            extra = ({"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
                     if os.name == "nt" else {"start_new_session": True})
            with open(out_path, "wb") as out, open(tmp / "stderr.txt", "wb") as err:
                try:
                    proc = self.popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, cwd=str(PACKAGE_ROOT),
                                      env=dict(os.environ), **extra)
                except (OSError, ValueError):
                    return Outcome(None)
                job = base.kill_with_me(proc)
                deadline = self.clock() + timeout
                while proc.poll() is None:
                    if self.clock() >= deadline:
                        self.stop_tree(proc)
                        return Outcome(None, timed_out=True)
                    time.sleep(self.poll)
            with open(out_path, "rb") as f:
                text = f.read(MAX_OUTPUT).decode("utf-8", errors="replace")
            return Outcome(proc.returncode, text)
        except Exception:              # noqa: BLE001 - a job never breaks the server
            if proc is not None:
                self.stop_tree(proc)
            return Outcome(None)
        finally:
            base.close_job(job)
            base.remove_tree(tmp)


def _thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, daemon=True).start()


def parse(outcome: Outcome) -> dict:
    """The child's answer as a dict with at least "ok"; a German sentence in "sentence" when something went wrong."""
    if outcome.timed_out:
        return {"ok": False, "sentence": "Die Prüfung hat zu lange gedauert und wurde beendet. Bitte versuchen Sie es noch einmal."}
    try:
        data = json.loads(outcome.stdout.strip() or "null")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return {"ok": False, "sentence": "Die Prüfung ließ sich nicht durchführen. Die Einzelheiten stehen in der "
                                         "Protokolldatei der App."}
    data.setdefault("ok", False)
    return data


class Jobs:
    def __init__(self, runner: Callable[[list[str], float], Outcome] | None = None, clock: Callable[[], float] = time.monotonic,
                 background: Callable[[Callable[[], None]], None] = _thread, python: str | None = None, keep: float = KEEP,
                 on_done: Callable[[Job], None] | None = None):
        self.runner = runner or ProcessRunner()
        self.clock, self.background, self.keep, self.on_done = clock, background, keep, on_done
        self.python = python or python_for_children()
        self._lock = threading.Lock()
        self._jobs: dict[str, Job] = {}

    def argv(self, action: str, args: tuple[str, ...]) -> list[str]:
        module = ACTIONS[action][0]
        return [self.python, "-X", "utf8", "-m", module, *([action] if module.endswith(".probe") else []), *args]

    def _expire(self) -> None:
        now = self.clock()
        for key in [k for k, j in self._jobs.items() if j.status == "done" and now - (j.ended or now) > self.keep]:
            del self._jobs[key]

    def start(self, action: str, *args: str) -> str:
        """Start a job and return its id. A job of the same action that still runs is returned instead (same arguments)
        or refused with Busy (other arguments). ValueError for an unknown action or provider id."""
        if action not in ACTIONS:
            raise ValueError(action)
        takes_provider = ACTIONS[action][2]
        if takes_provider and (len(args) != 1 or args[0] not in PROVIDER_IDS):
            raise ValueError(action)
        if action == "pick_folder" and (len(args) > 1 or any(not isinstance(a, str) or "\x00" in a for a in args)):
            raise ValueError(action)
        if action == "probe_all" and args:
            raise ValueError(action)
        with self._lock:
            self._expire()
            for job in self._jobs.values():
                if job.action == action and job.status == "running":
                    if job.args == tuple(args):
                        return job.id
                    raise Busy(action)
            job = Job(secrets.token_urlsafe(12), action, tuple(args), self.clock())
            self._jobs[job.id] = job
        argv, limit = self.argv(action, tuple(args)), ACTIONS[action][1]

        def work():
            try:
                result = parse(self.runner(argv, limit))
            except Exception:          # noqa: BLE001
                result = {"ok": False, "sentence": "Die Prüfung ließ sich nicht starten."}
            with self._lock:
                job.result, job.status, job.ended = result, "done", self.clock()
            if self.on_done is not None:
                try:
                    self.on_done(job)
                except Exception:      # noqa: BLE001
                    pass
        self.background(work)
        return job.id

    def get(self, job_id: str | None) -> Job | None:
        with self._lock:
            self._expire()
            return self._jobs.get(job_id) if isinstance(job_id, str) else None

    def latest(self, action: str, *args: str) -> Job | None:
        """The newest job of this action (and these arguments, if given) that is still kept."""
        with self._lock:
            self._expire()
            found = [j for j in self._jobs.values() if j.action == action and (not args or j.args == tuple(args))]
        return max(found, key=lambda j: j.started) if found else None

    def forget(self, action: str) -> None:
        """Drop the finished results of an action (they are out of date, e.g. after the settings changed)."""
        with self._lock:
            for key in [k for k, j in self._jobs.items() if j.action == action and j.status == "done"]:
                del self._jobs[key]

    def running(self) -> bool:
        with self._lock:
            return any(j.status == "running" for j in self._jobs.values())


router = APIRouter()


@router.get("/auftrag/{job_id}")
def job_state(job_id: str, request: Request):
    jobs: Jobs = request.app.state.jobs
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404)
    body = {"status": job.status, "elapsed": job.elapsed(jobs.clock())}
    if job.status == "done":
        body["result"] = job.result
    return JSONResponse(body)
