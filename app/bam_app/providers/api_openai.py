"""Provider: any endpoint that speaks OpenAI's Chat Completions with tool calls.

Default is Mistral (https://api.mistral.ai/v1). A BAM-internal endpoint works the same way: set base_url and the
model names in the division profile.

Whatever the server sends or the SDK raises must not escape: every path ends in a RunResult or a Probe. The text of
an SDK exception is never passed on (it can hold the request, headers or the key); only its class name and, for an
HTTP error, the status code. Only scheme, host and port of the base URL are ever written down.

Key names: an endpoint that is neither Mistral nor Requesty uses the key name BAM_APP_CUSTOM_API_KEY unless another name
that belongs to no service is set; MISTRAL_API_KEY and REQUESTY_API_KEY are refused for it (registry.make raises).

The adapter sends only a key of its own. The openai package would otherwise fall back to OPENAI_API_KEY from the
environment and send a person's OpenAI key to Mistral or an internal host.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import time
from types import SimpleNamespace
from typing import Callable
from urllib.parse import urlsplit

from . import file_tools, models
from .base import Probe, ProviderError, RunResult, Task, as_cost, hidden_env, write_log

# The SDK is loaded at its first use, as the module attribute `openai` (None when it is not installed): importing it
# costs several seconds at every start of a worker, also while the worker only waits for an answer of the person.


def __getattr__(name: str):
    """api_openai.openai read from outside (tests read or replace it) before the first use: loaded then."""
    if name == "openai":
        return _sdk()
    raise AttributeError(name)


def _sdk():
    """The openai package (or what a test put in its place), imported once at the first use; None when missing."""
    found = globals()
    if "openai" not in found:
        try:
            import openai as sdk
        except ImportError:  # the package is only needed when this provider is used
            sdk = None
        found["openai"] = sdk
    return found["openai"]

MISTRAL = "https://api.mistral.ai/v1"
ENV_NAMES = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")   # never taken from the environment
MAX_MODELS = 2000           # ids of the model list that list_models() returns
MAX_ID = 200                # longer ids of the model list are dropped
MAX_LISTED = 100_000       # entries of the list that are looked at
PROBE_TIMEOUT = 20          # seconds; the SDK's own default would wait for minutes (and retry)
IDLE = 90                   # seconds without any data from the server: the request has stalled and is asked again
TRIES = 3                   # tries of a request that stalled or lost its connection (while time is left)
INSTALL = "Das Paket openai fehlt: python -m pip install openai"
KNOWN_FINISH = ("stop", "tool_calls", "function_call")
WORD = re.compile(r"[A-Za-z0-9_.-]{1,40}")
SHOWN_ARGUMENTS = 300       # how much of unreadable arguments goes back to the model
ALLOWED_EXTRA = ("temperature", "top_p", "max_tokens", "seed", "extra_body")   # what a setting may add to a request
OWN_FIELDS = ("model", "messages", "tools", "tool_choice", "stream", "stream_options", "n")   # fields extra_body may not carry
MAX_TURN_RESULT = 400_000   # characters of tool results that go back to the model in one turn
NAME_CHARS = 100            # tool names are cut to this length in the log
TOO_LONG = ("too long", "context length", "context window", "too many tokens", "maximum context", "context_length")
TOO_LONG_TEXT = "Die Unterhaltung mit dem Modell ist zu lang geworden."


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
    kinds = tuple(k for k in (getattr(_sdk(), n, None) for n in names) if isinstance(k, type))
    return bool(kinds) and isinstance(exc, kinds)


class Stalled(Exception):
    """The stream of an answer broke off or brought no data for IDLE seconds (its cause is not passed on)."""


class OutOfTime(Exception):
    """The time of the task ran out while an answer was still arriving."""


def _transport(exc: BaseException) -> bool:
    """An error of the HTTP layer underneath the SDK (read time-out, connection reset while the stream arrives): the SDK
    does not wrap those that happen after the answer began."""
    return any(k.__module__.split(".")[0].startswith("httpx") for k in type(exc).__mro__)


def _collect(resp, deadline: float):
    """The answer as one message. A streamed answer (an iterator of chunks) is put together: text, tool calls by their
    index, finish reason and the usage of the last chunk. An answer that is not streamed (a test double, a server that
    ignores stream) is returned as it is."""
    if hasattr(resp, "choices"):
        return resp
    text, calls, finish, usage = [], {}, None, None
    try:
        for chunk in resp:
            if time.monotonic() > deadline:
                raise OutOfTime()
            usage = getattr(chunk, "usage", None) or usage
            for choice in getattr(chunk, "choices", None) or []:
                finish = getattr(choice, "finish_reason", None) or finish
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue
                if isinstance(getattr(delta, "content", None), str):
                    text.append(delta.content)
                for piece in getattr(delta, "tool_calls", None) or []:
                    index = getattr(piece, "index", None)
                    entry = calls.setdefault(index if isinstance(index, int) else len(calls),
                                             {"id": None, "name": "", "arguments": ""})
                    if isinstance(getattr(piece, "id", None), str):
                        entry["id"] = piece.id
                    fn = getattr(piece, "function", None)
                    if isinstance(getattr(fn, "name", None), str):
                        entry["name"] += fn.name
                    if isinstance(getattr(fn, "arguments", None), str):
                        entry["arguments"] += fn.arguments
    except OutOfTime:
        raise
    except Exception as e:      # noqa: BLE001 - the stream broke off; its text is not passed on
        if _transport(e) or _is(e, "APITimeoutError", "APIConnectionError"):
            raise Stalled() from None
        raise
    finally:
        close = getattr(resp, "close", None)
        if callable(close):
            try:
                close()
            except Exception:   # noqa: BLE001
                pass
    tool_calls = [SimpleNamespace(id=c["id"], function=SimpleNamespace(name=c["name"], arguments=c["arguments"]))
                  for _, c in sorted(calls.items())] or None
    message = SimpleNamespace(content="".join(text) if text else None, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)], usage=usage)


def _field(obj, name: str):
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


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
    source = inner if inner is not None else body
    parts = [_field(source, k) for k in ("type", "message", "code")] + [getattr(exc, "code", None), getattr(exc, "message", None)]
    return any(isinstance(p, str) and any(w in p.lower() for w in TOO_LONG) for p in parts)


class ApiOpenAI:
    id = "api_openai"

    def __init__(self, overrides: dict | None = None, client=None, api_key: str | None = None, base_url: str = MISTRAL,
                 extra: dict | None = None, key_env: str | None = None):
        self.overrides, self.client, self.base_url, self.key_env = overrides, client, base_url, key_env
        self._api_key = api_key        # never logged, never shown (see __repr__)
        self.extra = extra if isinstance(extra, dict) else {}   # {tier: additional request fields}, see ALLOWED_EXTRA
        self._table = None

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {_origin(self.base_url)}>"

    @property
    def has_key(self) -> bool:
        """Whether the adapter has a key of its own."""
        return bool(self._api_key)

    @property
    def table(self) -> dict:
        if self._table is None:
            self._table = models.load()      # ValueError (German) when the table is broken: run and probe report it
        return self._table

    def _missing_key(self) -> bool:
        """Without a key of its own the adapter builds no client: the SDK would use OPENAI_API_KEY from the environment
        and send it to this endpoint. A client that was handed in brings its own key."""
        return self.client is None and not self._api_key

    def _key_text(self) -> str:
        return f"Der API-Schlüssel für {_origin(self.base_url)} fehlt (erwartet in {self.key_env or 'MISTRAL_API_KEY'})."

    def _client(self):
        if self.client is None:
            # What is not passed (organization, project) the SDK takes from the environment: so it is not there.
            with hidden_env(*ENV_NAMES):
                self.client = _sdk().OpenAI(api_key=self._api_key, base_url=self.base_url)
        return self.client

    def _options(self, **kw):
        """client.with_options(...): the SDK builds a new client for it, which reads the environment again.
        A run's requests are streamed, so their timeout is the longest wait for the next piece of data (IDLE)."""
        client = self._client()
        with hidden_env(*ENV_NAMES):
            return client.with_options(**kw)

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
            if _too_long(exc):
                return ProviderError.LIMIT, TOO_LONG_TEXT
            return ProviderError.OTHER, f"Die API meldet einen Fehler{_status(exc)} ({type(exc).__name__})."
        return ProviderError.OTHER, f"Unerwarteter Fehler bei der Anfrage an die API ({type(exc).__name__})."

    def probe(self) -> Probe:
        if _sdk() is None:
            return Probe(False, "nicht installiert", "python -m pip install openai")
        if self._missing_key():
            return Probe(False, "nicht angemeldet", self._key_text())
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
        listing = self._options(timeout=PROBE_TIMEOUT, max_retries=0).models.list()
        known = {getattr(m, "id", None) for m in (getattr(listing, "data", None) or [])}
        missing = sorted(m for m in wanted if m not in known)
        where = _origin(self.base_url)
        if missing:
            return Probe(False, "Modell unbekannt", f"{where} kennt diese Modelle nicht: {', '.join(missing)}. "
                                                    "Im Fachbereichsprofil unter llm.models eintragen.")
        return Probe(True, "bereit", where)

    def list_models(self) -> tuple[list[str], str]:
        """(the ids the endpoint's model list names, ""), or ([], a German sentence) when it cannot be asked or names none.
        Sorted, at most MAX_MODELS, only ids that are valid model names. Asked as the probe asks (same client, 20 seconds,
        no retries); the text of an exception is never passed on, only its class."""
        if _sdk() is None:
            return [], INSTALL
        if self._missing_key():
            return [], self._key_text()
        where = _origin(self.base_url)
        try:
            listing = self._options(timeout=PROBE_TIMEOUT, max_retries=0).models.list()
            found = {i for i in (getattr(m, "id", None) for m in itertools.islice(getattr(listing, "data", None) or [], MAX_LISTED))
                     if isinstance(i, str) and len(i) <= MAX_ID and models.MODEL_NAME.fullmatch(i)}
        except Exception as e:      # noqa: BLE001 - the text of an SDK exception may hold the key
            return [], f"Die Modellliste von {where} ließ sich nicht abfragen ({type(e).__name__})."
        if not found:
            return [], f"{where} nennt keine verwendbaren Modelle."
        return sorted(found)[:MAX_MODELS], ""

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if _sdk() is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, INSTALL)
        if self._missing_key():
            return RunResult(False, ProviderError.NOT_LOGGED_IN, self._key_text())
        try:
            model = models.model_for(self.id, task.tier, self.overrides, self.table)
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        except Exception as e:      # noqa: BLE001
            return RunResult(False, ProviderError.OTHER, f"Die Modelltabelle ließ sich nicht verwenden ({type(e).__name__}).")
        if model is None:
            return RunResult(False, ProviderError.OTHER, "Für diese Stufe ist kein Modell festgelegt.")
        # reported: the sum of the costs the endpoint named (only for a model without a price, see _reported_cost);
        # counted: what those turns count for the limit, each at least its tokens at the cheapest price of the table;
        # rin/rout: the tokens of those turns; plain: the turns that were billed without a figure of the endpoint
        state = {"in": 0, "out": 0, "last_in": 0, "calls": [], "ignored": [], "reported": 0.0, "counted": 0.0, "rin": 0, "rout": 0,
                 "plain": 0, "turns": 0}
        log = task.workdir / "anbieter.json"

        def bound() -> float:
            """The cost for the limit: the figures of the endpoint where it named them (model without a price), and for
            the rest the price of the model or, without one, the highest price of the table."""
            return state["counted"] + models.cost_bound(model, state["in"] - state["rin"], state["out"] - state["rout"], self.table)

        def done(ok: bool, error: ProviderError | None = None, message: str = "") -> RunResult:
            by_provider = state["turns"] > 0 and state["plain"] == 0
            cost = round(state["reported"], 6) if by_provider else models.cost(model, state["in"], state["out"], self.table)
            entry = {"model": model, "base_url": _origin(self.base_url), "input_tokens": state["in"],
                     "output_tokens": state["out"], "cost_usd": cost, "calls": state["calls"], "message": message}
            if by_provider:
                entry["kosten"] = "laut Anbieter"
            elif cost is None:
                entry["hinweis"] = (f"Kein Preis für {model}. Für die Kostengrenze gilt der höchste Preis der Tabelle; "
                                    "die Kosten selbst sind unbekannt.")
            if state.get("repeated"):
                entry["wiederholt"] = state["repeated"]      # requests that got no answer and were asked once more
            if state["ignored"]:
                entry["einstellung"] = "nicht erlaubte Einstellung: " + ", ".join(state["ignored"])
            try:
                path = write_log(task, json.dumps(entry, ensure_ascii=False, indent=1))
            except Exception:       # noqa: BLE001 - the log is a convenience; its failure must not hide the result
                path = None
            return RunResult(ok, error, message, cost, path or (log if log.is_file() else None), cost_by_provider=by_provider)

        try:
            return self._loop(task, model, state, bound, done)
        except Exception as e:      # noqa: BLE001 - nothing escapes run(); the text of an exception is not passed on
            kind, text = self._classify(e)
            return done(False, kind, text)

    def _reported_cost(self, model: str, usage) -> float | None:
        """The cost (USD) the endpoint names in usage.cost, only for a model that has no price in the table: a number that
        is finite, greater than 0 and at most as_cost's bound. Anything else (a cost of 0 as well: a request that used
        tokens was not free) is None, and the turn is counted as before at the highest price of the table."""
        if usage is None or models.cost(model, 0, 0, self.table) is not None:
            return None
        value = as_cost(_field(usage, "cost"))
        return value if value is not None and value > 0 else None

    def _limit_reason(self, model: str, state: dict) -> str:
        """For a model without a price: one sentence on how its rounds were counted for the limit, so that "überschritten"
        next to a lower figure of the endpoint is understandable. Nothing for a model with a price."""
        if models.cost(model, 0, 0, self.table) is not None:
            return ""
        if state["turns"] > 0:
            return (" Für ein Modell ohne Preis in der Tabelle der App zählt jede Runde für die Grenze mindestens zum "
                    "niedrigsten Preis der Tabelle.")
        return (" Für ein Modell ohne Preis in der Tabelle der App zählt jede Runde für die Grenze zum höchsten Preis "
                "der Tabelle.")

    def _tier_extra(self, tier: str, state: dict) -> dict:
        """The additional request fields the settings name for this tier: only ALLOWED_EXTRA, the rest is named in the log."""
        wanted = self.extra.get(tier)
        wanted = wanted if isinstance(wanted, dict) else {}
        state["ignored"] = sorted({str(k)[:40] for k in wanted if k not in ALLOWED_EXTRA})
        kept = {k: v for k, v in wanted.items() if k in ALLOWED_EXTRA}
        if "extra_body" in kept:       # raw fields of the request: the ones the adapter owns may not be replaced
            body = kept["extra_body"]
            if isinstance(body, dict):
                state["ignored"] += sorted(f"extra_body.{str(k)[:40]}" for k in body if k in OWN_FIELDS or not isinstance(k, str))
                kept["extra_body"] = {k: v for k, v in body.items() if isinstance(k, str) and k not in OWN_FIELDS}
            else:
                state["ignored"].append("extra_body")
                del kept["extra_body"]
        return kept

    def _loop(self, task: Task, model: str, state: dict, bound, done) -> RunResult:
        tools = [{"type": "function", "function": {"name": s["name"], "description": s["description"], "parameters": s["parameters"]}}
                 for s in file_tools.SCHEMAS]
        messages: list = [{"role": "system", "content": file_tools.SYSTEM}, {"role": "user", "content": file_tools.kickoff(task)}]
        extra = self._tier_extra(task.tier, state)
        deadline = time.monotonic() + task.time_limit
        timeout_text = f"Die Zeitgrenze von {task.time_limit} Sekunden ist erreicht."
        for _turn in range(task.max_turns):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return done(False, ProviderError.TIMEOUT, timeout_text)
            if task.max_cost and bound() > task.max_cost:
                return done(False, ProviderError.LIMIT, f"Die Grenze für Kosten ({task.max_cost} USD) ist überschritten."
                            + self._limit_reason(model, state))
            # The answer is streamed: a working server sends data within seconds, however long the answer becomes, so a
            # server that sends nothing for IDLE seconds has stalled, and the request is asked again, at most TRIES
            # times while time is left (first real start, 2026-11-27: the router answered most runs in seconds and some
            # not at all for the whole five minutes; unstreamed, a stall could not be told from a long answer).
            resp, tries = None, 0
            while resp is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return done(False, ProviderError.TIMEOUT, timeout_text)
                tries += 1
                try:
                    stream = self._options(timeout=min(remaining, IDLE), max_retries=0).chat.completions.create(
                        model=model, messages=messages, tools=tools, tool_choice="auto", stream=True,
                        stream_options={"include_usage": True}, **extra)
                    resp = _collect(stream, deadline)
                except OutOfTime:
                    return done(False, ProviderError.TIMEOUT, timeout_text)
                except Exception as e:      # noqa: BLE001 - mapped by class; the text of an SDK exception is not passed on
                    lost = isinstance(e, Stalled) or _is(e, "APITimeoutError", "APIConnectionError") or _transport(e)
                    if not _is(e, "AuthenticationError", "PermissionDeniedError", "RateLimitError", "APIStatusError"):
                        # a stall, a lost connection: the request was sent and may have been billed (as the Anthropic
                        # adapter counts it): the input of the last answer and the largest answer that was allowed
                        body = extra.get("extra_body") if isinstance(extra.get("extra_body"), dict) else {}
                        state["in"] += state["last_in"]
                        state["out"] += _count(extra.get("max_tokens", body.get("max_tokens")))
                        state["plain"] += 1
                    if lost and tries < TRIES and not (task.max_cost and bound() > task.max_cost):
                        state["repeated"] = state.get("repeated", 0) + 1
                        continue
                    if lost and _is(e, "APIConnectionError") and not _is(e, "APITimeoutError"):
                        return done(False, ProviderError.OTHER,
                                    f"Keine Verbindung zu {_origin(self.base_url)} (nach {tries} Versuchen).")
                    if lost:
                        if tries == 1:
                            return done(False, ProviderError.TIMEOUT, "Die API hat nicht rechtzeitig geantwortet.")
                        return done(False, ProviderError.TIMEOUT,
                                    f"{_origin(self.base_url)} hat auf {tries} Versuche nicht geantwortet (Modell {model}). "
                                    "Das liegt meist am Anbieter: bitte später erneut versuchen oder ein anderes Modell wählen.")
                    kind, text = self._classify(e)
                    return done(False, kind, text)
            usage = getattr(resp, "usage", None)
            state["last_in"] = _count(getattr(usage, "prompt_tokens", None))
            state["in"] += state["last_in"]
            state["out"] += _count(getattr(usage, "completion_tokens", None))
            reported = self._reported_cost(model, usage)
            if reported is None:
                state["plain"] += 1
            else:
                turn_out = _count(getattr(usage, "completion_tokens", None))
                state["reported"] += reported
                state["counted"] += max(reported, models.cost_floor(state["last_in"], turn_out, self.table))
                state["rin"] += state["last_in"]
                state["rout"] += turn_out
                state["turns"] += 1
            choices = getattr(resp, "choices", None)
            if not isinstance(choices, (list, tuple)) or not choices:
                return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keine Auswahl.")
            msg, finish = getattr(choices[0], "message", None), getattr(choices[0], "finish_reason", None)
            raw_calls = getattr(msg, "tool_calls", None) or []
            if msg is None or not isinstance(raw_calls, (list, tuple)):
                return done(False, ProviderError.OTHER, "Die Antwort der API enthielt keine Nachricht.")
            if finish is None:      # some servers send none: the calls say what it was
                finish = "tool_calls" if raw_calls else "stop"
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
                {"id": i, "type": "function", "function": {"name": n if isinstance(n, str) else "", "arguments": self._wire(a)}}
                for i, n, a in calls]})
            size, out_of_time = 0, False
            for call_id, name, arguments in calls:
                args = None
                if out_of_time or time.monotonic() >= deadline:      # no further call once the time is up
                    out_of_time, text, is_error = True, "Die Zeitgrenze der Aufgabe ist erreicht.", True
                else:
                    text, is_error, args = self._run_call(task, name, arguments)
                    if size + len(text) > MAX_TURN_RESULT:
                        text, is_error = "Zu viele Ausgaben in einer Runde; bitte weniger Dateien auf einmal lesen.", True
                    size += len(text)
                path = args.get("pfad") if isinstance(args, dict) else None
                state["calls"].append({"tool": name[:NAME_CHARS] if isinstance(name, str) else None,
                                       "pfad": path[:300] if isinstance(path, str) else None, "fehler": is_error})
                messages.append({"role": "tool", "tool_call_id": call_id, "name": name if isinstance(name, str) else "",
                                 "content": text})
            if out_of_time:
                return done(False, ProviderError.TIMEOUT, timeout_text)
        return done(False, ProviderError.LIMIT, f"Die Grenze von {task.max_turns} Runden ist erreicht.")

    @staticmethod
    def _wire(arguments) -> str:
        """The arguments of a call as the string that goes back to the server."""
        if isinstance(arguments, str):
            return arguments
        try:
            return json.dumps(arguments, ensure_ascii=False) if arguments is not None else "{}"
        except (TypeError, ValueError, RecursionError):
            return "{}"

    @staticmethod
    def _run_call(task: Task, name, arguments) -> tuple[str, bool, object]:
        """(text, is_error, parsed arguments). A string is parsed as JSON; an object that some servers send instead of
        a string is handed to execute as it is. Whatever it is, execute reports what is wrong."""
        if arguments is None or arguments == "":
            arguments = "{}"
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except (ValueError, RecursionError):
                return json.dumps({"INVALID_JSON": arguments[:SHOWN_ARGUMENTS]}), True, None
        text, is_error = file_tools.execute(task, name, arguments)
        return text, is_error, arguments
