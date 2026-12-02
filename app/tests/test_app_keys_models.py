"""Personal models per tier, the app's own key for Vibe, the cost an endpoint names itself, the model list of an endpoint."""

import dataclasses
import json
import os
from types import SimpleNamespace as NS

import pytest
import stubs
from test_api_openai import Client, call, reply, sdk  # noqa: F401 - sdk is an autouse fixture there
from test_tasks import SPEC, prompts, writes  # noqa: F401 - prompts is an autouse fixture there
from test_vibe_cli import DONE

from bam_app import settings
from bam_app.providers import api_openai, registry
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import CliRun, Probe, ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.providers.vibe_cli import VibeCli
from bam_app.state import State
from bam_app.tasks import Ctx, run_task
from bam_app.workspace import Workspace

SECRET = "vibe-schluessel-4711"

# --- personal models --------------------------------------------------------------------------------------------------


def personal(provider, **tiers):
    return {provider: {"models": tiers}}


@pytest.mark.parametrize("pid", ["api_openai", "api_anthropic"])
def test_personal_models_apply_where_the_profile_names_none(pid):
    cfg = personal(pid, leicht="mein-leicht", schwer="mein-schwer")
    assert registry.make(pid, cfg, personal_models=True).overrides == {pid: {"leicht": "mein-leicht", "schwer": "mein-schwer"}}   # personal only
    assert registry.make(pid, {}, {pid: {"mittel": "profil"}}, personal_models=True).overrides == {pid: {"mittel": "profil"}}  # profile only
    both = registry.make(pid, cfg, {pid: {"leicht": "profil-leicht", "mittel": "profil-mittel"}, "claude_cli": {"schwer": "x"}},
                         personal_models=True)
    assert both.overrides == {pid: {"leicht": "profil-leicht", "mittel": "profil-mittel", "schwer": "mein-schwer"},
                              "claude_cli": {"schwer": "x"}}


def test_the_dictionary_of_the_profile_is_not_changed_and_none_falls_back_to_the_personal_model():
    profile = {"api_openai": {"leicht": None, "mittel": "profil"}}
    adapter = registry.make("api_openai", personal("api_openai", leicht="mein-leicht", mittel="mein-mittel"), profile,
                            personal_models=True)
    assert adapter.overrides["api_openai"] == {"leicht": "mein-leicht", "mittel": "profil"}
    assert profile == {"api_openai": {"leicht": None, "mittel": "profil"}}


def test_the_adapter_uses_the_personal_model(tmp_path):
    adapter = registry.make("api_openai", personal("api_openai", mittel="anthropic/claude-sonnet-5-5"), personal_models=True)
    adapter.client = Client(reply())
    assert adapter.run(stubs.task(tmp_path)).ok and adapter.client.requests[0]["model"] == "anthropic/claude-sonnet-5-5"
    adapter = registry.make("api_openai", personal("api_openai", mittel="mein-modell"), {"api_openai": {"mittel": "profil-modell"}},
                            personal_models=True)
    adapter.client = Client(reply())
    adapter.run(stubs.task(tmp_path))
    assert adapter.client.requests[0]["model"] == "profil-modell"


def test_an_invalid_personal_entry_never_reaches_the_adapter(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[api_openai.models]\nleicht = "--option"\nmittel = "gut"\n', encoding="utf-8")
    cfg = settings.load(path)
    assert registry.make("api_openai", cfg, personal_models=True).overrides == {"api_openai": {"mittel": "gut"}}
    hand_made = personal("api_openai", leicht="--option", mittel=5, extrem="x", schwer="ok ")       # a dictionary not made by _read
    assert registry.make("api_openai", hand_made, personal_models=True).overrides == {"api_openai": {"schwer": "ok"}}
    assert registry.make("api_openai", personal("api_openai", leicht="--option"), personal_models=True).overrides is None


def test_the_command_line_providers_have_no_personal_models():
    cfg = {**personal("api_openai", leicht="x"), "claude_cli": {"models": {"leicht": "y"}}}
    assert registry.make("claude_cli", cfg, personal_models=True).overrides is None
    assert registry.make("vibe_cli", cfg, personal_models=True).overrides is None


def test_probe_all_sees_the_personal_models(monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, overrides):
            self.overrides = overrides

        def probe(self):
            return Probe(True, "bereit")

    real = registry.make

    def spy(pid, cfg, overrides=None, base_url=None, personal_models=False):
        seen[pid] = real(pid, cfg, overrides, personal_models=personal_models).overrides
        return Fake(None)

    monkeypatch.setattr(registry, "make", spy)
    registry.probe_all(personal("api_openai", leicht="mein-leicht"), {"api_openai": {"mittel": "profil"}})
    assert seen["api_openai"] == {"api_openai": {"leicht": "mein-leicht", "mittel": "profil"}} and seen["claude_cli"] == {"api_openai": {"mittel": "profil"}}


# --- Vibe with the app's own key ----------------------------------------------------------------------------------------

def vibe(tmp_path, cfg, scenario=None):
    cmd, folder = stubs.make(tmp_path, **{"export": DONE, "stdout": "[]", "env_probe": ["MISTRAL_API_KEY", "VIBE_MISTRAL_API_KEY"], **(scenario or {})})
    adapter = registry.make("vibe_cli", cfg)
    adapter.command = cmd
    return adapter, folder


def under(folder_or_task_dir):
    """The text of every file below the folder that the app wrote (not vibe/, the report folder of the program itself)."""
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in folder_or_task_dir.rglob("*")
                   if p.is_file() and "vibe" not in p.relative_to(folder_or_task_dir).parts)


