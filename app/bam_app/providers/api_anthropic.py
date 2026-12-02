"""Provider: Anthropic Messages API with an own tool loop over the four file tools.

Hand-written loop instead of the SDK's tool runner: before every request the app checks turns, cost and time against
the limits of the task, and the flow is the same as in the OpenAI-compatible provider.

Whatever the server sends or the SDK raises must not escape: every path ends in a RunResult or a Probe. The text of
an SDK exception is never passed on (it can hold the request, headers or the key); only its class name and, for an
HTTP error, the status code.

Every turn that the server may have billed is counted: an answer by its usage, a failed or cut-off turn
pessimistically (the last known input plus, for an unreadable answer, the full MAX_TOKENS of output).
"""

from __future__ import annotations

import contextlib
import json
import math
import re
import time
from typing import Callable

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, hidden_env, write_log

# The SDK is loaded at its first use, as the module attribute `anthropic` (None when it is not installed): importing it
# costs 20 to 30 s, at every start of a worker, also for projects that work with another provider.


def __getattr__(name: str):
    """api_anthropic.anthropic read from outside (tests read or replace it) before the first use: loaded then."""
    if name == "anthropic":
        return _sdk()
    raise AttributeError(name)


def _sdk():
    """The anthropic package (or what a test put in its place), imported once at the first use; None when missing."""
    found = globals()
    if "anthropic" not in found:
        try:
            import anthropic as sdk
        except ImportError:  # the package is only needed when this provider is used
            sdk = None
        found["anthropic"] = sdk
    return found["anthropic"]

ENV_NAMES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")   # never taken from the environment
DEFAULT_URL = "https://api.anthropic.com"
MAX_TOKENS = 64000
PROBE_TIMEOUT = 20           # seconds; the SDK's own default would wait for minutes (and retry)
READ_TIMEOUT = 60            # seconds without a byte from the server, at most (the answer is streamed, so a long answer is fine)
FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_FALLBACK = ("claude-haiku",)     # no server-side fallback for these models
INSTALL = "Das Paket anthropic fehlt: python -m pip install anthropic"
CONTINUE_STOPS = ("end_turn", "tool_use", "stop_sequence")      # the answer is complete; tool calls in it are run
CUT_STOPS = ("max_tokens", "model_context_window_exceeded")     # the answer was cut off: no tool is run
WORD = re.compile(r"[A-Za-z0-9_.-]{1,40}")
MAX_UNREADABLE = 2          # consecutive turns whose answer could not be read that are repeated
MAX_TURN_RESULT = 400_000   # characters of tool results that go back to the model in one turn
NAME_CHARS = 100            # tool names are cut to this length in the log
TOO_LONG = ("too long", "context length", "context window", "too many tokens", "maximum context")
TOO_LONG_TEXT = "Die Unterhaltung mit dem Modell ist zu lang geworden."
FIELDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


class _Deadline(Exception):
    """The time limit passed while an answer was streaming in."""


