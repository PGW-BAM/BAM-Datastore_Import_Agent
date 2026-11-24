"""Provider: Anthropic Messages API with an own tool loop over the four file tools.

Hand-written loop instead of the SDK's tool runner: after every turn the app checks turns, cost and time against
the limits of the task, and the flow is the same as in the OpenAI-compatible provider.

Whatever the server sends or the SDK raises must not escape: every path ends in a RunResult or a Probe. The text of
an SDK exception is never passed on (it can hold the request, headers or the key); only its class name and, for an
HTTP error, the status code.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Callable

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, write_log

try:
    import anthropic
except ImportError:  # the package is only needed when this provider is used
    anthropic = None

MAX_TOKENS = 64000
FALLBACK_BETA = "server-side-fallback-2026-07-01"
NO_FALLBACK = ("claude-haiku",)     # no server-side fallback for these models
INSTALL = "Das Paket anthropic fehlt: python -m pip install anthropic"
CONTINUE_STOPS = ("end_turn", "tool_use", "stop_sequence")      # the answer is complete; tool calls in it are run
CUT_STOPS = ("max_tokens", "model_context_window_exceeded")     # the answer was cut off: no tool is run
WORD = re.compile(r"[A-Za-z0-9_.-]{1,40}")


def _count(value) -> int:
    """A token count from the server: a number of at least 0, anything else counts as 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if value >= 0 and math.isfinite(value) else 0


def _word(value) -> str:
    """A short server-supplied label (stop reason) that is safe to show; anything else becomes '?'."""
    return value if isinstance(value, str) and WORD.fullmatch(value) else "?"


def _is(exc: BaseException, *names: str) -> bool:
    kinds = tuple(k for k in (getattr(anthropic, n, None) for n in names) if isinstance(k, type))
    return bool(kinds) and isinstance(exc, kinds)