@pytest.mark.parametrize("personal_account", [True, False])
def test_vibe_gets_the_stored_key_only_with_own_key(tmp_path, keys, monkeypatch, personal_account):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    monkeypatch.setenv("MISTRAL_API_KEY", "aus-der-umgebung")
    task = stubs.task(tmp_path)
    adapter, folder = vibe(tmp_path, {"vibe_cli": {"own_key": True}, "personal_account": personal_account})
    assert adapter.has_key and adapter.run(task).ok
    assert stubs.record(folder)["env"]["MISTRAL_API_KEY"] == SECRET and stubs.record(folder)["env"]["VIBE_MISTRAL_API_KEY"] is None
    # without own_key: nothing changes
    adapter, folder = vibe(tmp_path, {"vibe_cli": {"own_key": False}, "personal_account": personal_account})
    assert not adapter.has_key and adapter.run(task).ok
    assert stubs.record(folder)["env"]["MISTRAL_API_KEY"] == (None if personal_account else "aus-der-umgebung")
    adapter, folder = vibe(tmp_path, {"personal_account": personal_account})
    assert not adapter.has_key


def test_the_key_survives_drop_env_and_the_environment_is_looked_up_too(tmp_path, monkeypatch):
    monkeypatch.setenv("VIBE_MISTRAL_API_KEY", SECRET)         # the environment counts as api_key() says
    adapter, folder = vibe(tmp_path, {"vibe_cli": {"own_key": True}, "api_openai": {"key_env": "MISTRAL_API_KEY"}})
    assert "MISTRAL_API_KEY" in adapter.drop_env and adapter.run(stubs.task(tmp_path)).ok
    assert stubs.record(folder)["env"]["MISTRAL_API_KEY"] == SECRET and stubs.record(folder)["env"]["VIBE_MISTRAL_API_KEY"] is None


def test_probe_does_not_get_the_key_and_a_probe_without_own_key_is_unchanged(tmp_path, keys, monkeypatch):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    seen = []
    monkeypatch.setattr("bam_app.providers.vibe_cli.run_cli", lambda args, cwd=None, env=None, **kw: seen.append(env) or CliRun(0, "vibe 2.26.1"))
    adapter = registry.make("vibe_cli", {"vibe_cli": {"own_key": True}})
    adapter.command = ["vibe"]
    p = adapter.probe()
    assert p.ready and "MISTRAL_API_KEY" not in seen[0] and SECRET not in repr(p)
    seen.clear()
    adapter = registry.make("vibe_cli", {})
    adapter.command = ["vibe"]
    assert adapter.probe().ready and "MISTRAL_API_KEY" not in seen[0]


def test_the_key_is_nowhere_in_what_the_app_writes_or_returns(tmp_path, keys):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    task = stubs.task(tmp_path)
    for scenario in ({"stdout": f"[] {SECRET}"}, {"exit": 2, "stderr": f"Fehler mit {SECRET}", "export": {"outcome": "x", "error": {"message": f"401 {SECRET}"}}},
                     {"exit": 2, "stderr": f"nur stderr {SECRET}", "export": "kein json"}):
        adapter, folder = vibe(tmp_path, {"vibe_cli": {"own_key": True}}, scenario)
        r = adapter.run(task)
        assert SECRET not in repr(r) and SECRET not in under(task.workdir), scenario
        assert SECRET not in repr(adapter) and SECRET not in repr(dataclasses.asdict(r)) and "own_key" not in repr(adapter)
    assert SECRET not in under(task.workdir)
    assert SECRET not in json.dumps(stubs.record(folder)["args"])             # not on the command line


