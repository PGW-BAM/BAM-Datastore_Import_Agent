import json
from types import SimpleNamespace as NS

import pytest
import stubs

from bam_app.providers import api_openai
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import ProviderError


def call(name, args, cid="c1"):
    return NS(id=cid, function=NS(name=name, arguments=args if isinstance(args, str) else json.dumps(args)))


def reply(calls=None, content="fertig", finish=None, inp=1000, out=100):
    finish = finish or ("tool_calls" if calls else "stop")
    return NS(choices=[NS(message=NS(content=content, tool_calls=calls), finish_reason=finish)],
              usage=NS(prompt_tokens=inp, completion_tokens=out))


class Client:
    def __init__(self, *responses, model_ids=("mistral-small-latest", "mistral-large-4-0")):
        self.responses, self.requests = list(responses), []
        self.chat = NS(completions=NS(create=self._create))
        self.models = NS(list=lambda: NS(data=[NS(id=m) for m in model_ids]))

    def with_options(self, **kw):
        return self

    def _create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def sdk(monkeypatch):
    class E(Exception):
        pass

    names = ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "APITimeoutError", "APIConnectionError", "APIStatusError")
    fake = NS(**{n: type(n, (E,), {}) for n in names})
    monkeypatch.setattr(api_openai, "openai", fake)
    return fake


def test_tool_loop_writes_the_file(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([call("suche", {"muster": "out/"})]),
                    reply([call("schreibe", {"pfad": "out/prd.md", "inhalt": "# PRD\n"}, "c2")], content=None),
                    reply())
    r = ApiOpenAI(client=client).run(task)
    assert r.ok and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n" and r.cost is None
    first = client.requests[0]
    assert first["model"] == "mistral-large-4-0" and first["tool_choice"] == "auto"
    assert first["messages"][0]["role"] == "system" and first["messages"][1]["content"].startswith("# Aufgabe: prd")
    assert first["tools"][3] == {"type": "function", "function": {"name": "schreibe", "description": first["tools"][3]["function"]["description"],
                                                                    "parameters": first["tools"][3]["function"]["parameters"]}}
    second = client.requests[1]["messages"]
    assert second[2]["role"] == "assistant" and second[2]["tool_calls"][0] == {"id": "c1", "type": "function", "function": {"name": "suche", "arguments": '{"muster": "out/"}'}}
    assert second[3]["role"] == "tool" and second[3]["tool_call_id"] == "c1" and second[3]["name"] == "suche"
    assert client.requests[2]["messages"][4]["content"] == ""          # an assistant turn without text goes back as ""
    logged = json.loads(r.log.read_text(encoding="utf-8"))
    assert logged["calls"] == [{"tool": "suche", "pfad": None, "fehler": False}, {"tool": "schreibe", "pfad": "out/prd.md", "fehler": False}]
    assert "# PRD" not in r.log.read_text(encoding="utf-8") and logged["base_url"] == "https://api.mistral.ai"


def test_broken_arguments_and_refused_paths_go_back_as_errors(tmp_path):
    task = stubs.task(tmp_path)
    client = Client(reply([call("schreibe", '{"pfad": "out/prd.md", "inhalt": "abgeschn'), call("lies", {"pfad": "../x"}, "c2")]), reply())
    assert ApiOpenAI(client=client).run(task).ok
    tool_msgs = [m for m in client.requests[1]["messages"] if m["role"] == "tool"]
    assert "INVALID_JSON" in tool_msgs[0]["content"] and "nur Pfade im Arbeitsordner" in tool_msgs[1]["content"]
    assert not (task.out / "prd.md").exists()


def test_limits(tmp_path):
    r = ApiOpenAI(client=Client(*[reply([call("liste", {})]) for _ in range(40)])).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "Runden" in r.message
    r = ApiOpenAI(client=Client(reply([call("schreibe", {"pfad": "out/prd.md", "inhalt": "x"})], finish="length"))).run(stubs.task(tmp_path))
    assert r.error is ProviderError.LIMIT and "abgeschnitten" in r.message
    assert ApiOpenAI(client=Client(reply())).run(stubs.task(tmp_path, time_limit=0)).error is ProviderError.TIMEOUT


def test_api_errors(tmp_path, sdk):
    for exc, kind in ((sdk.AuthenticationError("x"), ProviderError.NOT_LOGGED_IN), (sdk.RateLimitError("x"), ProviderError.LIMIT),
                      (sdk.APITimeoutError("x"), ProviderError.TIMEOUT), (sdk.APIConnectionError("x"), ProviderError.OTHER),
                      (sdk.APIStatusError("x"), ProviderError.OTHER)):
        assert ApiOpenAI(client=Client(exc, exc, exc)).run(stubs.task(tmp_path)).error is kind, type(exc).__name__


