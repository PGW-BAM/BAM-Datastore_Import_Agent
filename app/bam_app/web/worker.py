"""The worker process of the web interface: it holds the project lock and drives the workflow like the console does,
and talks to the server in JSON lines (UTF-8, one object per line) over its real stdin and stdout.

    python -X utf8 -m bam_app.web.worker --workspace DIR [--provider ID] [--replay DIR] [--offline] NAME

Worker -> server (every text of it passes through openbis.clean once a session exists):
    {"type": "hello", "project", "pid"}
    {"type": "say", "text"}                                  what the core prints, and the notes of the flow
    {"type": "confirm", "seq", "id", "text"}                 a yes/no question; id "consent" or "unlock"; the answer is
                                                             {"type": "confirm", "seq", "id", "ok": true|false}
    Every stop and every confirm carries "seq": 1, 2, 3 ... within this worker. An answer counts only with the seq of the
    message the worker waits on; any other answer (an old tab, a double click) is ignored without a word.
    The confirmation of an openBIS plan is answered {"confirm": true, "plan": stop.data["plan"]} or {"confirm": false}.
    {"type": "working"}                                      a pass of steps.advance starts
    {"type": "event", "text"}                                an event of the AI provider (at most 300 characters)
    {"type": "stop", "seq", "kind", "text", "gate", "page", "embedded_page", "data", "error"}
                                                             the answer is {"type": "answer", ...} (see ANSWERS)
    {"type": "end", "code", "text"}                          always the last message
Server -> worker: {"type": "answer", ...} and {"type": "confirm", "id", "ok"}; closing stdin cancels (code 130).
Codes: 0 done, 1 error or refused, 2 waiting for the Data Store team or not possible, 3 project busy, 130 cancelled,
70 an unexpected error of the app.
"""

from __future__ import annotations

import os

if __name__ == "__main__":     # before anything of the app is imported: no variable of openBIS or pybis stays
    for _key in [k for k in os.environ if "OPENBIS" in k.upper() or "PYBIS" in k.upper()]:
        os.environ.pop(_key, None)

import argparse
import getpass
import io
import json
import os
import queue
import sys
import threading
import traceback
from pathlib import Path
from typing import Callable

from .. import __main__ as app_main
from .. import backend, cli, i18n, openbis, standard, steps
from .. import profile as profiles
from ..providers.base import is_link
from ..providers.fake import FakeProvider, replay
from ..workspace import Workspace

TRIES = cli.TRIES            # how often a refused answer to the same stop is asked for again
EVENT_LIMIT = 300            # characters of a provider event
MAX_LINE = 1024 * 1024       # bytes of a line from the server
GRACE_SECONDS = 5            # after the input closed: the time to end properly before the process ends itself
SAY_LIMIT = 5_000            # characters of one say text
MODES = ("adopt", "adapt", "new")

# the shape of an answer, by kind of stop (the server checks the same before it writes; see runs.Runs.answer)
ANSWERS = {
    "fragen": '{"answers": {question id: text}, "ende": true (optional: the person ends the interview)}',
    "freigabe": '{"text": approval sentence or change request}',
    "vorprojekt": '{"pick": project name or null, "mode": "adopt"|"adapt"|"new", "note": text}',
    "senden": '{"link": link of the issue} or {"ohne_issue": true} (showing the app: nothing is sent)',
    "openbis": '{"token": ...} or {"user": ..., "password": ...} to sign in; {"confirm": true, "plan": ...} or '
               '{"confirm": false} to confirm',
}


class Cancelled(EOFError):
    """The server closed the input: the run ends with 130 and lets the lock go."""


class Refused(Exception):
    """An answer that cannot be used; the message is a German sentence for the person. The stop is sent again."""


def _jsonable(value):
    """A value that json can write: paths become strings, everything unknown its text."""
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    return str(value)


