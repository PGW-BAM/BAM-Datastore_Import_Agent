import json
from types import SimpleNamespace as NS

import pytest
import stubs

from bam_app.providers import api_anthropic
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.base import ProviderError


def use(name, args, uid="tu_1"):
    return NS(type="tool_use", id=uid, name=name, input=args)


def text(t="fertig"):
    return NS(type="text", text=t)


def reply(content, stop="end_turn", inp=1000, out=100, **extra):
    return NS(content=content, stop_reason=stop, usage=NS(input_tokens=inp, output_tokens=out), stop_details=None, **extra)


class Stream:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        if isinstance(self.response, Exception):
            raise self.response
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.response


class Client:
    """Fake anthropic.Anthropic: plays the given responses and records every request."""

    def __init__(self, *responses, known=True, stream=Stream):
        self.responses, self.requests, self.known, self.stream = list(responses), [], known, stream
        self.messages = NS(stream=lambda **kw: self._next("plain", kw))
        self.beta = NS(messages=NS(stream=lambda **kw: self._next("beta", kw)))
        self.models = NS(retrieve=self._retrieve)

    def with_options(self, **kw):
        self.options = kw
        return self

    def _next(self, path, kw):
        self.requests.append({**kw, "path": path, "messages": list(kw["messages"])})
        return self.stream(self.responses.pop(0))

    def _retrieve(self, model):
        if not self.known:
            raise api_anthropic.anthropic.NotFoundError("unknown")
        if isinstance(self.known, Exception):
            raise self.known
        return NS(id=model)


@pytest.fixture(autouse=True)
def no_base_url_in_env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)


@pytest.fixture(autouse=True)
def sdk(monkeypatch):
    """The adapter imports the anthropic package lazily. Tests put a stand-in with the error classes in its place."""

    class E(Exception):
        pass

    names = ("AuthenticationError", "PermissionDeniedError", "NotFoundError", "RateLimitError", "APITimeoutError",
             "APIConnectionError", "APIStatusError")
    fake = NS(**{n: type(n, (E,), {}) for n in names})
    monkeypatch.setattr(api_anthropic, "anthropic", fake)
    return fake


def test_tool_loop_writes_the_file(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([use("lies", {"pfad": "AUFGABE.md"})], "tool_use"),
                    reply([text("ich schreibe"), use("schreibe", {"pfad": "out/prd.md", "inhalt": "# PRD\n"}, "tu_2")], "tool_use"),
                    reply([text()]))
    r = ApiAnthropic(client=client).run(task)
    assert r.ok and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n" and r.log.is_file()
    assert r.cost == pytest.approx(3 * (1000 / 1e6 * 2.0 + 100 / 1e6 * 10.0))
    first = client.requests[0]
    assert first["model"] == "claude-sonnet-5-5" and first["max_tokens"] == 64000 and first["path"] == "beta"
    assert first["thinking"] == {"type": "adaptive"} and first["output_config"] == {"effort": "medium"}
    assert first["fallbacks"] == "default" and first["betas"] == ["server-side-fallback-2026-07-01"]
    assert first["cache_control"] == {"type": "ephemeral"} and "Dateiwerkzeug" in first["system"]
    assert [t["name"] for t in first["tools"]] == ["liste", "lies", "suche", "schreibe"]
    assert all(t["eager_input_streaming"] is True and "input_schema" in t for t in first["tools"])
    assert not {"temperature", "tool_choice"} & first.keys()
    assert first["messages"][0]["content"].startswith("# Aufgabe: prd")
    second = client.requests[1]["messages"]
    assert second[1]["role"] == "assistant" and second[2]["content"][0]["type"] == "tool_result"
    assert second[2]["content"][0]["tool_use_id"] == "tu_1" and "Schreiben Sie out/prd.md." in second[2]["content"][0]["content"]
    logged = json.loads(r.log.read_text(encoding="utf-8"))
    assert logged["calls"] == [{"tool": "lies", "pfad": "AUFGABE.md", "fehler": False},
                               {"tool": "schreibe", "pfad": "out/prd.md", "fehler": False}]
    assert "# PRD" not in r.log.read_text(encoding="utf-8")        # no file content in the log