def test_extra_request_fields_per_tier(tmp_path):
    client = Client(reply())
    ApiOpenAI(client=client, extra={"schwer": {"extra_body": {"reasoning_effort": "high"}}}).run(stubs.task(tmp_path, tier="schwer"))
    assert client.requests[0]["extra_body"] == {"reasoning_effort": "high"}
    client = Client(reply())
    ApiOpenAI(client=client, extra={"schwer": {"extra_body": {"reasoning_effort": "high"}}}).run(stubs.task(tmp_path))
    assert "extra_body" not in client.requests[0]


def test_probe_checks_the_model_list_of_the_endpoint(sdk):
    assert ApiOpenAI(client=Client()).probe().ready
    p = ApiOpenAI(client=Client(model_ids=("mistral-large-4-0",))).probe()
    assert not p.ready and p.state == "Modell unbekannt" and "mistral-small-latest" in p.detail
    p = ApiOpenAI(client=Client(), overrides={"api_openai": {"leicht": "gibt-es-nicht"}}).probe()
    assert "gibt-es-nicht" in p.detail


# --- additions: hostile server data, exceptions, key, unknown price --------------------------------------------------

@pytest.mark.parametrize("usage", [None, NS(), NS(prompt_tokens=None, completion_tokens=None),
                                   NS(prompt_tokens="viel", completion_tokens=float("nan")), NS(prompt_tokens=-3, completion_tokens=True)])
def test_unusable_usage_counts_as_zero(tmp_path, usage):
    r = reply()
    r.usage = usage
    out = ApiOpenAI(client=Client(r)).run(stubs.task(tmp_path))
    assert out.ok
    log = json.loads(out.log.read_text(encoding="utf-8"))
    assert log["input_tokens"] == 0 and log["output_tokens"] == 0


def test_the_arguments_of_a_call_reach_execute_unchanged(tmp_path):
    for bad in ("null", "[1]", "7", '"text"'):
        client = Client(reply([call("lies", bad)]), reply())
        assert ApiOpenAI(client=client).run(stubs.task(tmp_path)).ok
        msg = [m for m in client.requests[1]["messages"] if m["role"] == "tool"][0]
        assert "passt nicht" in msg["content"], bad


