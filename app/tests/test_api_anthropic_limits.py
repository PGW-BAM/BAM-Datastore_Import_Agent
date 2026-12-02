"""Review fixes for the Anthropic adapter: every turn the server may bill is counted, and every limit is looked at."""

import json
from types import SimpleNamespace as NS

import pytest
import stubs
from test_api_anthropic import Client, Stream, no_base_url_in_env, reply, sdk, text, use  # noqa: F401 - fixtures

from bam_app.providers import api_anthropic, models
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.base import ProviderError


def test_unreadable_answers_are_repeated_twice_then_the_run_ends(tmp_path):
    client = Client(*[ValueError("partial json") for _ in range(5)])
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "wiederholt nicht lesen" in r.message and len(client.requests) == 3
    assert r.cost == pytest.approx(3 * 64000 / 1e6 * 10.0)        # each turn: no known input, the full output
    client = Client(ValueError("x"), reply([use("liste", {})], "tool_use"), ValueError("x"), ValueError("x"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok         # a good turn resets the count


def test_a_failed_turn_counts_the_last_known_input(tmp_path):
    client = Client(reply([use("liste", {})], "tool_use", inp=50_000, out=10), ValueError("x"), reply([text()], inp=1, out=1))
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path))
    assert r.ok and r.cost >= 50_000 / 1e6 * 2.0 + 64000 / 1e6 * 10.0


def test_a_server_that_always_pauses_stops_at_the_cost_limit(tmp_path):
    client = Client(*[reply([text()], "pause_turn", inp=900_000, out=10_000) for _ in range(30)])
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and len(client.requests) == 2
    r = ApiAnthropic(client=Client(*[reply([text()], "pause_turn") for _ in range(5)])).run(stubs.task(tmp_path, time_limit=0))
    assert r.error is ProviderError.TIMEOUT


def test_prices_of_the_table():
    table = models.load()
    assert table["prices"]["claude-opus-4-8"] == [5, 25] and table["prices"]["claude-opus-5"] == [5, 25]
    assert table["prices"]["claude-haiku-5-5"] == [0.5, 2.5]
    assert models.cost("claude-sonnet-5-5", 0, 0, table, cache_write=1_000_000, cache_read=1_000_000) == pytest.approx(2.0 * 1.35)
    assert models.cost("claude-sonnet-5-5", 1_000_000, 0, table) == 2.0          # the old call still works
    assert models.cost_bound("unbekannt", 1_000_000, 1_000_000, table) == pytest.approx(8.0 + 40.0)
    assert models.cost_bound("claude-sonnet-5-5", 1_000_000, 0, table) == 2.0
    assert models.cost_bound("x", 5, 5, {"prices": {}}) == 0.0


def test_after_a_fallback_the_answering_model_is_priced(tmp_path):
    for name in ("claude-opus-4-8", "claude-opus-5"):
        r = ApiAnthropic(client=Client(reply([text()], model=name))).run(stubs.task(tmp_path))
        assert r.cost == pytest.approx(1000 / 1e6 * 5.0 + 100 / 1e6 * 25.0), name


def test_all_attempts_of_a_fallback_are_summed(tmp_path):
    its = [NS(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=None, cache_read_input_tokens=0),
           NS(input_tokens=2000, output_tokens=200, cache_creation_input_tokens=0, cache_read_input_tokens="x")]
    usage = NS(input_tokens=10, output_tokens=5, iterations=its)
    r = ApiAnthropic(client=Client(NS(content=[text()], stop_reason="end_turn", usage=usage))).run(stubs.task(tmp_path))
    assert r.cost == pytest.approx(3000 / 1e6 * 2.0 + 300 / 1e6 * 10.0)
    usage = NS(input_tokens=1000, output_tokens=5, iterations=[])               # no attempts listed: the top-level numbers
    r = ApiAnthropic(client=Client(NS(content=[text()], stop_reason="end_turn", usage=usage))).run(stubs.task(tmp_path))
    assert r.cost == pytest.approx(1000 / 1e6 * 2.0, abs=1e-4)


def test_a_cut_stream_is_counted_but_a_refused_request_is_not(tmp_path, sdk):
    class Cut(Stream):
        current_message_snapshot = NS(usage=NS(input_tokens=5000, output_tokens=700))

        def __iter__(self):
            yield NS(type="message_start")
            raise sdk.APIConnectionError("cut")

    r = ApiAnthropic(client=Client(reply([text()]), stream=Cut)).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and r.cost == pytest.approx(5000 / 1e6 * 2.0 + 700 / 1e6 * 10.0)
    r = ApiAnthropic(client=Client(sdk.AuthenticationError("x"))).run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_LOGGED_IN and r.cost == 0.0         # the request never started: nothing was billed