def test_haiku_gets_no_fallback_and_low_effort(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path, tier="leicht"))
    first = client.requests[0]
    assert first["model"] == "claude-haiku-5-5" and first["path"] == "plain" and "fallbacks" not in first
    assert first["output_config"] == {"effort": "low"}


def test_a_refused_tool_call_goes_back_as_an_error(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([use("schreibe", {"pfad": "out/geheim.md", "inhalt": "x"}), use("lies", {"pfad": "../x"}, "tu_2")], "tool_use"),
                    reply([text()]))
    assert ApiAnthropic(client=client).run(task).ok
    results = client.requests[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["tu_1", "tu_2"] and all(r["is_error"] for r in results)
    assert not (task.out / "geheim.md").exists()


def test_limits(tmp_path):
    endless = [reply([use("liste", {})], "tool_use") for _ in range(40)]
    r = ApiAnthropic(client=Client(*endless)).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "Runden" in r.message
    costly = [reply([use("liste", {})], "tool_use", inp=900_000, out=10_000) for _ in range(5)]
    r = ApiAnthropic(client=Client(*costly)).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and r.cost > 2.0
    r = ApiAnthropic(client=Client(reply([text()]))).run(stubs.task(tmp_path, time_limit=0))
    assert r.error is ProviderError.TIMEOUT


def test_cut_off_and_refused_answers_run_no_tools(tmp_path):
    task = stubs.task(tmp_path)
    cut = reply([use("schreibe", {"pfad": "out/prd.md", "inhalt": "halb"})], "max_tokens")
    r = ApiAnthropic(client=Client(cut)).run(task)
    assert r.error is ProviderError.LIMIT and not (task.out / "prd.md").exists()
    refused = reply([use("schreibe", {"pfad": "out/prd.md", "inhalt": "x"})], "refusal")
    r = ApiAnthropic(client=Client(refused)).run(task)
    assert r.error is ProviderError.OTHER and "abgelehnt" in r.message and not (task.out / "prd.md").exists()


def test_after_a_fallback_only_text_before_the_switch_is_sent_back(tmp_path):
    switch = NS(type="fallback")
    content = [NS(type="thinking", thinking=""), text("vorher"), use("liste", {}, "alt"), switch, use("liste", {}, "neu")]
    client = Client(reply(content, "tool_use"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok
    sent = client.requests[1]["messages"]
    assert [b.type for b in sent[1]["content"]] == ["text", "fallback", "tool_use"]
    assert [r["tool_use_id"] for r in sent[2]["content"]] == ["neu"]


def test_unreadable_tool_input_repeats_the_request(tmp_path):
    client = Client(ValueError("partial json"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok and len(client.requests) == 2
    assert client.requests[0]["messages"] == client.requests[1]["messages"]


def test_api_errors_become_plain_reasons(tmp_path, sdk):
    for exc, kind in ((sdk.AuthenticationError("x"), ProviderError.NOT_LOGGED_IN), (sdk.PermissionDeniedError("x"), ProviderError.NOT_LOGGED_IN),
                      (sdk.RateLimitError("x"), ProviderError.LIMIT), (sdk.APITimeoutError("x"), ProviderError.TIMEOUT),
                      (sdk.APIConnectionError("x"), ProviderError.OTHER), (sdk.APIStatusError("x"), ProviderError.OTHER)):
        assert ApiAnthropic(client=Client(exc)).run(stubs.task(tmp_path)).error is kind, type(exc).__name__


def test_custom_endpoint_gets_the_plain_request(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client, base_url="https://llm.intern.example").run(stubs.task(tmp_path))
    first = client.requests[0]
    assert first["path"] == "plain" and "fallbacks" not in first and "eager_input_streaming" not in first["tools"][0]


def test_probe(sdk):
    assert ApiAnthropic(client=Client()).probe().ready
    p = ApiAnthropic(client=Client(known=False)).probe()
    assert not p.ready and "claude-haiku-5-5" in p.detail


# --- additions: cost with caching, hostile server data, exceptions, key, time ---------------------------------------

def test_cache_tokens_are_priced_as_the_api_bills_them(tmp_path):
    usage = NS(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=2000, cache_read_input_tokens=3000)
    r = ApiAnthropic(client=Client(NS(content=[text()], stop_reason="end_turn", usage=usage))).run(stubs.task(tmp_path))
    weighted = 1000 + 1.25 * 2000 + 0.1 * 3000          # a cache write costs 1.25 times the input price, a read 0.1 times
    assert r.ok and r.cost == pytest.approx(weighted / 1e6 * 2.0 + 100 / 1e6 * 10.0, abs=1e-4)
    logged = json.loads(r.log.read_text(encoding="utf-8"))
    assert (logged["input_tokens"], logged["cache_creation_input_tokens"], logged["cache_read_input_tokens"]) == (1000, 2000, 3000)


def test_cost_uses_the_model_that_answered(tmp_path):
    r = ApiAnthropic(client=Client(reply([text()], model="claude-opus-5-5"))).run(stubs.task(tmp_path))
    assert r.cost == pytest.approx(1000 / 1e6 * 4.0 + 100 / 1e6 * 20.0)
    r = ApiAnthropic(client=Client(reply([text()], model=""))).run(stubs.task(tmp_path))      # empty: the requested model
    assert r.cost == pytest.approx(1000 / 1e6 * 2.0 + 100 / 1e6 * 10.0)
    r = ApiAnthropic(client=Client(reply([text()], model=42))).run(stubs.task(tmp_path))
    assert r.cost == pytest.approx(1000 / 1e6 * 2.0 + 100 / 1e6 * 10.0)


def test_unknown_price_means_unknown_cost_but_the_limit_still_holds(tmp_path):
    pausing = [reply([text()], "pause_turn", inp=900_000, out=10_000, model="claude-neu-9") for _ in range(5)]
    client = Client(*pausing)
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and r.cost is None and len(client.requests) == 1   # at the top price one turn is over 2 USD
    assert "claude-neu-9" in json.loads(r.log.read_text(encoding="utf-8"))["hinweis"]
    ok = ApiAnthropic(client=Client(reply([text()], model="claude-neu-9"))).run(stubs.task(tmp_path))
    assert ok.ok and ok.cost is None


@pytest.mark.parametrize("usage", [None, NS(), NS(input_tokens=None, output_tokens=None, cache_read_input_tokens=None),
                                   NS(input_tokens="viel", output_tokens=float("nan"), cache_creation_input_tokens=-5),
                                   NS(input_tokens=True, output_tokens=[])])
def test_unusable_usage_counts_as_zero(tmp_path, usage):
    r = ApiAnthropic(client=Client(NS(content=[text()], stop_reason="end_turn", usage=usage))).run(stubs.task(tmp_path))
    assert r.ok and r.cost == 0.0


def test_the_input_of_a_tool_call_reaches_execute_unchanged(tmp_path):
    for bad in (None, "text", ["a"], 7):
        client = Client(reply([use("lies", bad)], "tool_use"), reply([text()]))
        assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok
        result = client.requests[1]["messages"][2]["content"][0]
        assert result["is_error"] and "passt nicht" in result["content"]


def test_a_tool_name_that_is_no_string_is_reported_to_the_model(tmp_path):
    client = Client(reply([use(["liste"], {})], "tool_use"), reply([text()]))
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path))
    assert r.ok and client.requests[1]["messages"][2]["content"][0]["is_error"]
    assert json.loads(r.log.read_text(encoding="utf-8"))["calls"] == [{"tool": None, "pfad": None, "fehler": True}]


@pytest.mark.parametrize("response, kind", [
    (NS(stop_reason="end_turn", usage=None), ProviderError.OTHER),                        # no content at all
    (NS(content=None, stop_reason="end_turn", usage=None), ProviderError.OTHER),
    (NS(content="text", stop_reason="end_turn", usage=None), ProviderError.OTHER),
    (reply([text()], stop=None), ProviderError.OTHER),                                    # a stream that ended early
    (reply([text()], stop="was_neues"), ProviderError.OTHER),
    (reply([text()], stop={"a": 1}), ProviderError.OTHER),
    (reply([text()], stop="model_context_window_exceeded"), ProviderError.LIMIT),
    (reply([use("liste", {}, None)], "tool_use"), ProviderError.OTHER),                   # a call without an id
])
def test_odd_answers_end_in_a_result(tmp_path, response, kind):
    r = ApiAnthropic(client=Client(response)).run(stubs.task(tmp_path))
    assert r.error is kind and r.message and not r.ok
    assert r.log.is_file()


def test_a_block_without_a_type_is_no_call(tmp_path):
    assert ApiAnthropic(client=Client(reply([NS()], "tool_use"))).run(stubs.task(tmp_path)).ok


def test_an_early_end_of_the_stream_is_a_result(tmp_path):
    class Broken(Stream):
        def get_final_message(self):
            raise RuntimeError("stream ended early GEHEIM-KEY-123")
    r = ApiAnthropic(client=Client(reply([text()]), stream=Broken)).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "RuntimeError" in r.message and "GEHEIM" not in r.message


def test_sdk_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(api_anthropic, "anthropic", None)
    r = ApiAnthropic(client=Client()).run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_INSTALLED and "python -m pip install anthropic" in r.message
    p = ApiAnthropic(client=Client()).probe()
    assert not p.ready and p.state == "nicht installiert" and "pip install anthropic" in p.detail


def test_a_broken_model_table_or_name_is_a_result_not_an_exception(tmp_path):
    r = ApiAnthropic(overrides={"api_anthropic": {"mittel": "--evil"}}, client=Client()).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "--evil" in r.message
    p = ApiAnthropic(overrides={"api_anthropic": {"leicht": "--evil"}}, client=Client()).probe()
    assert not p.ready and "--evil" in p.detail


def test_exceptions_of_any_kind_stay_inside(tmp_path):
    for exc in (RuntimeError("x"), KeyError("k"), TypeError("t")):
        r = ApiAnthropic(client=Client(exc)).run(stubs.task(tmp_path))
        assert r.error is ProviderError.OTHER and type(exc).__name__ in r.message
    boom = Client(reply([text()]))
    boom.with_options = lambda **kw: (_ for _ in ()).throw(OSError("kaputt"))
    assert ApiAnthropic(client=boom).run(stubs.task(tmp_path)).error is ProviderError.OTHER


def test_probe_maps_errors(sdk):
    for exc, state in ((sdk.AuthenticationError("x"), "nicht angemeldet"), (sdk.APIConnectionError("x"), "nicht erreichbar"),
                       (sdk.APITimeoutError("x"), "nicht erreichbar"), (sdk.APIStatusError("x"), "nicht prüfbar"),
                       (RuntimeError("x"), "nicht prüfbar")):
        p = ApiAnthropic(client=Client(known=exc)).probe()
        assert not p.ready and p.state == state, type(exc).__name__


def test_the_key_is_nowhere(tmp_path, sdk):
    key = "GEHEIM-KEY-123"
    task = stubs.task(tmp_path)
    for exc in (sdk.AuthenticationError(key), sdk.RateLimitError(key), sdk.APITimeoutError(key), sdk.APIConnectionError(key),
                sdk.APIStatusError(key), RuntimeError(key)):
        adapter = ApiAnthropic(client=Client(exc), api_key=key)
        r = adapter.run(task)
        assert key not in r.message and key not in repr(adapter) and key not in r.log.read_text(encoding="utf-8")
        p = ApiAnthropic(client=Client(known=exc), api_key=key).probe()
        assert key not in p.state + p.detail + p.version
    assert key not in (task.workdir / "anbieter.json").read_text(encoding="utf-8")


def test_the_time_limit_is_looked_at_while_an_answer_streams(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(api_anthropic, "time", NS(monotonic=lambda: clock[0]))

    class Slow(Stream):
        def __iter__(self):
            for _ in range(10):
                clock[0] += 20                  # a server that sends very slowly
                yield NS(type="content_block_delta")

        current_message_snapshot = NS(usage=NS(input_tokens=5000, output_tokens=700))

    client = Client(reply([use("liste", {})], "tool_use", inp=900_000, out=10_000), reply([text()]), stream=Slow)
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path, time_limit=50))
    assert r.error is ProviderError.TIMEOUT and "Zeitgrenze" in r.message and len(client.requests) == 1
    assert r.cost == pytest.approx(5000 / 1e6 * 2.0 + 700 / 1e6 * 10.0)     # the cut turn counts as far as it was seen