def _status(exc: BaseException) -> str:
    code = getattr(exc, "status_code", None)
    return f" (HTTP {code})" if isinstance(code, int) and not isinstance(code, bool) else ""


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

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str | None = None):
        self.overrides, self.client, self.base_url = overrides, client, base_url
        self._api_key = api_key       # never logged, never shown (see __repr__)
        self._table = None

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    @property
    def table(self) -> dict:
        if self._table is None:
            self._table = models.load()      # ValueError (German) when the table is broken: run and probe report it
        return self._table

    def _client(self):
        if self.client is None:
            kw = {k: v for k, v in (("api_key", self._api_key), ("base_url", self.base_url)) if v}
            self.client = anthropic.Anthropic(**kw)   # without arguments: key or profile from the environment
        return self.client

    def probe(self) -> Probe:
        if anthropic is None:
            return Probe(False, "nicht installiert", "python -m pip install anthropic")
        try:
            return self._probe()
        except ValueError as e:      # models: broken table or invalid model name (its text is ours, in German)
            return Probe(False, "nicht prüfbar", str(e))
        except Exception as e:       # noqa: BLE001 - a probe never raises, and an SDK text is never passed on
            kind, text = _classify(e)
            if kind is ProviderError.NOT_LOGGED_IN:
                return Probe(False, "nicht angemeldet", "API-Schlüssel fehlt oder ist ungültig (ANTHROPIC_API_KEY).")
            if kind is ProviderError.TIMEOUT or _is(e, "APIConnectionError"):
                return Probe(False, "nicht erreichbar", text)
            return Probe(False, "nicht prüfbar", text)

    def _probe(self) -> Probe:
        missing = []
        for tier in ("leicht", "mittel", "schwer"):
            model = models.model_for(self.id, tier, self.overrides, self.table)
            try:
                self._client().models.retrieve(model)
            except Exception as e:  # noqa: BLE001
                if not _is(e, "NotFoundError"):
                    raise
                missing.append(model)
        if missing:
            return Probe(False, "Modell unbekannt", "Diese Modelle kennt die API nicht: " + ", ".join(sorted(set(missing))))
        return Probe(True, "bereit")

    def _request(self, model: str, tier: str, messages: list, remaining: float):
        direct = self.base_url is None                      # a proxy may reject the newer fields
        tools = [{"name": s["name"], "description": s["description"], "input_schema": s["parameters"],
                  **({"eager_input_streaming": True} if direct else {})} for s in file_tools.SCHEMAS]
        kw = dict(model=model, max_tokens=MAX_TOKENS, system=file_tools.SYSTEM, tools=tools, messages=messages,
                  thinking={"type": "adaptive"}, output_config={"effort": models.effort(tier, self.table)},
                  cache_control={"type": "ephemeral"})
        client = self._client().with_options(timeout=remaining)
        if direct and not model.startswith(NO_FALLBACK):
            return client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kw)
        return client.messages.stream(**kw)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if anthropic is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, INSTALL)
        try:
            model = models.model_for(self.id, task.tier, self.overrides, self.table)
            self.table      # noqa: B018 - loaded (and checked) before anything is spent
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        except Exception as e:      # noqa: BLE001
            return RunResult(False, ProviderError.OTHER, f"Die Modelltabelle ließ sich nicht verwenden ({type(e).__name__}).")
        if model is None:
            return RunResult(False, ProviderError.OTHER, "Für diese Stufe ist kein Modell festgelegt.")
        state = {"tokens": {}, "calls": [], "answered": []}     # tokens: {model: [input, output]}
        log = task.workdir / "anbieter.json"

        def spent() -> float | None:
            """USD so far, or None when the price of a model that answered is unknown."""
            total = 0.0
            for name, (tokens_in, tokens_out) in state["tokens"].items():
                part = models.cost(name, tokens_in, tokens_out, self.table)
                if part is None:
                    return None
                total += part
            return round(total, 4)

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            cost = spent()
            entry = {"model": model, "answered_by": state["answered"], "input_tokens": sum(t[0] for t in state["tokens"].values()),
                     "output_tokens": sum(t[1] for t in state["tokens"].values()), "cost_usd": cost, "calls": state["calls"],
                     "message": message}
            if cost is None and state["tokens"]:
                entry["hinweis"] = "Der Preis des Modells ist unbekannt: die Kostengrenze wird nicht geprüft (nur Runden und Zeit)."
            try:
                path = write_log(task, json.dumps(entry, ensure_ascii=False, indent=1))
            except Exception:       # noqa: BLE001 - the log is a convenience; its failure must not hide the result
                path = None
            return RunResult(ok, error, message, cost, path or (log if log.is_file() else None))

        try:
            return self._loop(task, model, state, spent, done)
        except Exception as e:      # noqa: BLE001 - nothing escapes run(); the text of an exception is not passed on
            kind, text = _classify(e)
            return done(False, kind, text)

    def _loop(self, task: Task, model: str, state: dict, spent, done) -> RunResult:
        messages: list = [{"role": "user", "content": file_tools.kickoff(task)}]
        deadline = time.monotonic() + task.time_limit
        timeout_text = f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht."
        for _turn in range(task.max_turns):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return done(False, ProviderError.TIMEOUT, timeout_text)
            try:
                with self._request(model, task.tier, messages, remaining) as stream:
                    if hasattr(type(stream), "__iter__"):      # look at the clock while the answer streams in
                        for _event in stream:
                            if time.monotonic() >= deadline:
                                return done(False, ProviderError.TIMEOUT, timeout_text)
                    response = stream.get_final_message()
            except ValueError:
                continue    # a tool input could not be parsed while streaming: ask again, the turn counts
            except Exception as e:      # noqa: BLE001 - mapped by class; the text of an SDK exception is not passed on
                kind, text = _classify(e)
                return done(False, kind, text)
            usage = getattr(response, "usage", None)
            answered = getattr(response, "model", None)
            answered = answered if isinstance(answered, str) and answered else model
            totals = state["tokens"].setdefault(answered, [0, 0])
            # With caching the input is split in three: count all of it, at the full input price (too high is safe).
            totals[0] += sum(_count(getattr(usage, f, None)) for f in
                             ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            totals[1] += _count(getattr(usage, "output_tokens", None))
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
            results = []
            for call in calls:
                call_id, name, args = getattr(call, "id", None), getattr(call, "name", None), getattr(call, "input", None)
                if not isinstance(call_id, str):
                    return done(False, ProviderError.OTHER, "Ein Werkzeugaufruf der API hatte keine Kennung.")
                text, is_error = file_tools.execute(task, name, args)     # unchanged: execute says what is wrong
                path = args.get("pfad") if isinstance(args, dict) else None
                state["calls"].append({"tool": name if isinstance(name, str) else None,
                                       "pfad": path[:300] if isinstance(path, str) else None, "fehler": is_error})
                results.append({"type": "tool_result", "tool_use_id": call_id, "content": text,
                                **({"is_error": True} if is_error else {})})
            messages.append({"role": "user", "content": results})     # all results of a turn in one message
            cost = spent()
            if task.max_cost and cost is not None and cost > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten.")
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")