def test_odd_arguments_and_names_are_reported_to_the_model(tmp_path):
    odd = [NS(id="a", function=NS(name="lies", arguments={"pfad": "x"})), NS(id="b", function=NS(name=["liste"], arguments="{}")),
           NS(id="c", function=NS(name="liste", arguments=None)), NS(id="d", function=NS(name="liste", arguments="[" * 100000))]
    client = Client(reply(odd), reply())
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path))
    assert r.ok
    tool_msgs = [m for m in client.requests[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["a", "b", "c", "d"]
    assert "INVALID_JSON" not in tool_msgs[0]["content"] and "gibt es nicht" in tool_msgs[1]["content"]   # an object is used as it is
    assert not tool_msgs[2]["content"].startswith("Der Aufruf")      # no arguments means {}: the listing runs
    assert len(tool_msgs[3]["content"]) < 1000
    assert all(isinstance(m["name"], str) for m in tool_msgs)


@pytest.mark.parametrize("response, kind", [
    (NS(choices=None, usage=None), ProviderError.OTHER),
    (NS(choices=[], usage=None), ProviderError.OTHER),
    (NS(usage=None), ProviderError.OTHER),
    (NS(choices=[NS(finish_reason="stop")], usage=None), ProviderError.OTHER),             # no message
    (reply(finish="was_neues"), ProviderError.OTHER),
    (reply(finish="content_filter"), ProviderError.OTHER),
    (reply([NS(id=None, function=NS(name="liste", arguments="{}"))]), ProviderError.OTHER),
    (reply([NS(id="c", function=None)]), ProviderError.OTHER),
    (NS(choices=[NS(message=NS(content="x", tool_calls="kaputt"), finish_reason="stop")], usage=None), ProviderError.OTHER),
])
def test_odd_answers_end_in_a_result(tmp_path, response, kind):
    r = ApiOpenAI(client=Client(response)).run(stubs.task(tmp_path))
    assert not r.ok and r.error is kind and r.message and r.log.is_file()


def test_content_that_is_a_list_goes_back_as_empty_text(tmp_path):
    client = Client(reply([call("liste", {})], content=[{"type": "text", "text": "x"}]), reply())
    assert ApiOpenAI(client=client).run(stubs.task(tmp_path)).ok
    assert client.requests[1]["messages"][2]["content"] == ""


def test_sdk_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(api_openai, "openai", None)
    r = ApiOpenAI(client=Client()).run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_INSTALLED and "python -m pip install openai" in r.message
    p = ApiOpenAI(client=Client()).probe()
    assert not p.ready and p.state == "nicht installiert" and "pip install openai" in p.detail


def test_a_broken_model_name_is_a_result_not_an_exception(tmp_path):
    r = ApiOpenAI(overrides={"api_openai": {"mittel": "--evil"}}, client=Client()).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "--evil" in r.message
    p = ApiOpenAI(overrides={"api_openai": {"leicht": "--evil"}}, client=Client()).probe()
    assert not p.ready and "--evil" in p.detail


def test_exceptions_of_any_kind_stay_inside(tmp_path):
    for exc in (RuntimeError("x"), KeyError("k"), TypeError("t")):
        r = ApiOpenAI(client=Client(exc)).run(stubs.task(tmp_path))
        assert r.error is ProviderError.OTHER and type(exc).__name__ in r.message
    boom = Client(reply())
    boom.with_options = lambda **kw: (_ for _ in ()).throw(OSError("kaputt"))
    assert ApiOpenAI(client=boom).run(stubs.task(tmp_path)).error is ProviderError.OTHER


def test_probe_maps_errors(sdk):
    def failing(exc):
        c = Client()
        c.models = NS(list=lambda: (_ for _ in ()).throw(exc))
        return c

    for exc, state in ((sdk.AuthenticationError("x"), "nicht angemeldet"), (sdk.APIConnectionError("x"), "nicht erreichbar"),
                       (sdk.APITimeoutError("x"), "nicht erreichbar"), (sdk.APIStatusError("x"), "nicht prüfbar"),
                       (RuntimeError("x"), "nicht prüfbar")):
        p = ApiOpenAI(client=failing(exc)).probe()
        assert not p.ready and p.state == state, type(exc).__name__
    c = Client()
    c.models = NS(list=lambda: NS(data=None))
    assert not ApiOpenAI(client=c).probe().ready                 # a list without data: every model is unknown


def test_the_key_is_nowhere(tmp_path, sdk):
    key = "GEHEIM-KEY-123"
    task = stubs.task(tmp_path)
    for exc in (sdk.AuthenticationError(key), sdk.RateLimitError(key), sdk.APITimeoutError(key), sdk.APIConnectionError(key),
                sdk.APIStatusError(key), RuntimeError(key)):
        adapter = ApiOpenAI(client=Client(exc), api_key=key, base_url=f"https://user:{key}@llm.intern.example:8443/v1?k={key}")
        r = adapter.run(task)
        assert key not in r.message and key not in repr(adapter) and key not in r.log.read_text(encoding="utf-8")
        c = Client()
        c.models = NS(list=lambda exc=exc: (_ for _ in ()).throw(exc))
        p = ApiOpenAI(client=c, api_key=key, base_url=f"https://user:{key}@llm.intern.example:8443/v1?k={key}").probe()
        assert key not in p.state + p.detail + p.version
    ok = ApiOpenAI(client=Client(), api_key=key, base_url=f"https://user:{key}@llm.intern.example/v1").probe()
    assert key not in ok.detail and "llm.intern.example" in ok.detail
    assert key not in (task.workdir / "anbieter.json").read_text(encoding="utf-8")


def test_a_slow_answer_that_arrives_late_is_not_followed_by_another_request(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(api_openai, "time", NS(monotonic=lambda: clock[0]))
    client = Client(reply([call("liste", {})]), reply())
    real = client._create

    def slow(**kw):
        clock[0] += 100                          # the server took longer than the limit
        return real(**kw)

    client.chat = NS(completions=NS(create=slow))
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=50))
    assert r.error is ProviderError.TIMEOUT and len(client.requests) == 1


# --- streamed answers; a stall is asked for again (first real start, 2026-11-27) ---------------------------------

class Patient(Client):
    """Records the time each request was given."""

    def __init__(self, *responses):
        super().__init__(*responses)
        self.timeouts = []

    def with_options(self, **kw):
        self.timeouts.append(kw["timeout"])
        return self


def chunk(content=None, calls=None, finish=None, usage=None):
    delta = NS(content=content, tool_calls=calls)
    return NS(choices=[NS(delta=delta, finish_reason=finish)] if (content or calls or finish) else [], usage=usage)


def piece(index, cid=None, name=None, arguments=None):
    return NS(index=index, id=cid, function=NS(name=name, arguments=arguments))


class Stream:
    """An answer as the server streams it; `fail` is raised after the chunks (the stream breaks off)."""

    def __init__(self, *chunks, fail=None):
        self.chunks, self.fail, self.closed = list(chunks), fail, False

    def __iter__(self):
        yield from self.chunks
        if self.fail is not None:
            raise self.fail

    def close(self):
        self.closed = True


def test_every_request_is_streamed_and_waits_at_most_idle_seconds_for_data(tmp_path):
    client = Patient(reply())
    ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=300))
    assert client.requests[0]["stream"] is True and client.requests[0]["stream_options"] == {"include_usage": True}
    assert client.timeouts == [api_openai.IDLE]
    client = Patient(reply())
    ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=30))
    assert 25 < client.timeouts[0] <= 30                  # never longer than the time that is left


