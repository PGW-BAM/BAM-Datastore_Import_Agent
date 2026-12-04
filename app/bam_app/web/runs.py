"""The manager of the worker processes: starts one per opened project, reads what it says, hands answers to it, ends it.

No web framework here. The server asks view() for a frozen snapshot, answer() for a checked write, and subscribes to
get a small {"type": "changed"} whenever something changed (it then calls view() itself).

An answer belongs to the message it was given for: every stop and every confirm of a worker carries a "seq", the view
exposes the seq of the message that is open, and answer() refuses (writes nothing) when its seq is not that one.

What the worker prints to stderr is read and thrown away. For an end the worker did not announce (a crash) only the kind
of the problem is shown: the name of the exception class of the last line, never the raw text (it might hold a path or a
secret); the last 50 lines are kept in memory for that and for nothing else.

Times: a worker whose input is closed ends itself within 5 seconds (worker.GRACE_SECONDS); this manager waits 8 seconds
(WAIT_SECONDS) before it ends the process tree, so that it never kills a worker that is still letting go of its lock.
Whatever way a worker ends, its project lock is removed afterwards when (and only when) it names that worker's pid on
this machine.
"""

from __future__ import annotations

import copy
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from ..providers import registry
from ..providers.base import _stop_tree, close_job, kill_with_me
from ..workspace import Workspace

MAX_LINE = 1024 * 1024          # bytes of one line, in both directions (the worker has the same limit)
SAYS, EVENTS, STDERR_LINES = 200, 50, 50
SAY_CHARS = 2_000               # a say or event text is cut here in the view
TEXT_CHARS = 20_000             # the text of a stop or confirm is cut here in the view
LOCK_TIME_SLACK = 2            # seconds: the resolution of file times on some file systems
SEQ_GAP = 10_000                # two consecutive workers of a project start their numbers at least this far apart
WAIT_SECONDS = 8                # a worker whose input is closed gets this long to end properly (its own limit is 5)
LIMITS = {"answer": 20_000, "text": 50_000, "note": 5_000, "link": 2_000, "secret": 4_096, "plan": 1_000, "all": 200_000}
KINDS = ("fragen", "freigabe", "vorprojekt", "openbis", "senden", "admin", "fehler", "fertig")
ANSWERABLE = ("fragen", "freigabe", "vorprojekt", "openbis", "senden")
CLASS = re.compile(r"^([A-Za-z_][\w.]*(?:Error|Exception|Interrupt|Exit|Warning))\b")
STALE = "Diese Antwort gehört zu einem früheren Stand. Bitte die Seite neu laden."


class _Bad(Exception):
    """A message of the worker that does not have the agreed shape."""


