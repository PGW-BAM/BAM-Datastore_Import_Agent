"""Provider: any endpoint that speaks OpenAI's Chat Completions with tool calls.

Default is Mistral (https://api.mistral.ai/v1). A BAM-internal endpoint works the same way: set base_url and the
model names in the division profile.

Whatever the server sends or the SDK raises must not escape: every path ends in a RunResult or a Probe. The text of
an SDK exception is never passed on (it can hold the request, headers or the key); only its class name and, for an
HTTP error, the status code. Only scheme, host and port of the base URL are ever written down.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Callable
from urllib.parse import urlsplit

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, write_log

try:
    import openai
except ImportError:  # the package is only needed when this provider is used
    openai = None

MISTRAL = "https://api.mistral.ai/v1"
INSTALL = "Das Paket openai fehlt: python -m pip install openai"
KNOWN_FINISH = ("stop", "tool_calls", "function_call")
WORD = re.compile(r"[A-Za-z0-9_.-]{1,40}")
SHOWN_ARGUMENTS = 300       # how much of unreadable arguments goes back to the model


def _count(value) -> int:
    """A token count from the server: a number of at least 0, anything else counts as 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value) if value >= 0 and math.isfinite(value) else 0


def _word(value) -> str:
    """A short server-supplied label (finish reason) that is safe to show; anything else becomes '?'."""
    return value if isinstance(value, str) and WORD.fullmatch(value) else "?"


def _origin(url) -> str:
    """Scheme, host and port of a URL: never a user name, password or query that might hold a key."""
    try:
        parts = urlsplit(str(url))
        return f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        return "(Adresse nicht lesbar)"


def _is(exc: BaseException, *names: str) -> bool:
    kinds = tuple(k for k in (getattr(openai, n, None) for n in names) if isinstance(k, type))
    return bool(kinds) and isinstance(exc, kinds)


def _status(exc: BaseException) -> str:
    code = getattr(exc, "status_code", None)
    return f" (HTTP {code})" if isinstance(code, int) and not isinstance(code, bool) else ""


