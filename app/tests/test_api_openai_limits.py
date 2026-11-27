"""Review fixes for the OpenAI-compatible adapter: its own key only, bounded settings, limits without a price."""

import json
from types import SimpleNamespace as NS

import pytest
import stubs
from test_api_openai import Client, call, reply, sdk  # noqa: F401 - sdk is an autouse fixture there
from test_tasks import SPEC, prompts, writes  # noqa: F401 - prompts is an autouse fixture there

from bam_app.providers import api_openai
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, run_task
from bam_app.workspace import Workspace


@pytest.fixture
def constructed(sdk):
    """The fake SDK gets a constructor that records every call (and returns a client that answers once)."""
    made = []

    def ctor(**kw):
        made.append(kw)
        return Client(reply())

    sdk.OpenAI = ctor
    return made


def test_without_a_key_of_its_own_no_client_is_built(tmp_path, constructed):
    r = ApiOpenAI().run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_LOGGED_IN and "MISTRAL_API_KEY" in r.message
    p = ApiOpenAI(key_env="BAM_LLM_KEY").probe()
    assert not p.ready and p.state == "nicht angemeldet" and "BAM_LLM_KEY" in p.detail
    assert ApiOpenAI(api_key="").run(stubs.task(tmp_path)).error is ProviderError.NOT_LOGGED_IN
    assert constructed == []


def test_with_a_key_the_client_gets_it_explicitly(tmp_path, constructed):
    adapter = ApiOpenAI(api_key="k-1", base_url="https://llm.intern.example/v1")
    assert adapter.has_key and ApiOpenAI().has_key is False
    assert adapter.run(stubs.task(tmp_path)).ok
    assert constructed == [{"api_key": "k-1", "base_url": "https://llm.intern.example/v1"}]


def test_a_cost_limit_holds_although_no_price_is_known(tmp_path):
    client = Client(*[reply([call("liste", {})], inp=900_000, out=10_000) for _ in range(5)])
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and r.cost is None and len(client.requests) == 1
    assert "mistral-large-4-0" in json.loads(r.log.read_text(encoding="utf-8"))["hinweis"]


def test_cost_unknown_reaches_the_task_result(root, name):
    ctx = Ctx(ws=Workspace(root), name=name, provider=FakeProvider(writes("ok")), state=State.new(Workspace(root).project_dir(name)))
    res = run_task(ctx, SPEC)
    assert res.ok and res.cost_unknown is True and res.cost == 0.0

    def priced(task):
        (task.out / "note.md").write_text("ok", encoding="utf-8")
        return RunResult(ok=True, cost=0.5)

    ctx.provider = FakeProvider(priced)
    res = run_task(ctx, SPEC)
    assert res.ok and res.cost_unknown is False and res.cost == 0.5


def test_the_sdk_does_not_retry_a_timeout_by_itself(tmp_path):
    seen = []
    client = Client(reply())
    client.with_options = lambda **kw: seen.append(kw) or client
    ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=120))
    assert seen[0]["max_retries"] == 0 and 0 < seen[0]["timeout"] <= 120


def test_no_tool_runs_after_the_time_is_up(tmp_path, monkeypatch):
    clock, executed = [0.0], []
    monkeypatch.setattr(api_openai, "time", NS(monotonic=lambda: clock[0]))

    def slow(task, name, args):
        executed.append(name)
        clock[0] += 20
        return "ok", False

    monkeypatch.setattr(api_openai.file_tools, "execute", slow)
    client = Client(reply([call("suche", {}, "a"), call("suche", {}, "b"), call("suche", {}, "c")]), reply())
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, time_limit=10))
    assert r.error is ProviderError.TIMEOUT and executed == ["suche"] and len(client.requests) == 1
    assert [c["fehler"] for c in json.loads(r.log.read_text(encoding="utf-8"))["calls"]] == [False, True, True]


def test_the_results_of_one_turn_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(api_openai.file_tools, "execute", lambda task, name, args: ("x" * 250_000, False))
    client = Client(reply([call("lies", {}, "a"), call("lies", {}, "b"), call("lies", {}, "c")]), reply())
    assert ApiOpenAI(client=client).run(stubs.task(tmp_path)).ok
    tool_msgs = [m for m in client.requests[1]["messages"] if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["a", "b", "c"]
    assert len(tool_msgs[0]["content"]) == 250_000 and all("Zu viele Ausgaben" in m["content"] for m in tool_msgs[1:])


def test_a_prompt_that_is_too_long_is_a_limit_without_the_servers_text(tmp_path, sdk):
    def err(code, body=None):
        e = sdk.APIStatusError("SECRET-TEXT")
        e.status_code, e.body = code, body
        return e

    body = {"error": {"code": "context_length_exceeded", "message": "maximum context length is 32000 tokens"}}
    for exc in (err(413), err(400, body)):
        r = ApiOpenAI(client=Client(exc)).run(stubs.task(tmp_path))
        assert r.error is ProviderError.LIMIT and "zu lang geworden" in r.message and "32000" not in r.message
    r = ApiOpenAI(client=Client(err(400, {"error": {"message": "bad field"}}))).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "400" in r.message and "SECRET" not in r.message


def test_tool_names_are_cut_in_the_log(tmp_path):
    r = ApiOpenAI(client=Client(reply([call("n" * 300, {})]), reply())).run(stubs.task(tmp_path))
    assert len(json.loads(r.log.read_text(encoding="utf-8"))["calls"][0]["tool"]) == 100


def test_settings_can_only_add_the_allowed_request_fields(tmp_path):
    extra = {"mittel": {"timeout": 0, "model": "x", "messages": [], "stream": True, "temperature": 0.2, "seed": 7,
                        "top_p": 0.9, "max_tokens": 100, "extra_body": {"a": 1}}}
    client = Client(reply())
    r = ApiOpenAI(client=client, extra=extra).run(stubs.task(tmp_path))
    sent = client.requests[0]
    assert r.ok and sent["model"] == "mistral-large-4-0" and sent["messages"] and "timeout" not in sent and sent["stream"] is True
    assert (sent["temperature"], sent["seed"], sent["top_p"], sent["max_tokens"], sent["extra_body"]) == (0.2, 7, 0.9, 100, {"a": 1})
    note = json.loads(r.log.read_text(encoding="utf-8"))["einstellung"]
    assert note == "nicht erlaubte Einstellung: messages, model, stream, timeout"
    for odd in ("kaputt", None, 5):
        assert ApiOpenAI(client=Client(reply()), extra={"mittel": odd}).run(stubs.task(tmp_path)).ok
    assert ApiOpenAI(client=Client(reply()), extra="x").run(stubs.task(tmp_path)).ok


def test_arguments_that_arrive_as_an_object_are_used(tmp_path):
    task = stubs.task(tmp_path)
    obj = NS(id="a", function=NS(name="schreibe", arguments={"pfad": "out/prd.md", "inhalt": "# PRD\n"}))
    client = Client(reply([obj]), reply())
    assert ApiOpenAI(client=client).run(task).ok
    assert (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n"
    sent = client.requests[1]["messages"][2]["tool_calls"][0]["function"]["arguments"]
    assert isinstance(sent, str) and json.loads(sent)["pfad"] == "out/prd.md"


def test_a_finish_reason_of_none_is_read_from_the_calls(tmp_path):
    task = stubs.task(tmp_path)
    first = reply([call("schreibe", {"pfad": "out/prd.md", "inhalt": "x"})])
    first.choices[0].finish_reason = None
    last = reply()
    last.choices[0].finish_reason = None
    assert ApiOpenAI(client=Client(first, last)).run(task).ok and (task.out / "prd.md").exists()