def test_the_sdk_does_not_retry_a_timeout_by_itself(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path, time_limit=120))
    assert client.options["max_retries"] == 0 and 0 < client.options["timeout"] <= 120


def test_no_tool_runs_after_the_time_is_up(tmp_path, monkeypatch):
    clock, executed = [0.0], []
    monkeypatch.setattr(api_anthropic, "time", NS(monotonic=lambda: clock[0]))

    def slow(task, name, args):
        executed.append(name)
        clock[0] += 20                       # one slow call uses up the time
        return "ok", False

    monkeypatch.setattr(api_anthropic.file_tools, "execute", slow)
    client = Client(reply([use("suche", {}, "a"), use("suche", {}, "b"), use("suche", {}, "c")], "tool_use"), reply([text()]))
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path, time_limit=10))
    assert r.error is ProviderError.TIMEOUT and executed == ["suche"] and len(client.requests) == 1
    assert [c["fehler"] for c in json.loads(r.log.read_text(encoding="utf-8"))["calls"]] == [False, True, True]


def test_the_results_of_one_turn_are_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(api_anthropic.file_tools, "execute", lambda task, name, args: ("x" * 250_000, False))
    client = Client(reply([use("lies", {}, "a"), use("lies", {}, "b"), use("lies", {}, "c")], "tool_use"), reply([text()]))
    assert ApiAnthropic(client=client).run(stubs.task(tmp_path)).ok
    results = client.requests[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b", "c"]
    assert not results[0].get("is_error") and all(r["is_error"] and "Zu viele Ausgaben" in r["content"] for r in results[1:])


def test_a_prompt_that_is_too_long_is_a_limit_without_the_servers_text(tmp_path, sdk):
    def err(code, body=None):
        e = sdk.APIStatusError("SECRET-TEXT")
        e.status_code, e.body = code, body
        return e

    long_body = {"type": "error", "error": {"type": "invalid_request_error", "message": "prompt is too long: 250000 tokens"}}
    for exc in (err(413), err(400, long_body)):
        r = ApiAnthropic(client=Client(exc)).run(stubs.task(tmp_path))
        assert r.error is ProviderError.LIMIT and "zu lang geworden" in r.message and "250000" not in r.message
    other = err(400, {"error": {"type": "invalid_request_error", "message": "bad field"}})
    r = ApiAnthropic(client=Client(other)).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "400" in r.message and "SECRET" not in r.message and "bad field" not in r.message


def test_tool_names_are_cut_in_the_log(tmp_path):
    client = Client(reply([use("n" * 300, {})], "tool_use"), reply([text()]))
    r = ApiAnthropic(client=client).run(stubs.task(tmp_path))
    assert len(json.loads(r.log.read_text(encoding="utf-8"))["calls"][0]["tool"]) == 100


def test_only_the_official_api_gets_the_newer_fields(tmp_path, monkeypatch):
    client = Client(reply([text()]))
    ApiAnthropic(client=client, base_url="").run(stubs.task(tmp_path))
    assert client.requests[0]["path"] == "beta"
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://proxy.example")      # the adapter always names its address: this is not used
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path))
    assert client.requests[0]["path"] == "beta"
    client = Client(reply([text()]))
    ApiAnthropic(client=client, base_url="https://proxy.example").run(stubs.task(tmp_path))
    first = client.requests[0]
    assert first["path"] == "plain" and "fallbacks" not in first and "eager_input_streaming" not in first["tools"][0]


def test_the_probe_names_the_variable_of_the_key(sdk):
    p = ApiAnthropic(client=Client(known=sdk.AuthenticationError("x"))).probe()
    assert p.state == "nicht angemeldet" and "ANTHROPIC_API_KEY" in p.detail
    p = ApiAnthropic(client=Client(known=sdk.AuthenticationError("x")), key_env="BAM_KEY").probe()
    assert "BAM_KEY" in p.detail


def test_has_key():
    assert ApiAnthropic().has_key is False and ApiAnthropic(api_key="k").has_key is True
    assert "GEHEIM" not in repr(ApiAnthropic(api_key="GEHEIM"))