def _utf8(text: str) -> str:
    """A text that can be written as UTF-8: a lone surrogate (an NTFS file name may hold one) becomes "?"."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _cleaned(value, session):
    """Every string of a message without the token of the session, and writable as UTF-8."""
    if isinstance(value, str):
        return _utf8(openbis.clean(value, session))
    if isinstance(value, dict):
        return {_utf8(k) if isinstance(k, str) else k: _cleaned(v, session) for k, v in value.items()}
    if isinstance(value, list):
        return [_cleaned(v, session) for v in value]
    return value


def _text(value, limit: int, what: str, empty_ok: bool = False) -> str:
    if not isinstance(value, str):
        raise Refused(f"{what}: Die Eingabe hat nicht die erwartete Form.")
    if not empty_ok and not value.strip():
        raise Refused(f"{what}: Bitte etwas eingeben.")
    if len(value) > limit:
        raise Refused(f"{what}: Die Eingabe ist zu lang (höchstens {limit} Zeichen).")
    return value


def _only(answer: dict, *keys: str) -> None:
    if set(answer) - set(keys):
        raise Refused("Die Antwort hat nicht die erwartete Form.")


class Sequence:
    """The numbers of the messages that wait for an answer (stops and confirms), counting up from `first` (default 1) within
    one worker. The manager gives every worker another start (--first-seq), so an old page never meets a number of a new run."""

    def __init__(self, first: int = 1):
        self.last, self.lock = first - 1, threading.Lock()

    def next(self) -> int:
        with self.lock:
            self.last += 1
            return self.last


def loop(f: steps.Flow, recv: Callable[[], dict | None], send: Callable[[dict], None],
         login: Callable[..., openbis.Session] = openbis.login, seq: Sequence | None = None) -> int:
    """Drive the flow like cli.loop does, over messages. recv() returns the next message of the server, None when the input
    closed; send(message) gives one to the server. login(instance, token=…) or login(instance, user=…, password=…).
    seq numbers the stops (shared with the confirms of the preparation). An answer counts only with the "seq" of the stop
    the loop waits on; any other answer is ignored. Sends "end" last and returns its code."""
    seq = seq or Sequence()

    def put(message: dict) -> None:
        send(_cleaned(message, f.session))

    def say(text: str) -> None:
        put({"type": "say", "text": text[:SAY_LIMIT]})

    def event(text) -> None:
        put({"type": "event", "text": str(text)[:EVENT_LIMIT]})

    def put_stop(stop: steps.Stop, embedded: str | None = None, error: str | None = None) -> int:
        number = seq.next()
        message = _cleaned(_stop_message(stop, embedded, error, number), f.session)
        if len(json.dumps(message, ensure_ascii=False).encode("utf-8", "replace")) + 1 > MAX_LINE:
            raise _GiveUp(f"Die Aufgabe hat mehr Text geliefert, als die App zeigen kann (Halt „{stop.kind}“). "
                          "Bitte die Aufgabe noch einmal versuchen oder das Data-Store-Team fragen.")
        send(message)
        return number

    def get(number: int) -> dict:
        while True:
            message = recv()
            if message is None:
                raise Cancelled
            if (isinstance(message, dict) and message.get("type") == "answer" and type(message.get("seq")) is int
                    and message["seq"] == number):
                return {k: v for k, v in message.items() if k not in ("type", "seq")}

    def ask(stop: steps.Stop, handle: Callable[[dict], object], embedded: str | None = None):
        """Send the stop and wait for the answer; a refused answer is told and asked for again, at most TRIES times."""
        error = None
        for _ in range(TRIES):
            number = put_stop(stop, embedded, error)
            try:
                return handle(get(number))
            except Refused as e:
                error = str(e)
        raise _GiveUp(error or "Die Antwort wurde nicht angenommen.")

    def end(code: int, text: str) -> int:
        try:
            put({"type": "end", "code": code, "text": text})
        except (OSError, Cancelled):
            pass
        return code

    f.ctx.on_event = event
    try:
        return end(*_drive(f, put, put_stop, say, ask, login))
    except _GiveUp as e:
        return end(1, str(e))
    except (Cancelled, KeyboardInterrupt):
        return end(130, "Abgebrochen. Der Stand des Projekts ist gespeichert.")
    except Exception as e:  # noqa: BLE001 - a defect of the app: the person gets a sentence, the developers the traceback
        traceback.print_exc(file=sys.stderr)
        return end(70, f"Unerwarteter Fehler der App ({type(e).__name__}). Der Stand des Projekts ist gespeichert; "
                       "bitte melden Sie ihn.")


class _GiveUp(Exception):
    """TRIES refused answers in a row: the run ends with 1."""


def _drive(f, put, put_stop, say, ask, login) -> tuple[int, str]:
    while True:
        put({"type": "working"})
        stop = steps.advance(f)
        for note in f.notes:
            say(f"[hinweis] {note}")
        f.notes.clear()
        kind = stop.kind
        if kind == "fertig":
            put_stop(stop)
            return 0, stop.text
        if kind == "fehler":
            put_stop(stop)
            if stop.data.get("unexpected"):
                say("Das ist ein Fehler der App, nicht Ihrer Eingaben. Bitte melden Sie ihn mit dieser Meldung; "
                    "der Stand des Projekts ist gespeichert.")
            return 1, stop.text
        if kind == "admin":
            put_stop(stop)
            return 2,f"{stop.text}\nNachfrage zum Kopieren ins Issue: {stop.data.get('followup', '')}".strip()
        if kind == "fragen":
            ids = [q["id"] for q in stop.data["fragen"]]

            def handle(answer, ids=ids):
                _only(answer, "answers", "ende")
                given = answer.get("answers")
                if not isinstance(given, dict) or set(given) - set(ids):
                    raise Refused("Die Antworten gehören nicht zu den gestellten Fragen.")
                if answer.get("ende", False) not in (True, False):
                    raise Refused("Die Antwort hat nicht die erwartete Form.")
                return {i: _text(given.get(i, ""), 20_000, "Antwort", empty_ok=True) for i in ids}, answer.get("ende") is True

            answers, end = ask(stop, handle)
            try:
                steps.answer_round(f, answers, end=end)
            except steps.NotReady as e:
                return 1, str(e)
        elif kind == "freigabe":
            embedded = _embedded_page(f, stop, say)

            def handle(answer):
                _only(answer, "text")
                return _text(answer.get("text"), 50_000, "Freigabe oder Änderungswunsch")

            text = ask(stop, handle, embedded)
            try:
                failed = steps.decide(f, stop.gate, text, shown=stop.data.get("shown"))
            except steps.NotReady as e:
                return 1, str(e)
            if failed is not None:
                say(failed.text)
                return 1, failed.text
        elif kind == "vorprojekt":
            found = stop.data["precedents"]
            names = [p["project"] for p in found]

            def handle(answer):
                _only(answer, "pick", "mode", "note")
                mode = answer.get("mode")
                pick = answer.get("pick")
                if mode not in MODES:
                    raise Refused("Bitte wählen: übernehmen, mit Änderungen übernehmen oder neu entwerfen.")
                note = _text(answer.get("note", ""), 5_000, "Anmerkung", empty_ok=True).strip()
                if mode == "new":
                    return None, "new", note
                if pick not in names:
                    raise Refused("Dieses Projekt steht nicht zur Auswahl.")
                return pick, mode, note

            choice = ask(stop, handle)
            try:
                steps.choose_precedent(f, *choice)
            except ValueError as e:            # the project is no longer on offer
                return 1, str(e)
        elif kind == "senden":
            def handle(answer):
                if answer.get("ohne_issue") is True:      # showing the app: go on without sending anything
                    _only(answer, "ohne_issue")
                    steps.not_sent(f)
                    return True
                _only(answer, "link")
                link = _text(answer.get("link"), 2_000, "Link")
                try:
                    steps.sent(f, link)
                except ValueError as e:        # a typo in the link: ask again
                    raise Refused(str(e)) from None
                return True

            try:
                ask(stop, handle)
            except steps.NotReady as e:
                return 1, str(e)
        elif kind == "openbis":
            if f.session is None:
                instance = stop.data["instance"]

                def handle(answer):
                    return _sign_in(login, instance, answer)

                f.session = ask(stop, handle)
            elif stop.data.get("confirm"):
                def handle(answer):
                    _only(answer, "confirm", "plan")
                    if not isinstance(answer.get("confirm"), bool):
                        raise Refused("Bitte mit Ja oder Nein antworten.")
                    if answer["confirm"] and answer.get("plan") != stop.data.get("plan"):
                        raise Refused("Diese Bestätigung gehört zu einem anderen Plan. Bitte die Seite neu laden und den "
                                      "Plan noch einmal prüfen.")
                    return answer["confirm"]

                if not ask(stop, handle):
                    say("Abgebrochen, nichts angelegt.")
                    return 1, "Abgebrochen, nichts angelegt."
                f.confirm_apply = stop.data["plan"]      # the confirmation is for exactly this plan
            else:                              # nothing to answer and nothing to change: never go round again
                put_stop(stop)
                return 1, stop.text
        else:                                  # a kind this loop does not know: never go round without asking
            return 1, f"Unbekannter Halt „{kind}“."


def _stop_message(stop: steps.Stop, embedded: str | None = None, error: str | None = None, seq: int = 0) -> dict:
    return {"type": "stop", "seq": seq, "kind": stop.kind, "text": stop.text, "gate": stop.gate,
            "page": str(stop.page) if stop.page else None, "embedded_page": embedded,
            "data": _jsonable(stop.data), "error": error}


def _embedded_page(f: steps.Flow, stop: steps.Stop, say=lambda text: None) -> str | None:
    """The review page for the embedding page (iframe), next to the plain one. Without it the plain page still counts.
    Not written when review/, review/embedded/ or the file is a link: the project folder is a shared place."""
    view = steps.VIEW[stop.gate]
    review = f.ctx.pdir / "review"
    out = review / "embedded" / f"{view}.html"
    if any(is_link(p) for p in (review, review / "embedded", out)):
        say("Die Prüfseite für die Anzeige im Fenster wurde nicht angelegt: Ein Ordner oder eine Datei dafür im Projekt "
            "ist eine Verknüpfung. Die normale Prüfseite gilt weiterhin.")
        return None
    try:
        return str(backend.render_review(f.ctx.ws.root, f.ctx.name, view, embedded=True, out=out))
    except (backend.ToolError, OSError):
        return None


def _sign_in(login, instance: str, answer: dict) -> openbis.Session:
    """A session from the token or the user and password of an answer. Nothing of them is kept or said."""
    keys = set(answer)
    try:
        if keys == {"token"}:
            args = {"token": _text(answer["token"], 4_096, "Token").strip()}
        elif keys == {"user", "password"}:
            args = {"user": _text(answer["user"], 4_096, "Benutzername").strip(),
                    "password": _text(answer["password"], 4_096, "Passwort")}
        else:
            raise Refused("Bitte ein Token oder Benutzername und Passwort angeben.")
    finally:
        answer.clear()
    secrets = [v for v in args.values() if len(v) >= 3]
    failure = ""
    session = None
    try:
        session = login(instance, **args)
    except openbis.LoginError as e:
        failure = str(e)
    except Exception as e:  # noqa: BLE001 - only the class: its text might name a secret
        failure = f"Die Anmeldung ging nicht ({type(e).__name__}). VPN an? Adresse richtig?"
    args.clear()
    if failure or session is None:
        for secret in secrets:
            failure = failure.replace(secret, "***")
        raise Refused(failure or "Die Anmeldung wurde nicht bestätigt.")
    return session


# --------------------------------------------------------------------------------------------
# the process around the loop


class _SayOut(io.TextIOBase):
    """sys.stdout of the worker: whatever the core and the libraries print becomes "say" messages, line by line.
    While held (preparation) the lines are kept, so that a question can take them along; see release/take."""

    def __init__(self, emit: Callable[[dict], None]):
        self.emit, self.flow, self.held, self.partial = emit, None, None, ""
        self.buffer = _Bytes(self)

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    @property
    def encoding(self) -> str:                    # type: ignore[override]
        return "utf-8"

    def write(self, text) -> int:
        self.partial += text
        while "\n" in self.partial:
            line, self.partial = self.partial.split("\n", 1)
            self._line(line.rstrip("\r"))
        return len(text)

    def flush(self) -> None:
        pass

    def finish(self) -> None:
        if self.partial.strip():
            self._line(self.partial)
        self.partial = ""

    def _line(self, line: str) -> None:
        if not line.strip():
            return
        if self.held is not None:
            self.held.append(line)
        else:
            self._say(line)

    def _say(self, line: str) -> None:
        session = getattr(self.flow, "session", None)
        self.emit({"type": "say", "text": _utf8(openbis.clean(line, session))[:SAY_LIMIT]})

    def hold(self) -> None:
        self.held = []

    def take(self) -> list[str]:
        """The held lines, and the hold starts anew."""
        lines = self.held or []
        if self.held is not None:
            self.held = []
        return lines

    def release(self) -> None:
        """The held lines are said now, and nothing is held any more."""
        lines, self.held = self.held or [], None
        for line in lines:
            self._say(line)


class _Bytes:
    def __init__(self, out: _SayOut):
        self.out = out

    def write(self, data: bytes) -> int:
        self.out.write(data.decode("utf-8", errors="replace"))
        return len(data)

    def flush(self) -> None:
        pass


class _Input:
    """stdin: a thread reads the lines, so that the end of the input is noticed also while a step works. Then the step is
    interrupted (the lock is let go by the normal way out); if that takes too long the process ends itself."""

    def __init__(self, stream):
        self.stream, self.queue, self.waiting, self.done, self.closed = stream, queue.Queue(), False, False, False
        self.cancelled = False          # the input closed
        self.interrupt_ok = False       # set when the loop runs: before that, a closed input only sets `cancelled`
        threading.Thread(target=self._read, daemon=True, name="worker-input").start()

    def check(self) -> None:
        """For the preparation, at its natural points: leave (through the normal way out, which lets the lock go) when the
        input has closed. An interrupt in the middle of taking the lock would leave an empty lock file behind."""
        if self.cancelled:
            raise Cancelled

    def _read(self) -> None:
        try:
            while True:
                line = self.stream.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                try:
                    message = json.loads(line.decode("utf-8"))
                except Exception:          # noqa: BLE001 - not JSON, or nested too deep: the line is ignored
                    continue
                if isinstance(message, dict):
                    self.queue.put(message)
        except Exception:                  # noqa: BLE001 - the input is gone, whatever the reason
            pass
        busy = not self.waiting          # asked before the main thread is woken: else it is "not waiting" by then
        self.cancelled = True
        self.queue.put(None)
        if self.done:
            return
        timer = threading.Timer(GRACE_SECONDS, os._exit, args=(130,))
        timer.daemon = True
        timer.start()
        if busy and self.interrupt_ok:
            import _thread
            _thread.interrupt_main()

    def recv(self) -> dict | None:
        if self.closed:
            return None
        self.waiting = True
        try:
            message = self.queue.get()
        finally:
            self.waiting = False
        if message is None:
            self.closed = True
        return message


class _Emitter:
    def __init__(self, stream):
        self.stream, self.lock, self.ended, self.reader = stream, threading.Lock(), False, None

    def __call__(self, message: dict) -> None:
        data = json.dumps(message, ensure_ascii=False).encode("utf-8", "replace") + b"\n"
        if len(data) > MAX_LINE and isinstance(message.get("text"), str):      # a say, event or confirm that is too long
            data = json.dumps({**message, "text": message["text"][:SAY_LIMIT]}, ensure_ascii=False).encode("utf-8", "replace") + b"\n"
        if message.get("type") == "end" and self.reader is not None:
            self.reader.done = True        # the server may close the input now: that is no cancellation any more
        with self.lock:
            try:
                self.stream.write(data)
                self.stream.flush()
            except (OSError, ValueError):
                raise Cancelled from None          # the server is gone
            if message.get("type") == "end":
                self.ended = True


def _prepare_and_run(a, out: _SayOut, emit: _Emitter, reader: _Input, seq: Sequence | None = None) -> tuple[int, str]:
    seq = seq or Sequence()
    ws = Workspace(a.workspace)
    name = a.name
    if name not in ws.project_names():
        return 2, (f"Das Projekt „{name}“ gibt es in diesem Arbeitsordner nicht. "
                   f"Vorhanden: {', '.join(ws.project_names()) or 'keines'}.")

    def ask(prompt: str) -> str:
        """A yes/no question of the console becomes a confirm message; what was printed before it goes along."""
        key = "unlock" if "Sperre aufheben" in prompt else "consent" if "Einverstanden" in prompt else "question"
        question = prompt.rstrip().removesuffix(">").rstrip()
        text = "\n".join(out.take() + [question])
        number = seq.next()
        emit({"type": "confirm", "seq": number, "id": key, "text": _utf8(openbis.clean(text, None))[:SAY_LIMIT]})
        while True:
            message = reader.recv()
            if message is None:
                raise Cancelled
            if (message.get("type") == "confirm" and message.get("id") == key and type(message.get("seq")) is int
                    and message["seq"] == number and isinstance(message.get("ok"), bool)):
                return "ja" if message["ok"] else "nein"

    division = ws.load(name)["cfg"].get("division", "")
    prof = profiles.for_division(ws, division)
    if a.replay is not None:            # not a provider of the list: stays possible whatever the division allows
        provider = FakeProvider(replay(a.replay))
    else:
        provider, code = app_main._provider(ws, a, division, prof)
        if provider is None:
            return code, "\n".join(out.take())
    refresh = None
    if not a.offline:
        ref = ((prof.data.get("standard") or {}).get("ref") if prof else None) or "main"

        def refresh():
            print("Der Standard (bam-masterdata) wird geprüft …", flush=True)
            return standard.update(ws.root, ref=ref)
    app_main.ensure_ignore(ws.root)
    result: list[tuple[int, str]] = []

    def work() -> int:
        user, flow = getpass.getuser(), None
        try:
            reader.check()                       # a cancel during the preparation leaves here, never in the middle of the lock
            with ws.lock(name, user):
                reader.check()
                if a.replay is None:
                    code = app_main._disclose(ws, name, provider, ask)
                    if code is not None:
                        return code
                flow = steps.open_flow(ws, name, provider, user=user, refresh_standard=refresh)
                i18n.set_current(flow.ctx.language)  # the sign-in below speaks the project's language too
                out.flow = flow
                out.release()
                reader.interrupt_ok = True       # from here a closed input interrupts a step that works
                reader.check()
                code = loop(flow, reader.recv, emit, login=openbis.login, seq=seq)
                result.append((code, ""))
                return code
        finally:
            if flow is not None and flow.session is not None:
                flow.session.close()

    code = app_main._locked(ws, name, ask, work)
    if result:                          # the loop has said its end
        return code, ""
    return code, "\n".join(out.take())


def scrub_environment() -> None:
    """No variable of openBIS or pybis (any case) stays in this process: openbis.login falls back on them, and a web
    sign-in with a user and password must never become the sign-in of whoever owns a token in the server's environment."""
    for key in [k for k in os.environ if "OPENBIS" in k.upper() or "PYBIS" in k.upper()]:
        os.environ.pop(key, None)


