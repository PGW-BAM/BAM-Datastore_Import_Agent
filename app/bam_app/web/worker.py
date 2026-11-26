"""The worker process of the web interface: it holds the project lock and drives the workflow like the console does,
and talks to the server in JSON lines (UTF-8, one object per line) over its real stdin and stdout.

    python -X utf8 -m bam_app.web.worker --workspace DIR [--provider ID] [--replay DIR] [--offline] NAME

Worker -> server (every text of it passes through openbis.clean once a session exists):
    {"type": "hello", "project", "pid"}
    {"type": "say", "text"}                                  what the core prints, and the notes of the flow
    {"type": "confirm", "id", "text"}                        a yes/no question; id "consent" or "unlock"; the answer is
                                                             {"type": "confirm", "id", "ok": true|false}
    {"type": "working"}                                      a pass of steps.advance starts
    {"type": "event", "text"}                                an event of the AI provider (at most 300 characters)
    {"type": "stop", "kind", "text", "gate", "page", "embedded_page", "data", "error"}
                                                             the answer is {"type": "answer", ...} (see ANSWERS)
    {"type": "end", "code", "text"}                          always the last message
Server -> worker: {"type": "answer", ...} and {"type": "confirm", "id", "ok"}; closing stdin cancels (code 130).
Codes: 0 done, 1 error or refused, 2 waiting for the Data Store team or not possible, 3 project busy, 130 cancelled,
70 an unexpected error of the app.
"""

from __future__ import annotations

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
from .. import backend, cli, openbis, standard, steps
from .. import profile as profiles
from ..providers.fake import FakeProvider, replay
from ..workspace import Workspace

TRIES = cli.TRIES            # how often a refused answer to the same stop is asked for again
EVENT_LIMIT = 300            # characters of a provider event
MAX_LINE = 1024 * 1024       # bytes of a line from the server
GRACE_SECONDS = 10           # after the input closed: the time to end properly before the process ends itself
MODES = ("adopt", "adapt", "new")