def _count(value) -> int:
    """A token count from the server: a number of at least 0, anything else counts as 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if value >= 0 and math.isfinite(value) else 0


def _field(obj, name: str):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _usage(usage) -> list[int]:
    """[input, output, cache write, cache read] of a response. When usage.iterations lists the attempts (a fallback
    runs more than one), their sum counts instead of the top-level numbers, which cover only the last attempt."""
    iterations = _field(usage, "iterations")
    entries = list(iterations) if isinstance(iterations, (list, tuple)) and iterations else [usage]
    total = [0, 0, 0, 0]
    for entry in entries:
        for k, name in enumerate(FIELDS):
            total[k] += _count(_field(entry, name))
    return total


def _word(value) -> str:
    """A short server-supplied label (stop reason) that is safe to show; anything else becomes '?'."""
    return value if isinstance(value, str) and WORD.fullmatch(value) else "?"


def _is(exc: BaseException, *names: str) -> bool:
    sdk = _sdk()
    kinds = tuple(k for k in (getattr(sdk, n, None) for n in names) if isinstance(k, type))
    return bool(kinds) and isinstance(exc, kinds)


def _code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def _status(exc: BaseException) -> str:
    code = _code(exc)
    return f" (HTTP {code})" if code is not None else ""


def _too_long(exc: BaseException) -> bool:
    """HTTP 413, or a 400 whose error says the prompt is too long. Only looked at, never passed on."""
    code = _code(exc)
    if code == 413:
        return True
    if code != 400:
        return False
    body = getattr(exc, "body", None)
    inner = _field(body, "error")
    parts = [_field(inner if inner is not None else body, k) for k in ("type", "message", "code")]
    parts.append(getattr(exc, "message", None))
    return any(isinstance(p, str) and any(w in p.lower() for w in TOO_LONG) for p in parts)


def _classify(exc: BaseException) -> tuple[ProviderError, str]:
    """What an exception of the SDK means for the person. Its text is never used."""
    if _is(exc, "AuthenticationError", "PermissionDeniedError"):
        return ProviderError.NOT_LOGGED_IN, "Der API-Schlüssel fehlt oder ist ungültig."
    if _is(exc, "RateLimitError"):
        return ProviderError.LIMIT, "Das Kontingent oder die Anfragegrenze der API ist erreicht."
    if _is(exc, "APITimeoutError"):
        return ProviderError.TIMEOUT, "Die API hat nicht rechtzeitig geantwortet."
    if _is(exc, "APIConnectionError"):
        return ProviderError.OTHER, f"Keine Verbindung zur API ({type(exc).__name__})."
    if _is(exc, "APIStatusError"):
        if _too_long(exc):
            return ProviderError.LIMIT, TOO_LONG_TEXT
        return ProviderError.OTHER, f"Die API meldet einen Fehler{_status(exc)} ({type(exc).__name__})."
    return ProviderError.OTHER, f"Unerwarteter Fehler bei der Anfrage an die API ({type(exc).__name__})."


def _kind(block) -> str | None:
    kind = getattr(block, "type", None)
    return kind if isinstance(kind, str) else None


def _echo(content: list) -> list:
    """What goes back to the API as the assistant turn. After a mid-output fallback the blocks of the model that
    declined are dropped, except text: thinking and tool_use before the last fallback block are not replayed."""
    last = max((i for i, b in enumerate(content) if _kind(b) == "fallback"), default=None)
    if last is None:
        return list(content)
    return [b for i, b in enumerate(content) if i >= last or _kind(b) == "text"]


class ApiAnthropic:
    id = "api_anthropic"

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str | None = None,
                 key_env: str | None = None):
        self.overrides, self.client, self.base_url, self.key_env = overrides, client, base_url, key_env
        self._api_key = api_key       # never logged, never shown (see __repr__)
        self._table = None

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    @property
    def has_key(self) -> bool:
        """Whether the adapter was given a key of its own."""
        return bool(self._api_key)

    def _missing_key(self) -> bool:
        """Without a key of its own the adapter builds no client: the SDK would use ANTHROPIC_API_KEY or
        ANTHROPIC_AUTH_TOKEN from the environment and send it to whatever endpoint is configured. A client that was
        handed in brings its own key."""
        return self.client is None and not self._api_key

    def _key_text(self) -> str:
        return f"Der API-Schlüssel fehlt (erwartet in {self.key_env or 'ANTHROPIC_API_KEY'})."

    @property
    def effective_url(self) -> str:
        """The address every request goes to: the configured one, else the official API. Always passed to the SDK, so
        that ANTHROPIC_BASE_URL in the environment cannot redirect the traffic."""
        return (self.base_url or "").strip() or DEFAULT_URL

    @property
    def table(self) -> dict:
        if self._table is None:
            self._table = models.load()      # ValueError (German) when the table is broken: run and probe report it
        return self._table

    def _client(self):
        if self.client is None:
            with hidden_env(*ENV_NAMES):         # the SDK reads these at construction for whatever is not given
                self.client = _sdk().Anthropic(api_key=self._api_key, base_url=self.effective_url)
        return self.client

    def _options(self, **kw):
        """client.with_options(...): the SDK builds a new client for it, which reads the environment again."""
        client = self._client()
        with hidden_env(*ENV_NAMES):
            return client.with_options(**kw)

    def probe(self) -> Probe:
        if _sdk() is None:
            return Probe(False, "nicht installiert", "python -m pip install anthropic")
        if self._missing_key():
            return Probe(False, "nicht angemeldet", self._key_text())
        try:
            return self._probe()
        except ValueError as e:      # models: broken table or invalid model name (its text is ours, in German)
            return Probe(False, "nicht prüfbar", str(e))
        except Exception as e:       # noqa: BLE001 - a probe never raises, and an SDK text is never passed on
            kind, text = _classify(e)
            if kind is ProviderError.NOT_LOGGED_IN:
                return Probe(False, "nicht angemeldet",
                             f"API-Schlüssel fehlt oder ist ungültig ({self.key_env or 'ANTHROPIC_API_KEY'}).")
            if kind is ProviderError.TIMEOUT or _is(e, "APIConnectionError"):
                return Probe(False, "nicht erreichbar", text)
            return Probe(False, "nicht prüfbar", text)

    def _probe(self) -> Probe:
        missing = []
        for tier in ("leicht", "mittel", "schwer"):
            model = models.model_for(self.id, tier, self.overrides, self.table)
            try:
                self._options(timeout=PROBE_TIMEOUT, max_retries=0).models.retrieve(model)
            except Exception as e:  # noqa: BLE001
                if not _is(e, "NotFoundError"):
                    raise
                missing.append(model)
        if missing:
            return Probe(False, "Modell unbekannt", "Diese Modelle kennt die API nicht: " + ", ".join(sorted(set(missing))))
        return Probe(True, "bereit")

    def _direct(self) -> bool:
        """The official API: only then the newer fields (eager streaming, fallback beta, top-level caching) are sent.
        Any other endpoint, also one set through ANTHROPIC_BASE_URL, gets the plain request."""
        return self.effective_url.rstrip("/").casefold() == DEFAULT_URL

    def _request(self, model: str, tier: str, messages: list, remaining: float):
        direct = self._direct()
        tools = [{"name": s["name"], "description": s["description"], "input_schema": s["parameters"],
                  **({"eager_input_streaming": True} if direct else {})} for s in file_tools.SCHEMAS]
        kw = dict(model=model, max_tokens=MAX_TOKENS, system=file_tools.SYSTEM, tools=tools, messages=messages,
                  thinking={"type": "adaptive"}, output_config={"effort": models.effort(tier, self.table)},
                  cache_control={"type": "ephemeral"})
        # the SDK would retry a timeout twice; the read timeout restarts with every chunk, so it is capped as well as the whole
        client = self._options(timeout=min(remaining, READ_TIMEOUT), max_retries=0)
        if direct and not model.startswith(NO_FALLBACK):
            return client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kw)
        return client.messages.stream(**kw)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if _sdk() is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, INSTALL)
        if self._missing_key():
            return RunResult(False, ProviderError.NOT_LOGGED_IN, self._key_text())
        try:
            model = models.model_for(self.id, task.tier, self.overrides, self.table)
            self.table      # noqa: B018 - loaded (and checked) before anything is spent
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        except Exception as e:      # noqa: BLE001
            return RunResult(False, ProviderError.OTHER, f"Die Modelltabelle ließ sich nicht verwenden ({type(e).__name__}).")
        if model is None:
            return RunResult(False, ProviderError.OTHER, "Für diese Stufe ist kein Modell festgelegt.")
        # tokens: {answering model: [input, output, cache write, cache read]}; guess: [input, output] of turns that
        # failed or were cut off, priced as the requested model; last_in: input of the last answer that was counted
        state = {"tokens": {}, "guess": [0, 0], "last_in": 0, "calls": [], "answered": []}
        log = task.workdir / "anbieter.json"

        def totals() -> tuple[float, float | None, list[str]]:
            """(cost for the limit, exact cost or None, models without a price). A model without a price is priced at
            the highest price of the table for the limit; the exact cost is then unknown."""
            bound, unpriced = 0.0, []
            for name, (t_in, t_out, t_cw, t_cr) in state["tokens"].items():
                if models.cost(name, t_in, t_out, self.table, t_cw, t_cr) is None:
                    unpriced.append(name[:100] if isinstance(name, str) else "?")
                bound += models.cost_bound(name, t_in, t_out, self.table, t_cw, t_cr)
            g_in, g_out = state["guess"]
            if g_in or g_out:
                if models.cost(model, g_in, g_out, self.table) is None:
                    unpriced.append(model)
                bound += models.cost_bound(model, g_in, g_out, self.table)
            return round(bound, 4), (None if unpriced else round(bound, 4)), sorted(set(unpriced))

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            _, cost, unpriced = totals()
            tok = state["tokens"].values()
            entry = {"model": model, "answered_by": state["answered"], "input_tokens": sum(t[0] for t in tok),
                     "output_tokens": sum(t[1] for t in tok), "cache_creation_input_tokens": sum(t[2] for t in tok),
                     "cache_read_input_tokens": sum(t[3] for t in tok), "cost_usd": cost, "calls": state["calls"],
                     "message": message}
            if any(state["guess"]):
                entry["geschaetzt"] = {"input_tokens": state["guess"][0], "output_tokens": state["guess"][1]}
            if unpriced:
                entry["hinweis"] = ("Kein Preis für: " + ", ".join(unpriced) + ". Für die Kostengrenze gilt der höchste "
                                    "Preis der Tabelle; die Kosten selbst sind unbekannt.")
            try:
                path = write_log(task, json.dumps(entry, ensure_ascii=False, indent=1))
            except Exception:       # noqa: BLE001 - the log is a convenience; its failure must not hide the result
                path = None
            return RunResult(ok, error, message, cost, path or (log if log.is_file() else None))

        try:
            return self._loop(task, model, state, totals, done)
        except Exception as e:      # noqa: BLE001 - nothing escapes run(); the text of an exception is not passed on
            kind, text = _classify(e)
            return done(False, kind, text)

    def _loop(self, task: Task, model: str, state: dict, totals, done) -> RunResult:
        messages: list = [{"role": "user", "content": file_tools.kickoff(task)}]
        deadline = time.monotonic() + task.time_limit
        timeout_text = f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht."
        unreadable = 0          # consecutive turns whose answer could not be read

        def charge_guess(stream, whole: bool) -> None:
            """A turn that failed: the server may have billed it. whole: an unreadable answer counts at the full
            MAX_TOKENS of output; else what the stream shows so far (0 when it shows nothing)."""
            seen = getattr(getattr(stream, "current_message_snapshot", None), "usage", None)
            seen_in = sum(_usage(seen)[0:1] + _usage(seen)[2:]) if seen is not None else 0
            state["guess"][0] += seen_in or state["last_in"]
            state["guess"][1] += MAX_TOKENS if whole else _usage(seen)[1] if seen is not None else 0

        for _turn in range(task.max_turns):
            if deadline - time.monotonic() <= 0:
                return done(False, ProviderError.TIMEOUT, timeout_text)
            if task.max_cost and totals()[0] > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten.")
            remaining = deadline - time.monotonic()
            entered, stream_seen = False, None
            try:
                with self._request(model, task.tier, messages, remaining) as stream:
                    entered, stream_seen = True, stream
                    if hasattr(type(stream), "__iter__"):      # look at the clock while the answer streams in
                        for _event in stream:
                            if time.monotonic() >= deadline:
                                raise _Deadline
                    response = stream.get_final_message()
            except _Deadline:
                charge_guess(stream_seen, whole=False)
                return done(False, ProviderError.TIMEOUT, timeout_text)
            except ValueError:
                # a tool input could not be parsed while streaming: the server billed the turn all the same
                charge_guess(stream_seen, whole=True)
                unreadable += 1
                if unreadable > MAX_UNREADABLE:
                    return done(False, ProviderError.OTHER, "Die Antwort des Modells ließ sich wiederholt nicht lesen.")
                continue
            except Exception as e:      # noqa: BLE001 - mapped by class; the text of an SDK exception is not passed on
                if entered:             # cut off in the middle: the input was billed
                    charge_guess(stream_seen, whole=False)
                kind, text = _classify(e)
                return done(False, kind, text)
            unreadable = 0
            usage = getattr(response, "usage", None)
            answered = getattr(response, "model", None)
            answered = answered if isinstance(answered, str) and answered else model
            t_in, t_out, t_cw, t_cr = _usage(usage)
            row = state["tokens"].setdefault(answered, [0, 0, 0, 0])
            for k, n in enumerate((t_in, t_out, t_cw, t_cr)):
                row[k] += n
            state["last_in"] = t_in + t_cw + t_cr
            if answered[:100] not in state["answered"]:
                state["answered"].append(answered[:100])
            stop = getattr(response, "stop_reason", None)
            if stop == "refusal":
                return done(False, ProviderError.OTHER, "Der Anbieter hat die Aufgabe aus Sicherheitsgründen abgelehnt.")
            raw = getattr(response, "content", None)
            if not isinstance(raw, (list, tuple)):
                return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keinen Inhalt.")
            content = _echo(raw)
            calls = [b for b in content if _kind(b) == "tool_use"]
            if stop in CUT_STOPS:
                return done(False, ProviderError.LIMIT, "Die Antwort wurde abgeschnitten, bevor eine Datei fertig war.")
            if stop == "pause_turn":
                if not content:
                    return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keinen Inhalt.")
                messages.append({"role": "assistant", "content": content})
                continue
            if stop not in CONTINUE_STOPS:
                return done(False, ProviderError.OTHER, f"Die Antwort der API endete aus einem unbekannten Grund ({_word(stop)}).")
            if not calls:
                return done(True)
            messages.append({"role": "assistant", "content": content})
            results, size, out_of_time = [], 0, False
            for call in calls:
                call_id, name, args = getattr(call, "id", None), getattr(call, "name", None), getattr(call, "input", None)
                if not isinstance(call_id, str):
                    return done(False, ProviderError.OTHER, "Ein Werkzeugaufruf der API hatte keine Kennung.")
                if out_of_time or time.monotonic() >= deadline:       # no further call once the time is up
                    out_of_time, text, is_error = True, "Die Zeitgrenze der Aufgabe ist erreicht.", True
                else:
                    text, is_error = file_tools.execute(task, name, args)     # unchanged: execute says what is wrong
                    if size + len(text) > MAX_TURN_RESULT:
                        text, is_error = "Zu viele Ausgaben in einer Runde; bitte weniger Dateien auf einmal lesen.", True
                    size += len(text)
                path = args.get("pfad") if isinstance(args, dict) else None
                state["calls"].append({"tool": name[:NAME_CHARS] if isinstance(name, str) else None,
                                       "pfad": path[:300] if isinstance(path, str) else None, "fehler": is_error})
                results.append({"type": "tool_result", "tool_use_id": call_id, "content": text,
                                **({"is_error": True} if is_error else {})})
            messages.append({"role": "user", "content": results})     # all results of a turn in one message
            if out_of_time:
                return done(False, ProviderError.TIMEOUT, timeout_text)
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")