def test_a_failing_start_does_not_name_the_key(tmp_path, keys, monkeypatch):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    monkeypatch.setattr("bam_app.providers.vibe_cli.run_cli", lambda *a, **k: CliRun(None, stderr=f"kaputt {SECRET}"))
    adapter = registry.make("vibe_cli", {"vibe_cli": {"own_key": True}})
    adapter.command = ["vibe"]
    assert SECRET not in adapter.run(stubs.task(tmp_path)).message
    monkeypatch.setattr("bam_app.providers.vibe_cli.run_cli", lambda *a, **k: (_ for _ in ()).throw(RuntimeError(SECRET)))
    assert SECRET not in adapter.probe().detail


def test_the_adapter_never_adds_the_key_to_the_process_environment(tmp_path, keys):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    before = os.environ.get("MISTRAL_API_KEY")
    adapter, _ = vibe(tmp_path, {"vibe_cli": {"own_key": True}})
    adapter.run(stubs.task(tmp_path))
    assert os.environ.get("MISTRAL_API_KEY") == before


# --- the cost the endpoint names itself -------------------------------------------------------------------------------

def with_cost(r, cost, **tokens):
    if tokens:
        r.usage = NS(prompt_tokens=tokens.get("inp", 1000), completion_tokens=tokens.get("out", 100))
    r.usage.cost = cost
    return r


def liste(cost=None, **tokens):
    r = reply([call("liste", {})], **tokens)
    return r if cost is None else with_cost(r, cost)


def test_the_cost_of_the_endpoint_is_used_for_a_model_without_a_price(tmp_path):
    client = Client(liste(0.01), with_cost(reply(), 0.0125))
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path))
    assert r.ok and r.cost == pytest.approx(0.0225) and r.cost_by_provider is True
    log = json.loads(r.log.read_text(encoding="utf-8"))
    assert log["cost_usd"] == pytest.approx(0.0225) and log["kosten"] == "laut Anbieter" and "hinweis" not in log


def test_the_limit_counts_the_cost_of_the_endpoint(tmp_path):
    client = Client(*[liste(3.0) for _ in range(3)])
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and len(client.requests) == 1
    assert r.cost == 3.0 and r.cost_by_provider is True
    # a small reported cost is no reason to stop although the tokens alone would (as in test_a_cost_limit_holds...)
    client = Client(liste(0.01, inp=900_000, out=10_000), liste(0.01, inp=900_000, out=10_000), with_cost(reply(), 0.01))
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.ok and r.cost == pytest.approx(0.03)


@pytest.mark.parametrize("cost", [None, -0.5, float("nan"), float("inf"), "0.01", True, [1], {"a": 1}, 10_001, 1e300, 10 ** 400])
def test_a_missing_or_invalid_cost_is_as_before(tmp_path, cost):
    r = reply()
    r.usage.cost = cost
    out = ApiOpenAI(client=Client(r)).run(stubs.task(tmp_path))
    assert out.ok and out.cost is None and out.cost_by_provider is False
    assert "hinweis" in json.loads(out.log.read_text(encoding="utf-8"))


def test_a_model_with_a_price_is_estimated_as_before(tmp_path):
    overrides = {"api_openai": {"mittel": "claude-sonnet-5-5"}}
    r = ApiOpenAI(client=Client(with_cost(reply(inp=1_000_000, out=100_000), 0.0001)), overrides=overrides).run(stubs.task(tmp_path))
    assert r.ok and r.cost == pytest.approx(2.0 + 1.0) and r.cost_by_provider is False


def test_a_cost_in_a_usage_that_is_a_dictionary(tmp_path):
    r = reply()
    r.usage = {"prompt_tokens": 5, "completion_tokens": 5, "cost": 0.5}
    out = ApiOpenAI(client=Client(r)).run(stubs.task(tmp_path))
    assert out.cost == 0.5 and out.cost_by_provider is True