def _utf8(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")      # a lone surrogate becomes "?"


def _scrub(value):
    """A copy of parsed JSON with every string writable as UTF-8."""
    if isinstance(value, str):
        return _utf8(value)
    if isinstance(value, dict):
        return {_utf8(str(k)): _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _optional(m: dict, key: str) -> str | None:
    value = m.get(key)
    return _utf8(value) if isinstance(value, str) else None


def _shape_stop(m: dict) -> dict:
    """The stop message in the one shape a template may rely on. `data` holds text written by an AI model."""
    if m.get("kind") not in KINDS or type(m.get("seq")) is not int:
        raise _Bad
    text = m.get("text")
    data = m.get("data")
    return {"type": "stop", "seq": m["seq"], "kind": m["kind"], "text": _utf8(text)[:TEXT_CHARS] if isinstance(text, str) else "",
            "gate": _optional(m, "gate"), "page": _optional(m, "page"), "embedded_page": _optional(m, "embedded_page"),
            "data": _scrub(data) if isinstance(data, dict) else {}, "error": _optional(m, "error")}


def _shape_confirm(m: dict) -> dict:
    if not isinstance(m.get("id"), str) or type(m.get("seq")) is not int:
        raise _Bad
    text = m.get("text")
    return {"type": "confirm", "seq": m["seq"], "id": _utf8(m["id"]),
            "text": _utf8(text)[:TEXT_CHARS] if isinstance(text, str) else ""}


@dataclass(frozen=True)
class RunView:
    """A snapshot of one run, safe to hand to a template. status: starting | working | waiting | ended.

    stop and confirm are deep copies of the shape {"type", "seq", "kind", "text", "gate", "page", "embedded_page", "data",
    "error"} and {"type", "seq", "id", "text"}: kind is one of KINDS, text a str of at most 20 000 characters, gate / page /
    embedded_page / error a str or None, seq an int, data a dict. data holds text written by an AI model: a template reads
    it as data["key"] only, never as an attribute and never as markup. seq is the seq of the message that is open (a stop
    or confirm that waits for an answer), else None; pass it to Runs.answer."""
    status: str
    stop: dict | None           # the last stop message (open while seq is not None; after the end the last one)
    confirm: dict | None        # the open yes/no question
    says: tuple[str, ...]       # the last 200 texts
    events: tuple[str, ...]     # the last 50 provider events
    code: int | None            # of the end: 0 done, 1 error or refused, 2 not possible, 3 busy, 130 cancelled, 70 defect
    text: str                   # of the end
    started: float              # seconds since the epoch
    seq: int | None = None


class _Run:
    def __init__(self, project: str, proc: subprocess.Popen, job):
        self.project, self.proc, self.job = project, proc, job
        self.status, self.stop, self.confirm, self.open, self.open_seq = "starting", None, None, False, None
        self.says, self.events, self.stderr = deque(maxlen=SAYS), deque(maxlen=EVENTS), deque(maxlen=STDERR_LINES)
        self.code, self.text, self.started = None, "", time.time()
        self.cancelled, self.failure, self.announced = False, "", False
        self.threads: list[threading.Thread] = []
        self.write_lock = threading.Lock()

    def snapshot(self) -> tuple:
        """Cheap, for use under the manager's lock: the open messages are never changed in place (they are replaced), so the
        references stay valid and are copied by the caller outside the lock."""
        return (self.status, self.stop, self.confirm, tuple(self.says), tuple(self.events), self.code, self.text, self.started,
                self.open_seq if self.open else None)


def venv_direct(python: str, env: dict) -> tuple[str, dict]:
    """On Windows, Scripts/python.exe of a venv is only a launcher that starts the base Python as a second process: the
    worker's pid (in its lock file) would then never be the pid of the process the server holds, so a killed or crashed
    worker left its project locked. Start the base Python directly and hand it the venv through __PYVENV_LAUNCHER__,
    as multiprocessing does. Anything else (other systems, no venv, another Python) stays as it is."""
    base = getattr(sys, "_base_executable", "")
    if (os.name == "nt" and python == sys.executable and sys.prefix != sys.base_prefix and base
            and os.path.normcase(base) != os.path.normcase(python) and os.path.isfile(base)):
        return base, {**env, "__PYVENV_LAUNCHER__": python}
    return python, env


class Runs:
    def __init__(self, workspace: Path, python: str = sys.executable, replay: Path | None = None, offline: bool = False):
        self.workspace, self.python, self.replay, self.offline = Path(workspace), python, replay, offline
        self._lock = threading.RLock()
        self._runs: dict[str, _Run] = {}
        self._first_seqs: dict[str, int] = {}
        self.random_seq = lambda: secrets.randbelow(2**31) + 1       # replaced by tests
        self._subs: dict[str, list[queue.Queue]] = {}

    # ---------------------------------------------------------------- starting

    def start(self, project: str, provider: str | None = None) -> None:
        """Start the worker of a project. Nothing happens when one is alive. A project the workspace does not have, or a
        provider that is not one of registry.IDS: ValueError with a German sentence. So is a start while a cancel of that
        project is still finishing ("Der vorige Lauf wird noch beendet ..."): try again in a moment. Every worker counts its
        message numbers (seq) from another random start (--first-seq), so a page of an earlier run is never answered."""
        if provider is not None and provider not in registry.IDS:
            raise ValueError(f"Unbekannter KI-Anbieter. Möglich: {', '.join(registry.IDS)}")
        with self._lock:
            if project not in Workspace(self.workspace).project_names():
                raise ValueError(f"Das Projekt „{project}“ gibt es in diesem Arbeitsordner nicht.")
            run = self._runs.get(project)
            if run is not None and run.status != "ended":
                if run.cancelled:
                    raise ValueError("Der vorige Lauf wird noch beendet. Bitte gleich noch einmal versuchen.")
                return
            first_seq = self._draw_first_seq(project)
            args = ["-X", "utf8", "-m", "bam_app.web.worker", "--workspace", str(self.workspace)]
            if provider:
                args += ["--provider", provider]
            if self.replay is not None:
                args += ["--replay", str(self.replay)]
            if self.offline:
                args.append("--offline")
            args += ["--first-seq", str(first_seq), "--", project]
            # the server's environment without openBIS and pybis: a web sign-in is what the person typed, never a token of the server
            env = {k: v for k, v in os.environ.items() if "OPENBIS" not in k.upper() and "PYBIS" not in k.upper()}
            python, env = venv_direct(self.python, env)
            args = [python, *args]
            extra = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True})
            began = time.time()
            proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, **extra)
            run = _Run(project, proc, kill_with_me(proc))      # the worker and all it starts end when the server ends
            run.started = began                 # before the process existed: a lock file of it is never older than this
            self._runs[project] = run
            for target in (self._read_stdout, self._read_stderr):
                t = threading.Thread(target=target, args=(run,), daemon=True, name=f"run-{project}-{target.__name__}")
                run.threads.append(t)
                t.start()
        self._notify(project)

    def _draw_first_seq(self, project: str) -> int:
        """The number the next worker of a project counts from: random, and never near the start of the previous worker of
        the project, so that an old page cannot answer a message of a restarted run."""
        previous = self._first_seqs.get(project)
        for _ in range(100):
            number = self.random_seq()
            if previous is None or abs(number - previous) >= SEQ_GAP:
                break
        else:
            number = (previous or 0) + SEQ_GAP
        self._first_seqs[project] = number
        return number

    # ---------------------------------------------------------------- reading

    def _read_stderr(self, run: _Run) -> None:
        try:
            for raw in iter(run.proc.stderr.readline, b""):
                run.stderr.append(raw.decode("utf-8", errors="replace").rstrip())      # dropped: only the class is ever shown
        except Exception:  # noqa: BLE001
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
                except Exception:  # noqa: BLE001 - not JSON, not UTF-8, nested too deep (RecursionError), out of memory
                    message = None
                if not isinstance(message, dict):
                    self._fail(run, "Der Arbeitsprozess hat etwas Unverständliches gemeldet und wurde beendet.")
                    break
                try:
                    self._handle(run, message)
                except _Bad:
                    self._fail(run, "Der Arbeitsprozess hat eine Meldung in unbekannter Form geschickt und wurde beendet.")
                    break
                except Exception:  # noqa: BLE001
                    self._fail(run, "Beim Lesen der Meldungen des Arbeitsprozesses ist ein Fehler aufgetreten; er wurde beendet.")
                    break
        except Exception:  # noqa: BLE001
            self._fail(run, "Beim Lesen der Meldungen des Arbeitsprozesses ist ein Fehler aufgetreten; er wurde beendet.")
        finally:
            self._finish(run)

    def _finish(self, run: _Run) -> None:
        """Whatever happened to the reader: the process is gone, the run is "ended", the lock is free, the job is closed and
        the subscribers know. Every step is guarded, so that none can keep the next from happening."""
        try:
            try:
                run.proc.wait(timeout=WAIT_SECONDS + 5)
            except subprocess.TimeoutExpired:
                _stop_tree(run.proc)
            for t in run.threads:
                if t is not threading.current_thread():
                    t.join(timeout=2)           # the rest of stderr is read before the end is told
        except Exception:  # noqa: BLE001
            pass
        try:
            with self._lock:
                if not run.announced:
                    try:
                        run.text = run.failure or ("Abgebrochen." if run.cancelled else self._crash_text(run))
                    except Exception:  # noqa: BLE001
                        run.text = "Der Arbeitsprozess hat sich unerwartet beendet."
                    run.code = 130 if run.cancelled and not run.failure else 70
                run.open, run.open_seq, run.confirm = False, None, None
        except Exception:  # noqa: BLE001
            pass
        try:
            self._remove_lock(run)               # first the lock and the job, then "ended": a page that reacts to "ended"
        except Exception:  # noqa: BLE001        # with start() never meets the lock of the dead worker
            pass
        try:
            self._close_job(run)
        except Exception:  # noqa: BLE001
            pass
        try:
            with self._lock:
                run.status = "ended"
        except Exception:  # noqa: BLE001
            pass
        try:
            self._notify(run.project)
        except Exception:  # noqa: BLE001
            pass

    def _remove_lock(self, run: _Run) -> None:
        """The worker is gone: a lock that still names it (pid and this machine) is left over, and only such a lock is removed."""
        ws = Workspace(self.workspace)
        who = ws.locked_by(run.project)
        if isinstance(who, dict) and who.get("pid") == run.proc.pid and who.get("host") == socket.gethostname():
            ws.clear_lock(run.project)
            return
        mtime = ws.unreadable_lock_mtime(run.project)       # a start cut off while the file was written: empty or unreadable
        if mtime is not None and mtime >= run.started - LOCK_TIME_SLACK:       # not older than the worker: only it can have made it
            ws.clear_lock(run.project)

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
        text = _utf8(text)[:SAY_CHARS] if isinstance(text, str) else ""
        with self._lock:
            if kind == "say":
                run.says.append(text)
            elif kind == "event":
                run.events.append(text)
            elif kind == "working":
                run.status, run.stop, run.confirm, run.open, run.open_seq = "working", None, None, False, None
            elif kind == "confirm":
                shaped = _shape_confirm(m)
                run.confirm, run.stop, run.open, run.open_seq, run.status = shaped, None, True, shaped["seq"], "waiting"
            elif kind == "stop":
                shaped = _shape_stop(m)
                run.stop, run.confirm = shaped, None
                if shaped["kind"] in ANSWERABLE:
                    run.status, run.open, run.open_seq = "waiting", True, shaped["seq"]
            elif kind == "end":
                run.announced = True
                run.code = m.get("code") if isinstance(m.get("code"), int) and not isinstance(m.get("code"), bool) else 70
                run.text = _utf8(m["text"])[:TEXT_CHARS] if isinstance(m.get("text"), str) else ""
                run.confirm, run.open, run.open_seq = None, False, None      # "ended" when the process is gone: the lock is free then
            elif kind != "hello":
                return
            if run.status == "starting" and kind != "end":
                run.status = "working"
        self._notify(run.project)

    # ---------------------------------------------------------------- the view and the notices

    def view(self, project: str) -> RunView | None:
        with self._lock:
            run = self._runs.get(project)
            snap = run.snapshot() if run else None
        if snap is None:
            return None
        status, stop, confirm, says, events, code, text, started, seq = snap
        return RunView(status, copy.deepcopy(stop), copy.deepcopy(confirm), says, events, code, text, started, seq)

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

    def answer(self, project: str, payload: dict, seq: int | None = None) -> str:
        """Check the shape of an answer and write it to the worker. "" when it was written, else a German sentence why not.

        seq is required: the seq of the stop or confirm the person was shown (RunView.seq); anything else is refused, so an
        old tab or a double click can never answer a newer question. A confirm is answered {"ok": bool, "id": the confirm's id};
        the confirmation of an openBIS plan {"confirm": true, "plan": the plan of the stop} or {"confirm": false}.
        A token or password goes to the pipe and nowhere else: not into the view, a log or a message."""
        try:
            with self._lock:
                if project not in Workspace(self.workspace).project_names():
                    return f"Das Projekt „{project}“ gibt es in diesem Arbeitsordner nicht."
                run = self._runs.get(project)
                if run is None or run.status == "ended" or not run.open:
                    return "Im Moment wird keine Antwort erwartet."
                if type(seq) is not int or seq != run.open_seq:
                    return STALE
                if not isinstance(payload, dict):
                    return "Die Antwort hat nicht die erwartete Form."
                if run.confirm is not None:
                    message = self._confirm_message(run, payload)
                else:
                    message = self._answer_message(run.stop or {}, payload)
                if isinstance(message, str):
                    return message
                message["seq"] = seq
                try:
                    line = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
                except (UnicodeEncodeError, ValueError):
                    return "Die Antwort enthält Zeichen, die nicht übertragen werden können."
                if len(line) > MAX_LINE:
                    return "Die Antwort ist zu lang, um sie zu übertragen."
                run.stop, run.confirm, run.open, run.open_seq, run.status = None, None, False, None, "working"
                write_lock, proc = run.write_lock, run.proc
            try:
                with write_lock:                  # outside the manager's lock: a worker that does not read must not block everyone
                    proc.stdin.write(line)
                    proc.stdin.flush()
            except (OSError, ValueError):
                return "Der Arbeitsprozess läuft nicht mehr."
            self._notify(project)
            return ""
        except Exception:  # noqa: BLE001 - never with the payload in the text
            return "Die Antwort konnte nicht verarbeitet werden."

    @staticmethod
    def _confirm_message(run: _Run, payload: dict) -> dict | str:
        if set(payload) - {"ok", "id"} or not isinstance(payload.get("ok"), bool):
            return "Bitte mit Ja oder Nein antworten."
        if payload.get("id") != run.confirm["id"]:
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
            if keys - {"ende"} != {"answers"} or not isinstance(given, dict) or set(given) - ids:
                return wrong
            if payload.get("ende", True) is not True:      # "ende" is only ever sent as true: the person ends the interview
                return wrong
            total = 0
            for text in given.values():
                if (problem := self._string(text, LIMITS["answer"], "Antwort", required=False)):
                    return problem
                total += len(text)
            if total > LIMITS["all"]:
                return "Die Antworten sind zusammen zu lang."
            return {"type": "answer", "answers": given, **({"ende": True} if "ende" in payload else {})}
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
            if keys == {"ohne_issue"} and payload["ohne_issue"] is True:
                return {"type": "answer", "ohne_issue": True}
            if keys != {"link"}:
                return wrong
            return self._string(payload["link"], LIMITS["link"], "Link") or {"type": "answer", "link": payload["link"]}
        if kind == "openbis":
            data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
            if data.get("confirm"):
                if not keys <= {"confirm", "plan"} or not isinstance(payload.get("confirm"), bool):
                    return "Bitte mit Ja oder Nein antworten."
                if payload["confirm"] and (problem := self._string(payload.get("plan"), LIMITS["plan"], "Plan")):
                    return problem
                if "plan" in payload and (problem := self._string(payload["plan"], LIMITS["plan"], "Plan", required=False)):
                    return problem
                return {"type": "answer", **payload}
            if keys not in ({"token"}, {"user", "password"}):
                return "Bitte ein Token oder Benutzername und Passwort angeben."
            for key, value in payload.items():
                if (problem := self._string(value, LIMITS["secret"], "Anmeldung")):
                    return problem
            return {"type": "answer", **payload}
        return "Im Moment wird keine Antwort erwartet."

    # ---------------------------------------------------------------- ending

    def cancel(self, project: str, wait: bool = False) -> None:
        """Close the worker's input (it lets the project lock go and ends with 130), wait up to 8 seconds, then end the tree.
        By default this returns at once and finishes in a background thread (the view goes on to "ended"); wait=True
        returns when it is over."""
        with self._lock:
            run = self._runs.get(project)
            if run is not None and run.status != "ended":
                run.cancelled = True            # at once: a start() right after this must find a run that is being ended
        if run is None:
            return
        if wait:
            self._end([run])
        else:
            threading.Thread(target=self._end, args=([run],), daemon=True, name=f"cancel-{project}").start()

    def stop_all(self) -> None:
        """End every worker and wait for it."""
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
            except Exception:  # noqa: BLE001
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
            for t in run.threads:
                t.join(timeout=5)
            try:
                self._remove_lock(run)               # a worker that was killed could not let it go itself
            except Exception:  # noqa: BLE001
                pass
            self._close_job(run)

    def _close_job(self, run: _Run) -> None:
        """Once only: a handle that is closed twice may be a different one by then."""
        with self._lock:
            job, run.job = run.job, None
        close_job(job)