def test_a_streamed_answer_is_put_together(tmp_path):
    task = stubs.task(tmp_path)
    first = Stream(chunk("Ich ", None), chunk("schreibe."),
                   chunk(calls=[piece(0, "c1", "schreibe", '{"pfad": "out/prd.md", '), piece(1, "c2", "liste", "{}")]),
                   chunk(calls=[piece(0, arguments='"inhalt": "# PRD\\n"}')], finish="tool_calls"),
                   chunk(usage=NS(prompt_tokens=1200, completion_tokens=80)))
    client = Client(first, Stream(chunk("fertig", finish="stop"), chunk(usage=NS(prompt_tokens=1500, completion_tokens=5))))
    r = ApiOpenAI(client=client).run(task)
    assert r.ok and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n" and first.closed
    sent = client.requests[1]["messages"][2]
    assert sent["content"] == "Ich schreibe." and [c["id"] for c in sent["tool_calls"]] == ["c1", "c2"]
    assert sent["tool_calls"][0]["function"]["arguments"] == '{"pfad": "out/prd.md", "inhalt": "# PRD\\n"}'
    logged = json.loads(r.log.read_text(encoding="utf-8"))
    assert (logged["input_tokens"], logged["output_tokens"]) == (2700, 85)


def test_a_stall_is_asked_for_again_up_to_three_times(tmp_path, sdk):
    import httpx
    for broken in (sdk.APITimeoutError("x"), sdk.APIConnectionError("x"), Stream(chunk("Ich"), fail=httpx.ReadTimeout("x")),
                   Stream(fail=httpx.RemoteProtocolError("x"))):
        client = Patient(broken, reply())
        r = ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=300))
        assert r.ok and len(client.requests) == 2, broken
        assert client.requests[0]["messages"] == client.requests[1]["messages"]
        assert json.loads(r.log.read_text(encoding="utf-8"))["wiederholt"] == 1


def test_three_stalls_end_the_run_with_a_sentence_that_helps(tmp_path, sdk):
    client = Patient(sdk.APITimeoutError("geheim"), sdk.APITimeoutError("geheim"), sdk.APITimeoutError("geheim"), reply())
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path))
    assert r.error is ProviderError.TIMEOUT and len(client.requests) == 3
    assert "3 Versuche" in r.message and "erneut versuchen" in r.message and "geheim" not in r.message


def test_what_another_try_cannot_mend_is_not_repeated(tmp_path, sdk):
    for exc in (sdk.AuthenticationError("x"), sdk.RateLimitError("x"), sdk.APIStatusError("x"), RuntimeError("x")):
        client = Patient(exc, reply())
        assert not ApiOpenAI(client=client).run(stubs.task(tmp_path)).ok and len(client.requests) == 1, type(exc).__name__
    client = Patient(Stream(chunk("x"), fail=ValueError("kaputt")), reply())     # not a lost connection: no repeat
    assert not ApiOpenAI(client=client).run(stubs.task(tmp_path)).ok and len(client.requests) == 1


def test_a_lost_request_that_uses_up_the_cost_limit_is_not_repeated(tmp_path, sdk):
    client = Patient(reply([call("liste", {})]), sdk.APITimeoutError("x"), reply())
    r = ApiOpenAI(client=client, extra={"mittel": {"max_tokens": 4000}}).run(stubs.task(tmp_path, max_cost=0.0001))
    assert not r.ok and len(client.requests) <= 2


def test_a_stream_that_runs_past_the_time_limit_ends_the_run(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(api_openai, "time", NS(monotonic=lambda: clock[0]))

    class Slow(Stream):
        def __iter__(self):
            for c in [chunk("a"), chunk("b"), chunk("c")]:
                clock[0] += 40
                yield c

    client = Client(Slow(), reply())
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=100))
    assert r.error is ProviderError.TIMEOUT and len(client.requests) == 1
