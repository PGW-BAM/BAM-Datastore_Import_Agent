"""An API provider sends only its own key, to the endpoint the division chose; the person agrees once to what goes out."""

import os
from types import SimpleNamespace as NS

import pytest
import stubs
import yaml
from test_api_anthropic import Client, no_base_url_in_env, reply, sdk, text  # noqa: F401 - fixtures

from bam_app import __main__ as entry
from bam_app import profile as profiles
from bam_app import settings
from bam_app.__main__ import main
from bam_app.providers import api_anthropic, registry
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.base import Probe, ProviderError
from bam_app.state import State
from bam_app.workspace import Workspace


@pytest.fixture
def built(monkeypatch, sdk):
    """Replaces anthropic.Anthropic by a recorder of what it was built with (and what the environment held then)."""
    calls = []

    def Anthropic(**kw):
        calls.append({**kw, "env": {k: os.environ.get(k) for k in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")}})
        return Client(reply([text()]))

    monkeypatch.setattr(sdk, "Anthropic", Anthropic, raising=False)
    return calls


# --- 1: only its own key, always an explicit endpoint ---------------------------------------------------------

def test_without_a_key_of_its_own_no_client_is_built(tmp_path, built, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "PERSOENLICH")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "PERSOENLICH-2")
    adapter = ApiAnthropic(base_url="https://llm.intern.example", key_env="INTERN_KEY")
    r = adapter.run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_LOGGED_IN and "INTERN_KEY" in r.message and "PERSOENLICH" not in r.message
    p = adapter.probe()
    assert not p.ready and p.state == "nicht angemeldet" and "INTERN_KEY" in p.detail
    assert "ANTHROPIC_API_KEY" in ApiAnthropic().probe().detail
    assert built == []


def test_the_client_gets_the_key_and_an_explicit_endpoint(tmp_path, built, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://umleitung.example")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "PERSOENLICH-2")
    assert ApiAnthropic(api_key="k").run(stubs.task(tmp_path)).ok
    assert built[0]["api_key"] == "k" and built[0]["base_url"] == "https://api.anthropic.com"
    assert built[0]["env"] == {"ANTHROPIC_AUTH_TOKEN": None, "ANTHROPIC_BASE_URL": None}       # hidden while the SDK reads
    assert os.environ["ANTHROPIC_AUTH_TOKEN"] == "PERSOENLICH-2"                               # and back afterwards
    ApiAnthropic(api_key="k", base_url="https://llm.intern.example").run(stubs.task(tmp_path))
    assert built[1]["base_url"] == "https://llm.intern.example"


def test_direct_means_the_effective_endpoint_is_the_official_one(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://umleitung.example")        # changes nothing: it is never used
    for url, path in ((None, "beta"), ("", "beta"), ("https://api.anthropic.com", "beta"), ("https://API.anthropic.com/", "beta"),
                      ("https://proxy.example", "plain")):
        client = Client(reply([text()]))
        ApiAnthropic(client=client, base_url=url).run(stubs.task(tmp_path))
        assert client.requests[0]["path"] == path, url


# --- 2: the openBIS token is no API key ------------------------------------------------------------------------

def test_an_openbis_name_is_never_an_api_key(monkeypatch):
    for name in ("OPENBIS_TOKEN", "openbis_pat", "MY_PYBIS_KEY", "PyBIS"):
        monkeypatch.setenv(name, "GEHEIM-KEY-123")
        monkeypatch.setattr(settings, "_keyring", lambda n: "GEHEIM-KEY-123")
        assert settings.api_key(name) is None, name
    adapter = registry.make("api_openai", {"api_openai": {"key_env": "OPENBIS_TOKEN"}})
    assert not adapter.has_key


# --- 3: the endpoint belongs to the division's rule -------------------------------------------------------------

def test_the_profile_reader_takes_only_https_addresses_of_known_providers(root):
    ws = Workspace(root)
    ws.profiles_dir.mkdir()
    llm = {"endpoints": {"api_openai": "https://llm.intern.example/v1", "api_anthropic": "http://unsicher.example",
                         "claude_cli": "https://x.example", "api_x": "https://y.example"}}
    (ws.profiles_dir / "fb00.yaml").write_text(yaml.safe_dump({"division": "FB 0.0", "llm": llm}), encoding="utf-8")
    prof = profiles.for_division(ws, "FB 0.0")
    assert profiles.endpoints(prof) == {"api_openai": "https://llm.intern.example/v1"}
    text_ = " ".join(profiles.problems(ws))
    assert "api_anthropic" in text_ and "claude_cli" in text_ and "api_x" in text_ and "llm.intern" not in text_
    assert not profiles.provider_rule(ws, "FB 0.0").problem          # a known key: the file stays readable
    for bad in ("https://u:p@x.example", "https://x.example/?k=1", "https:///pfad", "ftp://x.example", "https://x.example:abc", 5, ""):
        (ws.profiles_dir / "fb00.yaml").write_text(yaml.safe_dump({"division": "FB 0.0", "llm": {"endpoints": {"api_openai": bad}}}),
                                                   encoding="utf-8")
        assert profiles.endpoints(profiles.for_division(ws, "FB 0.0")) == {}, bad
    assert profiles.endpoints(None) == {} and profiles.is_binding(None) is False


def _prof(endpoints=None, binding=True):
    return profiles.Profile(None, {"division": "x", "llm": {"binding": binding, "allowed": ["api_openai", "api_anthropic"],
                                                           **({"endpoints": endpoints} if endpoints else {})}})


def test_endpoint_decision():
    own = {"api_openai": {"base_url": "https://eigen.example/v1"}}
    # binding with an endpoint: that one; a different own address is refused and nothing is built
    assert registry.endpoint("api_openai", {}, _prof({"api_openai": "https://llm.intern.example/v1"}), True) == (
        "https://llm.intern.example/v1", "")
    url, problem = registry.endpoint("api_openai", own, _prof({"api_openai": "https://llm.intern.example/v1"}), True)
    assert url is None and problem == ("Der Fachbereich hat die Anbieter verbindlich festgelegt. Ein eigener Endpunkt "
                                       "(https://eigen.example) ist dann nicht erlaubt; es gilt https://llm.intern.example.")
    # the same address in other case and with the default port: accepted
    same = {"api_openai": {"base_url": "HTTPS://LLM.intern.example:443/v1"}}
    assert registry.endpoint("api_openai", same, _prof({"api_openai": "https://llm.intern.example/v1"}), True)[1] == ""
    # binding without an endpoint: only the default
    assert registry.endpoint("api_openai", {}, _prof(), True) == (registry.MISTRAL, "")
    assert registry.endpoint("api_openai", own, _prof(), True)[0] is None
    assert registry.endpoint("api_anthropic", {"api_anthropic": {"base_url": "https://proxy.example"}}, _prof(), True)[0] is None
    assert registry.endpoint("api_anthropic", {}, _prof(), True) == ("https://api.anthropic.com", "")
    # not binding: the person's own address, else the profile's, else the default
    assert registry.endpoint("api_openai", own, _prof(binding=False), False) == ("https://eigen.example/v1", "")
    assert registry.endpoint("api_openai", own, _prof({"api_openai": "https://llm.intern.example/v1"}, False), False)[0] == (
        "https://llm.intern.example/v1")
    assert registry.endpoint("api_openai", {}, None, False) == (registry.MISTRAL, "")
    # the command-line providers have none
    assert registry.endpoint("claude_cli", own, _prof(), True) == (None, "") and registry.endpoint("vibe_cli", {}, None, False) == (None, "")


def _make_recorder(monkeypatch, ready=True, pid="api_openai"):
    made = []

    class Ready:
        id = pid
        base_url = None

        def probe(self):
            return Probe(ready, "bereit")

    def make(p, cfg, overrides=None, base_url=None, **kw):
        made.append((p, base_url))
        provider = Ready()
        provider.id, provider.base_url = p, base_url
        return provider

    monkeypatch.setattr(registry, "make", make)
    return made


def _profile(root, **llm):
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "fb00.yaml").write_text(yaml.safe_dump({"division": "FB 0.0", "llm": llm}, allow_unicode=True), encoding="utf-8")


def _settings(text_):
    settings.FILE.parent.mkdir(parents=True, exist_ok=True)
    settings.FILE.write_text(text_, encoding="utf-8")


def _go(root, *extra, ask=lambda prompt: "ja"):
    return main(["--workspace", str(root), "run", "synthese", "--offline", *extra], ask=ask)


def test_run_uses_the_endpoint_of_the_profile_and_refuses_a_different_own_one(root, monkeypatch, capsys):
    monkeypatch.setattr(entry, "_run", lambda ws, a, refresh, ask, provider: 0)
    made = _make_recorder(monkeypatch)
    _profile(root, allowed=["api_openai"], binding=True, endpoints={"api_openai": "https://llm.intern.example/v1"})
    assert _go(root, "--provider", "api_openai") == 0
    assert made == [("api_openai", "https://llm.intern.example/v1")]
    _settings('[api_openai]\nbase_url = "https://eigen.example/v1"\n')
    made.clear()
    assert _go(root, "--provider", "api_openai") == 2
    out = capsys.readouterr().out
    assert "Ein eigener Endpunkt (https://eigen.example) ist dann nicht erlaubt; es gilt https://llm.intern.example." in out
    assert made == []                                                    # nothing was built


def test_run_binding_without_an_endpoint_allows_only_the_default(root, monkeypatch, capsys):
    monkeypatch.setattr(entry, "_run", lambda ws, a, refresh, ask, provider: 0)
    made = _make_recorder(monkeypatch)
    _profile(root, allowed=["api_openai"], binding=True)
    _settings('[api_openai]\nbase_url = "https://eigen.example/v1"\n')
    assert _go(root, "--provider", "api_openai") == 2 and made == []
    settings.FILE.unlink()
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", registry.MISTRAL)]


def test_run_not_binding_uses_the_own_address(root, monkeypatch):
    monkeypatch.setattr(entry, "_run", lambda ws, a, refresh, ask, provider: 0)
    made = _make_recorder(monkeypatch)
    _profile(root, allowed=["api_openai"], binding=False)
    _settings('[api_openai]\nbase_url = "https://eigen.example/v1"\n')
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", "https://eigen.example/v1")]


# --- 4: the person sees once where the content goes -------------------------------------------------------------

class Runner:
    """Stands in for the flow: records whether the loop was started."""

    def __init__(self, monkeypatch):
        self.started = 0
        monkeypatch.setattr(entry.steps, "open_flow", lambda ws, name, provider, **kw: NS(session=None))
        monkeypatch.setattr(entry.cli, "loop", lambda flow, ask, login: setattr(self, "started", self.started + 1) or 0)


def test_the_first_run_asks_what_goes_where_and_remembers_the_answer(root, monkeypatch, capsys):
    runner = Runner(monkeypatch)
    _make_recorder(monkeypatch)
    asked = []

    def no(prompt):
        asked.append(prompt)
        return "nein"

    assert _go(root, "--provider", "api_openai", ask=no) == 1
    out = capsys.readouterr().out
    assert "KI-Anbieter api_openai (https://api.mistral.ai)" in out and "Zugangsdaten zu openBIS" in out
    assert "Abgebrochen. Es wurde nichts übertragen." in out and asked == ["Einverstanden? (ja/nein)\n> "]
    assert runner.started == 0 and "disclosed" not in (State.load(root / "projects" / "synthese") or State.new(root)).data
    assert _go(root, "--provider", "api_openai") == 0 and runner.started == 1
    assert State.load(root / "projects" / "synthese").data["disclosed"] == ["api_openai@https://api.mistral.ai/v1"]
    asked.clear()
    capsys.readouterr()
    assert _go(root, "--provider", "api_openai", ask=no) == 0 and asked == [] and runner.started == 2      # not asked again
    assert "Diese Angaben" not in capsys.readouterr().out


def test_another_endpoint_or_provider_asks_again(root, monkeypatch, capsys):
    Runner(monkeypatch)
    _make_recorder(monkeypatch, pid="vibe_cli")
    asked = []

    def yes(prompt):
        asked.append(prompt)
        return "ja"

    assert _go(root, "--provider", "api_openai", ask=yes) == 0
    _settings('[api_openai]\nbase_url = "https://eigen.example/v1"\n')
    assert _go(root, "--provider", "api_openai", ask=yes) == 0 and len(asked) == 2           # another endpoint
    assert _go(root, "--provider", "vibe_cli", ask=yes) == 0 and len(asked) == 3             # another provider
    out = capsys.readouterr().out
    assert "(https://eigen.example)" in out and "(über das auf diesem Rechner installierte Programm)" in out
    assert State.load(root / "projects" / "synthese").data["disclosed"] == [
        "api_openai@https://api.mistral.ai/v1", "api_openai@https://eigen.example/v1", "vibe_cli@lokal"]
    assert _go(root, "--provider", "vibe_cli", ask=yes) == 0 and len(asked) == 3


def test_replay_shows_nothing(root, tmp_path, monkeypatch, capsys):
    runner = Runner(monkeypatch)
    asked = []
    assert main(["--workspace", str(root), "run", "synthese", "--offline", "--replay", str(tmp_path)],
                ask=lambda p: asked.append(p) or "nein") == 0
    assert asked == [] and runner.started == 1 and "Diese Angaben" not in capsys.readouterr().out