def test_a_failed_turn_or_a_turn_without_a_figure_makes_the_cost_unknown_again(tmp_path):
    out = ApiOpenAI(client=Client(liste(0.5), RuntimeError("kaputt"))).run(stubs.task(tmp_path))
    assert not out.ok and out.cost is None and out.cost_by_provider is False
    out = ApiOpenAI(client=Client(liste(0.5), liste(None), reply())).run(stubs.task(tmp_path))
    assert out.ok and out.cost is None and out.cost_by_provider is False


def test_a_failed_first_turn_is_as_today(tmp_path, sdk):
    out = ApiOpenAI(client=Client(sdk.RateLimitError("x"))).run(stubs.task(tmp_path))
    assert out.error is ProviderError.LIMIT and out.cost is None and out.cost_by_provider is False


def test_the_figure_of_the_provider_reaches_the_task_result_and_the_note(root, name):
    class Reports(FakeProvider):
        def run(self, task, on_event=None):
            return dataclasses.replace(super().run(task, on_event), cost=0.25, cost_by_provider=True)

    ctx = Ctx(ws=Workspace(root), name=name, provider=Reports(writes("ok")), state=State.new(Workspace(root).project_dir(name)))
    res = run_task(ctx, SPEC)
    assert res.ok and res.cost == 0.25 and res.cost_by_provider is True and res.cost_unknown is False
    assert RunResult(ok=True).cost_by_provider is False


# --- the model list of the endpoint -----------------------------------------------------------------------------------

def listing(*ids):
    return Client(model_ids=ids)


def test_list_models_sorted_and_only_valid_names():
    ids = ("zeta", "alpha", "anthropic/claude-sonnet-5-5", "claude-sonnet-5-5@eu", "--option", "mit blank", "", "alpha")
    models, problem = ApiOpenAI(client=listing(*ids)).list_models()
    assert problem == "" and models == ["alpha", "anthropic/claude-sonnet-5-5", "claude-sonnet-5-5@eu", "zeta"]
    client = Client()
    client.models = NS(list=lambda: NS(data=[NS(id=None), NS(id=5), NS(), NS(id="gut")]))
    assert ApiOpenAI(client=client).list_models() == (["gut"], "")


def test_list_models_is_capped():
    models, problem = ApiOpenAI(client=listing(*[f"modell-{i:05d}" for i in range(2500)])).list_models()
    assert problem == "" and len(models) == 2000 and models == sorted(models) and models[0] == "modell-00000"


def test_list_models_asks_as_the_probe_does(sdk):
    asked, built = [], []

    class Recording(Client):
        def with_options(self, **kw):
            asked.append(kw)
            return self

    def ctor(**kw):
        built.append(kw)
        return Recording()

    sdk.OpenAI = ctor
    os.environ["OPENAI_API_KEY"] = "aus-der-umgebung"
    try:
        assert ApiOpenAI(api_key="k-1", base_url="https://llm.intern.example/v1").list_models()[1] == ""
    finally:
        del os.environ["OPENAI_API_KEY"]
    assert built == [{"api_key": "k-1", "base_url": "https://llm.intern.example/v1"}]
    assert asked == [{"timeout": 20, "max_retries": 0}]


def test_list_models_without_a_key_or_the_package(monkeypatch):
    built = []
    api_openai.openai.OpenAI = lambda **kw: built.append(kw)
    models, problem = ApiOpenAI(key_env="BAM_LLM_KEY").list_models()
    assert models == [] and "BAM_LLM_KEY" in problem and built == []
    monkeypatch.setattr(api_openai, "openai", None)
    assert ApiOpenAI(client=Client()).list_models() == ([], api_openai.INSTALL)


def test_list_models_names_only_the_class_of_an_error(sdk):
    for exc in (sdk.AuthenticationError(f"Schlüssel {SECRET}"), RuntimeError(SECRET), OSError(SECRET)):
        client = Client()
        client.models = NS(list=lambda exc=exc: (_ for _ in ()).throw(exc))
        models, problem = ApiOpenAI(client=client).list_models()
        assert models == [] and type(exc).__name__ in problem and SECRET not in problem
    boom = Client()
    boom.with_options = lambda **kw: (_ for _ in ()).throw(OSError(SECRET))
    assert SECRET not in ApiOpenAI(client=boom).list_models()[1]
    client = Client()
    client.models = NS(list=lambda: NS(data=5))
    assert ApiOpenAI(client=client).list_models()[0] == []
    assert ApiOpenAI(client=listing()).list_models()[1]               # an endpoint that names no model: a sentence