# the shape of an answer, by kind of stop (the server checks the same before it writes; see runs.Runs.answer)
ANSWERS = {
    "fragen": '{"answers": {question id: text}}',
    "freigabe": '{"text": approval sentence or change request}',
    "vorprojekt": '{"pick": project name or null, "mode": "adopt"|"adapt"|"new", "note": text}',
    "senden": '{"link": link of the issue}',
    "openbis": '{"token": ...} or {"user": ..., "password": ...} to sign in; {"confirm": true|false} to confirm',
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


def _cleaned(value, session):
    """Every string of a message without the token of the session."""
    if isinstance(value, str):
        return openbis.clean(value, session)
    if isinstance(value, dict):
        return {k: _cleaned(v, session) for k, v in value.items()}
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


def loop(f: steps.Flow, recv: Callable[[], dict | None], send: Callable[[dict], None],
         login: Callable[..., openbis.Session] = openbis.login) -> int:
    """Drive the flow like cli.loop does, over messages. recv() returns the next message of the server, None when the input
    closed; send(message) gives one to the server. login(instance, token=…) or login(instance, user=…, password=…).
    Sends "end" last and returns its code."""

    def put(message: dict) -> None:
        send(_cleaned(message, f.session))

    def say(text: str) -> None:
        put({"type": "say", "text": text})

    def event(text) -> None:
        put({"type": "event", "text": str(text)[:EVENT_LIMIT]})

    def get() -> dict:
        while True:
            message = recv()
            if message is None:
                raise Cancelled
            if isinstance(message, dict) and message.get("type") == "answer":
                return {k: v for k, v in message.items() if k != "type"}

    def ask(stop: steps.Stop, handle: Callable[[dict], object], embedded: str | None = None):
        """Send the stop and wait for the answer; a refused answer is told and asked for again, at most TRIES times."""
        error = None
        for _ in range(TRIES):
            put(_stop_message(stop, embedded, error))
            try:
                return handle(get())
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
        return end(*_drive(f, put, say, ask, login))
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


def _drive(f, put, say, ask, login) -> tuple[int, str]:
    while True:
        put({"type": "working"})
        stop = steps.advance(f)
        for note in f.notes:
            say(f"[hinweis] {note}")
        f.notes.clear()
        kind = stop.kind
        if kind == "fertig":
            put(_stop_message(stop))
            return 0, stop.text
        if kind == "fehler":
            put(_stop_message(stop))
            if stop.data.get("unexpected"):
                say("Das ist ein Fehler der App, nicht Ihrer Eingaben. Bitte melden Sie ihn mit dieser Meldung; "
                    "der Stand des Projekts ist gespeichert.")
            return 1, stop.text
        if kind == "admin":
            put(_stop_message(stop))
            return 2, f"{stop.text}\nNachfrage zum Kopieren ins Issue: {stop.data.get('followup', '')}".strip()
        if kind == "fragen":
            ids = [q["id"] for q in stop.data["fragen"]]

            def handle(answer, ids=ids):
                _only(answer, "answers")
                given = answer.get("answers")
                if not isinstance(given, dict) or set(given) - set(ids):
                    raise Refused("Die Antworten gehören nicht zu den gestellten Fragen.")
                return {i: _text(given.get(i, ""), 20_000, "Antwort", empty_ok=True) for i in ids}

            answers = ask(stop, handle)
            try:
                steps.answer_round(f, answers)
            except steps.NotReady as e:
                return 1, str(e)
        elif kind == "freigabe":
            embedded = _embedded_page(f, stop)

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
                    _only(answer, "confirm")
                    if not isinstance(answer.get("confirm"), bool):
                        raise Refused("Bitte mit Ja oder Nein antworten.")
                    return answer["confirm"]

                if not ask(stop, handle):
                    say("Abgebrochen, nichts angelegt.")
                    return 1, "Abgebrochen, nichts angelegt."
                f.confirm_apply = stop.data["plan"]      # the confirmation is for exactly this plan
            else:                              # nothing to answer and nothing to change: never go round again
                put(_stop_message(stop))
                return 1, stop.text
        else:                                  # a kind this loop does not know: never go round without asking
            return 1, f"Unbekannter Halt „{kind}“."


def _stop_message(stop: steps.Stop, embedded: str | None = None, error: str | None = None) -> dict:
    return {"type": "stop", "kind": stop.kind, "text": stop.text, "gate": stop.gate,
            "page": str(stop.page) if stop.page else None, "embedded_page": embedded,
            "data": _jsonable(stop.data), "error": error}


def _embedded_page(f: steps.Flow, stop: steps.Stop) -> str | None:
    """The review page for the embedding page (iframe), next to the plain one. Without it the plain page still counts."""
    view = steps.VIEW[stop.gate]
    out = f.ctx.pdir / "review" / "embedded" / f"{view}.html"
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
        self.emit({"type": "say", "text": openbis.clean(line, session)})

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
        threading.Thread(target=self._read, daemon=True, name="worker-input").start()

    def _read(self) -> None:
        try:
            while True:
                line = self.stream.readline(MAX_LINE + 1)
                if not line or len(line) > MAX_LINE:
                    break
                try:
                    message = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue
                if isinstance(message, dict):
                    self.queue.put(message)
        except (OSError, ValueError):
            pass
        busy = not self.waiting          # asked before the main thread is woken: else it is "not waiting" by then
        self.queue.put(None)
        if self.done:
            return
        timer = threading.Timer(GRACE_SECONDS, os._exit, args=(130,))
        timer.daemon = True
        timer.start()
        if busy:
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
        data = json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n"
        with self.lock:
            try:
                self.stream.write(data)
                self.stream.flush()
            except (OSError, ValueError):
                raise Cancelled from None          # the server is gone
            if message.get("type") == "end":
                self.ended = True


def _prepare_and_run(a, out: _SayOut, emit: _Emitter, reader: _Input) -> tuple[int, str]:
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
        emit({"type": "confirm", "id": key, "text": openbis.clean(text, None)})
        while True:
            message = reader.recv()
            if message is None:
                raise Cancelled
            if message.get("type") == "confirm" and message.get("id") == key and isinstance(message.get("ok"), bool):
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
            with ws.lock(name, user):
                if a.replay is None:
                    code = app_main._disclose(ws, name, provider, ask)
                    if code is not None:
                        return code
                flow = steps.open_flow(ws, name, provider, user=user, refresh_standard=refresh)
                out.flow = flow
                out.release()
                code = loop(flow, reader.recv, emit, login=openbis.login)
                result.append((code, ""))
                return code
        finally:
            if flow is not None and flow.session is not None:
                flow.session.close()

    code = app_main._locked(ws, name, ask, work)
    if result:                          # the loop has said its end
        return code, ""
    return code, "\n".join(out.take())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bam_app.web.worker", description="Arbeitsprozess der Weboberfläche (nicht von Hand starten)")
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--provider", choices=app_main.registry.IDS)
    ap.add_argument("--replay", type=Path)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("name")
    a = ap.parse_args(argv)
    try:
        sys.stderr.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    emit = _Emitter(sys.stdout.buffer)
    out = _SayOut(emit)
    sys.stdout = out                    # from here on nothing the core prints can reach the protocol
    reader = _Input(sys.stdin.buffer)
    emit.reader = reader
    code, text = 70, ""
    try:
        emit({"type": "hello", "project": a.name, "pid": os.getpid()})
        out.hold()
        code, text = _prepare_and_run(a, out, emit, reader)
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