class ApiOpenAI:
    id = "api_openai"

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str = MISTRAL,
                 extra: dict | None = None):
        self.overrides, self.client, self.base_url = overrides, client, base_url
        self._api_key = api_key        # never logged, never shown (see __repr__)
        self.extra = extra or {}       # {tier: additional request fields}, e.g. {"schwer": {"extra_body": {...}}}
        self._table = None

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {_origin(self.base_url)}>"

    @property
    def table(self) -> dict:
        if self._table is None:
            self._table = models.load()      # ValueError (German) when the table is broken: run and probe report it
        return self._table

    def _client(self):
        if self.client is None:
            self.client = openai.OpenAI(api_key=self._api_key, base_url=self.base_url)
        return self.client

    def _classify(self, exc: BaseException) -> tuple[ProviderError, str]:
        """What an exception of the SDK means for the person. Its text is never used."""
        if _is(exc, "AuthenticationError", "PermissionDeniedError"):
            return ProviderError.NOT_LOGGED_IN, "Der API-Schlüssel fehlt oder ist ungültig."
        if _is(exc, "RateLimitError"):
            return ProviderError.LIMIT, "Das Kontingent oder die Anfragegrenze der API ist erreicht."
        if _is(exc, "APITimeoutError"):
            return ProviderError.TIMEOUT, "Die API hat nicht rechtzeitig geantwortet."
        if _is(exc, "APIConnectionError"):
            return ProviderError.OTHER, f"Keine Verbindung zu {_origin(self.base_url)} ({type(exc).__name__})."
        if _is(exc, "APIStatusError"):
            return ProviderError.OTHER, f"Die API meldet einen Fehler{_status(exc)} ({type(exc).__name__})."
        return ProviderError.OTHER, f"Unerwarteter Fehler bei der Anfrage an die API ({type(exc).__name__})."

    def probe(self) -> Probe:
        if openai is None:
            return Probe(False, "nicht installiert", "python -m pip install openai")
        try:
            return self._probe()
        except ValueError as e:      # models: broken table or invalid model name (its text is ours, in German)
            return Probe(False, "nicht prüfbar", str(e))
        except Exception as e:       # noqa: BLE001 - a probe never raises, and an SDK text is never passed on
            kind, text = self._classify(e)
            if kind is ProviderError.NOT_LOGGED_IN:
                return Probe(False, "nicht angemeldet", "API-Schlüssel fehlt oder ist ungültig.")
            if kind is ProviderError.TIMEOUT or _is(e, "APIConnectionError"):
                return Probe(False, "nicht erreichbar", text)
            return Probe(False, "nicht prüfbar", text)

    def _probe(self) -> Probe:
        wanted = {models.model_for(self.id, t, self.overrides, self.table) for t in ("leicht", "mittel", "schwer")}
        listing = self._client().models.list()
        known = {getattr(m, "id", None) for m in (getattr(listing, "data", None) or [])}
        missing = sorted(m for m in wanted if m not in known)
        where = _origin(self.base_url)
        if missing:
            return Probe(False, "Modell unbekannt", f"{where} kennt diese Modelle nicht: {', '.join(missing)}. "
                                                    "Im Fachbereichsprofil unter llm.models eintragen.")
        return Probe(True, "bereit", where)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if openai is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, INSTALL)
        try:
            model = models.model_for(self.id, task.tier, self.overrides, self.table)
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        except Exception as e:      # noqa: BLE001
            return RunResult(False, ProviderError.OTHER, f"Die Modelltabelle ließ sich nicht verwenden ({type(e).__name__}).")
        if model is None:
            return RunResult(False, ProviderError.OTHER, "Für diese Stufe ist kein Modell festgelegt.")
        state = {"in": 0, "out": 0, "calls": []}
        log = task.workdir / "anbieter.json"

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            cost = models.cost(model, state["in"], state["out"], self.table)
            entry = {"model": model, "base_url": _origin(self.base_url), "input_tokens": state["in"],
                     "output_tokens": state["out"], "cost_usd": cost, "calls": state["calls"], "message": message}
            if cost is None and (state["in"] or state["out"]):
                entry["hinweis"] = "Der Preis des Modells ist unbekannt: die Kostengrenze wird nicht geprüft (nur Runden und Zeit)."
            try:
                path = write_log(task, json.dumps(entry, ensure_ascii=False, indent=1))
            except Exception:       # noqa: BLE001 - the log is a convenience; its failure must not hide the result
                path = None
            return RunResult(ok, error, message, cost, path or (log if log.is_file() else None))

        try:
            return self._loop(task, model, state, done)
        except Exception as e:      # noqa: BLE001 - nothing escapes run(); the text of an exception is not passed on
            kind, text = self._classify(e)
            return done(False, kind, text)

    def _loop(self, task: Task, model: str, state: dict, done) -> RunResult:
        tools = [{"type": "function", "function": {"name": s["name"], "description": s["description"], "parameters": s["parameters"]}}
                 for s in file_tools.SCHEMAS]
        messages: list = [{"role": "system", "content": file_tools.SYSTEM}, {"role": "user", "content": file_tools.kickoff(task)}]
        deadline = time.monotonic() + task.time_limit
        for _turn in range(task.max_turns):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return done(False, ProviderError.TIMEOUT, f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht.")
            try:
                resp = self._client().with_options(timeout=remaining).chat.completions.create(
                    model=model, messages=messages, tools=tools, tool_choice="auto", **self.extra.get(task.tier, {}))
            except Exception as e:      # noqa: BLE001 - mapped by class; the text of an SDK exception is not passed on
                kind, text = self._classify(e)
                return done(False, kind, text)
            usage = getattr(resp, "usage", None)
            state["in"] += _count(getattr(usage, "prompt_tokens", None))
            state["out"] += _count(getattr(usage, "completion_tokens", None))
            choices = getattr(resp, "choices", None)
            if not isinstance(choices, (list, tuple)) or not choices:
                return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keine Auswahl.")
            msg, finish = getattr(choices[0], "message", None), getattr(choices[0], "finish_reason", None)
            raw_calls = getattr(msg, "tool_calls", None) or []
            if msg is None or not isinstance(raw_calls, (list, tuple)):
                return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keine Nachricht.")
            if finish == "length":
                return done(False, ProviderError.LIMIT, "Die Antwort wurde abgeschnitten, bevor eine Datei fertig war.")
            if finish not in KNOWN_FINISH:
                return done(False, ProviderError.OTHER, f"Die Antwort der API endete aus einem unbekannten Grund ({_word(finish)}).")
            if not raw_calls:
                return done(True)
            calls = []
            for c in raw_calls:
                fn = getattr(c, "function", None)
                call_id = getattr(c, "id", None)
                if fn is None or not isinstance(call_id, str):
                    return done(False, ProviderError.OTHER, "Ein Werkzeugaufruf der API war unvollständig.")
                calls.append((call_id, getattr(fn, "name", None), getattr(fn, "arguments", None)))
            content = getattr(msg, "content", None)
            messages.append({"role": "assistant", "content": content if isinstance(content, str) else "", "tool_calls": [
                {"id": i, "type": "function", "function": {"name": n if isinstance(n, str) else "",
                                                           "arguments": a if isinstance(a, str) else "{}"}}
                for i, n, a in calls]})
            for call_id, name, arguments in calls:
                if arguments is None or arguments == "":
                    arguments = "{}"
                try:
                    if not isinstance(arguments, str):
                        raise ValueError
                    args = json.loads(arguments)
                except (ValueError, RecursionError):
                    shown = arguments if isinstance(arguments, str) else type(arguments).__name__
                    text, is_error, args = json.dumps({"INVALID_JSON": shown[:SHOWN_ARGUMENTS]}), True, None
                else:
                    text, is_error = file_tools.execute(task, name, args)     # unchanged: execute says what is wrong
                path = args.get("pfad") if isinstance(args, dict) else None
                state["calls"].append({"tool": name if isinstance(name, str) else None,
                                       "pfad": path[:300] if isinstance(path, str) else None, "fehler": is_error})
                messages.append({"role": "tool", "tool_call_id": call_id, "name": name if isinstance(name, str) else "",
                                 "content": text})
            cost = models.cost(model, state["in"], state["out"], self.table)
            if task.max_cost and cost is not None and cost > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten.")
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")