def _private_input():
    """The input pipe of the server as a stream only this process reads; the standard input becomes NUL.

    Windows: the pipe is opened for synchronous I/O, and while the reader thread waits in a read of it, everything else
    that touches the same pipe waits for that read, and the server writes only after an answer. That was: a DLL whose
    runtime looks at the standard handles while it loads (numpy at the sign-in: the run stood at "arbeitet"), and every
    child that inherits the standard handles (the search of the file tools: each call ran into its time limit). The
    copy is not inherited, and the standard handles name NUL."""
    private = os.dup(0)                              # not inheritable
    nul = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nul, 0)
    os.close(nul)
    if sys.platform == "win32":                      # a GUI program (pythonw) does not update the handle with dup2
        import ctypes
        import msvcrt
        ctypes.windll.kernel32.SetStdHandle(-10, msvcrt.get_osfhandle(0))      # STD_INPUT_HANDLE
    sys.stdin = open(os.devnull, encoding="utf-8")
    return os.fdopen(private, "rb")


def main(argv=None) -> int:
    scrub_environment()
    from ..quiet import no_console_windows
    no_console_windows()        # no child (git, a tool, a provider's program) may open a console window or read our input
    ap = argparse.ArgumentParser(prog="bam_app.web.worker", description="Arbeitsprozess der Weboberfläche (nicht von Hand starten)")
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--provider", choices=app_main.registry.IDS)
    ap.add_argument("--replay", type=Path)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--first-seq", type=int, default=1, help="the number of the first message that waits for an answer")
    ap.add_argument("name")
    a = ap.parse_args(argv)
    if a.first_seq < 1:
        ap.error("--first-seq: eine ganze Zahl ab 1 erwartet")
    try:
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    emit = _Emitter(sys.stdout.buffer)
    out = _SayOut(emit)
    sys.stdout = out                    # from here on nothing the core prints can reach the protocol
    try:
        emit({"type": "hello", "project": a.name, "pid": os.getpid()})
    except Cancelled:
        return 130                      # the server is gone already
    reader = _Input(_private_input())
    emit.reader = reader
    code, text = 70, ""
    try:
        out.hold()
        code, text = _prepare_and_run(a, out, emit, reader, Sequence(a.first_seq))
    except (Cancelled, KeyboardInterrupt):
        code, text = 130, "Abgebrochen. Der Stand des Projekts ist gespeichert."
    except Exception as e:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        code, text = 70, f"Unerwarteter Fehler der App ({type(e).__name__}). Der Stand des Projekts ist gespeichert."
    reader.done = True
    try:
        out.finish()
        if not emit.ended:
            emit({"type": "end", "code": code, "text": text})
    except (Cancelled, OSError):
        pass
    return code


if __name__ == "__main__":
    status = main()
    for stream in (sys.__stdout__, sys.__stderr__):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    os._exit(status)       # not sys.exit: the thread that waits on stdin may not be in the way of the interpreter's shutdown
