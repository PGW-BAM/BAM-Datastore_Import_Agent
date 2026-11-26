"""The manager of the worker processes: starts one per opened project, reads what it says, hands answers to it, ends it.

No web framework here. The server asks view() for a frozen snapshot, answer() for a checked write, and subscribes to
get a small {"type": "changed"} whenever something changed (it then calls view() itself).

What the worker prints to stderr is read and thrown away. For an end the worker did not announce (a crash) only the kind
of the problem is shown: the name of the exception class of the last line, never the raw text (it might hold a path or a
secret); the last 50 lines are kept in memory for that and for nothing else.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from ..providers.base import _stop_tree, close_job, kill_with_me
from ..workspace import Workspace

MAX_LINE = 1024 * 1024          # bytes of one line from a worker
SAYS, EVENTS, STDERR_LINES = 200, 50, 50
SAY_CHARS = 2_000               # a text of a message is cut here in the view
WAIT_SECONDS = 5                # a worker whose input is closed gets this long to end properly
LIMITS = {"answer": 20_000, "text": 50_000, "note": 5_000, "link": 2_000, "secret": 4_096, "all": 200_000}
ANSWERABLE = ("fragen", "freigabe", "vorprojekt", "openbis", "senden")
CLASS = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit|Warning))\b")


@dataclass(frozen=True)
class RunView:
    """A snapshot of one run, safe to hand to a template. status: starting | working | waiting | ended."""
    status: str
    stop: dict | None           # the last stop message of the worker that waits for an answer (or, at the end, the last one)
    confirm: dict | None        # the open yes/no question
    says: tuple[str, ...]       # the last 200 texts
    events: tuple[str, ...]     # the last 50 provider events
    code: int | None            # of the end: 0 done, 1 error or refused, 2 not possible, 3 busy, 130 cancelled, 70 defect
    text: str                   # of the end
    started: float              # seconds since the epoch


class _Run:
    def __init__(self, project: str, proc: subprocess.Popen, job):
        self.project, self.proc, self.job = project, proc, job
        self.status, self.stop, self.confirm, self.open = "starting", None, None, False
        self.says, self.events, self.stderr = deque(maxlen=SAYS), deque(maxlen=EVENTS), deque(maxlen=STDERR_LINES)
        self.code, self.text, self.started = None, "", time.time()
        self.cancelled, self.failure, self.announced = False, "", False
        self.threads: list[threading.Thread] = []

    def view(self) -> RunView:
        return RunView(self.status, self.stop, self.confirm, tuple(self.says), tuple(self.events), self.code, self.text,
                       self.started)


class Runs:
    def __init__(self, workspace: Path, python: str = sys.executable, replay: Path | None = None, offline: bool = False):
        self.workspace, self.python, self.replay, self.offline = Path(workspace), python, replay, offline
        self._lock = threading.RLock()
        self._runs: dict[str, _Run] = {}
        self._subs: dict[str, list[queue.Queue]] = {}

    # ---------------------------------------------------------------- starting

    def start(self, project: str, provider: str | None = None) -> None:
        """Start the worker of a project. Nothing happens when one is alive. A project the workspace does not have: ValueError."""
        with self._lock:
            if project not in Workspace(self.workspace).project_names():
                raise ValueError(f"Das Projekt „{project}“ gibt es in diesem Arbeitsordner nicht.")
            run = self._runs.get(project)
            if run is not None and run.status != "ended":
                return
            args = [self.python, "-X", "utf8", "-m", "bam_app.web.worker", "--workspace", str(self.workspace)]
            if provider:
                args += ["--provider", provider]
            if self.replay is not None:
                args += ["--replay", str(self.replay)]
            if self.offline:
                args.append("--offline")
            args.append(project)
            extra = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True})
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    env=dict(os.environ), **extra)
            run = _Run(project, proc, kill_with_me(proc))      # the worker and all it starts end when the server ends
            self._runs[project] = run
            for target in (self._read_stdout, self._read_stderr):
                t = threading.Thread(target=target, args=(run,), daemon=True, name=f"run-{project}-{target.__name__}")
                run.threads.append(t)
                t.start()
        self._notify(project)

    # ---------------------------------------------------------------- reading

    def _read_stderr(self, run: _Run) -> None:
        try:
            for raw in iter(run.proc.stderr.readline, b""):
                run.stderr.append(raw.decode("utf-8", errors="replace").rstrip())      # dropped: only the class is ever shown
        except (OSError, ValueError):
            pass

    def _read_stdout(self, run: _Run) -> None:
        try:
            while True:
                raw = run.proc.stdout.readline(MAX_LINE + 1)
                if not raw:
                    break
                if len(raw) > MAX_LINE:
                    self._fail(run, "Der Arbeitsprozess hat eine zu große Meldung geschickt und wurde beendet.")
                    break
                try:
                    message = json.loads(raw.decode("utf-8"))
                except ValueError:
                    message = None
                if not isinstance(message, dict):
                    self._fail(run, "Der Arbeitsprozess hat etwas Unverständliches gemeldet und wurde beendet.")
                    break
                self._handle(run, message)
        except (OSError, ValueError):
            pass
        run.proc.wait()
        for t in run.threads:
            if t is not threading.current_thread():
                t.join(timeout=2)           # the rest of stderr is read before the end is told
        with self._lock:
            if not run.announced:
                run.code = 130 if run.cancelled else 70
                run.text = run.failure or ("Abgebrochen." if run.cancelled else self._crash_text(run))
            run.status, run.open, run.confirm = "ended", False, None
        self._close_job(run)
        self._notify(run.project)

    def _crash_text(self, run: _Run) -> str:
        last = next((ln for ln in reversed(run.stderr) if ln.strip()), "")
        found = CLASS.match(last.strip())
        kind = f" ({found.group(1)})" if found else ""
        return f"Der Arbeitsprozess hat sich unerwartet beendet{kind}. Der Stand des Projekts ist gespeichert."

    def _fail(self, run: _Run, text: str) -> None:
        with self._lock:
            run.failure = text
        _stop_tree(run.proc)

    def _handle(self, run: _Run, m: dict) -> None:
        kind = m.get("type")
        text = m.get("text")
        text = text[:SAY_CHARS] if isinstance(text, str) else ""
        with self._lock:
            if kind == "say":
                run.says.append(text)
            elif kind == "event":
                run.events.append(text)
            elif kind == "working":
                run.status, run.stop, run.confirm, run.open = "working", None, None, False
            elif kind == "confirm" and isinstance(m.get("id"), str):
                run.confirm, run.stop, run.open, run.status = {"id": m["id"], "text": text}, None, True, "waiting"
            elif kind == "stop":
                run.stop, run.confirm = m, None
                if m.get("kind") in ANSWERABLE:
                    run.status, run.open = "waiting", True
            elif kind == "end":
                run.announced = True
                run.code = m.get("code") if isinstance(m.get("code"), int) and not isinstance(m.get("code"), bool) else 70
                run.text = text
                run.confirm, run.open = None, False      # the status turns "ended" when the process is gone: the lock is free then
            elif kind != "hello":
                return
            if run.status == "starting" and kind != "end":
                run.status = "working"
        self._notify(run.project)

    # ---------------------------------------------------------------- the view and the notices

    def view(self, project: str) -> RunView | None:
        with self._lock:
            run = self._runs.get(project)
            return run.view() if run else None

    def active(self) -> bool:
        with self._lock:
            return any(r.status != "ended" for r in self._runs.values())

    def subscribe(self, project: str) -> "queue.Queue[dict]":
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.setdefault(project, []).append(q)
        return q

    def unsubscribe(self, project: str, q) -> None:
        with self._lock:
            subs = self._subs.get(project, [])
            if q in subs:
                subs.remove(q)

    def _notify(self, project: str) -> None:
        with self._lock:
            subs = list(self._subs.get(project, ()))
        for q in subs:
            if q.empty():                   # one unread notice is enough: the reader looks at the view itself
                q.put({"type": "changed"})

    # ---------------------------------------------------------------- answering

    def answer(self, project: str, payload: dict) -> str:
        """Check the shape of an answer and write it to the worker. "" when it was written, else a German sentence why not.
        A token or password goes to the pipe and nowhere else: not into the view, a log or a message."""
        try:
            with self._lock:
                if project not in Workspace(self.workspace).project_names():
                    return f"Das Projekt „{project}“ gibt es in diesem Arbeitsordner nicht."
                run = self._runs.get(project)
                if run is None or run.status == "ended" or not run.open:
                    return "Im Moment wird keine Antwort erwartet."
                if not isinstance(payload, dict):
                    return "Die Antwort hat nicht die erwartete Form."
                if run.confirm is not None:
                    message = self._confirm_message(run, payload)
                else:
                    message = self._answer_message(run.stop or {}, payload)
                if isinstance(message, str):
                    return message
                line = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
                try:
                    run.proc.stdin.write(line)
                    run.proc.stdin.flush()
                except (OSError, ValueError):
                    return "Der Arbeitsprozess läuft nicht mehr."
                run.stop, run.confirm, run.open, run.status = None, None, False, "working"
            self._notify(project)
            return ""
        except Exception:  # noqa: BLE001 - never with the payload in the text
            return "Die Antwort konnte nicht verarbeitet werden."

    @staticmethod
    def _confirm_message(run: _Run, payload: dict) -> dict | str:
        if set(payload) - {"ok", "id"} or "ok" not in payload or not isinstance(payload["ok"], bool):
            return "Bitte mit Ja oder Nein antworten."
        if "id" in payload and payload["id"] != run.confirm["id"]:
            return "Diese Frage ist nicht mehr offen."
        return {"type": "confirm", "id": run.confirm["id"], "ok": payload["ok"]}

    @staticmethod
    def _string(value, limit: int, what: str, required: bool = True) -> str | None:
        if not isinstance(value, str):
            return f"{what}: Die Eingabe hat nicht die erwartete Form."
        if required and not value.strip():
            return f"{what}: Bitte etwas eingeben."
        if len(value) > limit:
            return f"{what}: Die Eingabe ist zu lang (höchstens {limit} Zeichen)."
        return None

    def _answer_message(self, stop: dict, payload: dict) -> dict | str:
        kind = stop.get("kind")
        keys = set(payload)
        wrong = "Die Antwort hat nicht die erwartete Form."
        if kind == "fragen":
            data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
            ids = {q.get("id") for q in data.get("fragen", []) if isinstance(q, dict)}
            given = payload.get("answers")
            if keys != {"answers"} or not isinstance(given, dict) or set(given) - ids:
                return wrong
            total = 0
            for text in given.values():
                if (problem := self._string(text, LIMITS["answer"], "Antwort", required=False)):
                    return problem
                total += len(text)
            return {"type": "answer", "answers": given} if total <= LIMITS["all"] else "Die Antworten sind zusammen zu lang."
        if kind == "freigabe":
            if keys != {"text"}:
                return wrong
            return self._string(payload["text"], LIMITS["text"], "Freigabe oder Änderungswunsch") or {"type": "answer", "text": payload["text"]}
        if kind == "vorprojekt":
            if not keys <= {"pick", "mode", "note"} or payload.get("mode") not in ("adopt", "adapt", "new"):
                return wrong
            pick = payload.get("pick")
            if pick is not None and not isinstance(pick, str):
                return wrong
            note = payload.get("note", "")
            if (problem := self._string(note, LIMITS["note"], "Anmerkung", required=False)):
                return problem
            return {"type": "answer", "pick": pick, "mode": payload["mode"], "note": note}
        if kind == "senden":
            if keys != {"link"}:
                return wrong
            return self._string(payload["link"], LIMITS["link"], "Link") or {"type": "answer", "link": payload["link"]}
        if kind == "openbis":
            data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
            if data.get("confirm"):
                if keys != {"confirm"} or not isinstance(payload["confirm"], bool):
                    return "Bitte mit Ja oder Nein antworten."
                return {"type": "answer", "confirm": payload["confirm"]}
            if keys not in ({"token"}, {"user", "password"}):
                return "Bitte ein Token oder Benutzername und Passwort angeben."
            for key, value in payload.items():
                if (problem := self._string(value, LIMITS["secret"], "Anmeldung")):
                    return problem
            return {"type": "answer", **payload}
        return "Im Moment wird keine Antwort erwartet."

    # ---------------------------------------------------------------- ending

    def cancel(self, project: str) -> None:
        """Close the worker's input (it lets the project lock go and ends with 130), wait up to 5 seconds, then end the tree."""
        with self._lock:
            run = self._runs.get(project)
        if run is not None:
            self._end([run])

    def stop_all(self) -> None:
        with self._lock:
            runs = list(self._runs.values())
        self._end(runs)

    def _end(self, runs: list[_Run]) -> None:
        alive = []
        for run in runs:
            with self._lock:
                if run.status == "ended":
                    continue
                run.cancelled = True
            try:
                run.proc.stdin.close()
            except (OSError, ValueError):
                pass
            alive.append(run)
        deadline = time.monotonic() + WAIT_SECONDS
        for run in alive:
            try:
                run.proc.wait(max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                pass
        for run in alive:
            if run.proc.poll() is None:
                _stop_tree(run.proc)
            self._close_job(run)
            for t in run.threads:
                t.join(timeout=5)

    def _close_job(self, run: _Run) -> None:
        """Once only: a handle that is closed twice may be a different one by then."""
        with self._lock:
            job, run.job = run.job, None
        close_job(job)
