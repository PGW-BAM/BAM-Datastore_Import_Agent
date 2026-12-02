"""No client of an SDK is built or copied while the environment holds a credential, an address or an organisation; a
binding list fails closed on the endpoints of all profiles of the division; a personal address must be https."""

import os
from types import SimpleNamespace as NS

import pytest
import stubs
import yaml
from test_api_anthropic import Stream, reply, sdk, text  # noqa: F401 - fixtures
from test_endpoint import _go, _make_recorder, _settings

from bam_app import __main__ as entry
from bam_app import profile as profiles
from bam_app import settings
from bam_app.providers import api_anthropic, api_openai, registry
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.workspace import Workspace

# --- N1: the environment never reaches a client, also not through with_options() ---------------------------------------


def anthropic_like(responses):
    """Behaves like the real SDK in this respect: what is None is taken from the environment at every construction,
    and with_options() builds a new client through __init__."""
    sent = []

    class Anthropic:
        def __init__(self, api_key=None, auth_token=None, base_url=None, timeout=None, max_retries=2):
            self.api_key = api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY")
            self.auth_token = auth_token if auth_token is not None else os.environ.get("ANTHROPIC_AUTH_TOKEN")
            self.base_url = base_url if base_url is not None else os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
            self.timeout, self.max_retries = timeout, max_retries
            self.messages = NS(stream=lambda **kw: self._send())
            self.beta = NS(messages=NS(stream=lambda **kw: self._send()))
            self.models = NS(retrieve=lambda model: self._record() or NS(id=model))

        def with_options(self, timeout=None, max_retries=None, **kw):
            return type(self)(api_key=self.api_key, auth_token=self.auth_token or None, base_url=self.base_url,
                              timeout=timeout, max_retries=max_retries)

        def _record(self):
            sent.append({"api_key": self.api_key, "auth_token": self.auth_token, "base_url": self.base_url})

        def _send(self):
            self._record()
            return Stream(responses.pop(0))

    return Anthropic, sent


ENV_A = {"ANTHROPIC_AUTH_TOKEN": "TOKEN-DER-UMGEBUNG", "ANTHROPIC_API_KEY": "SCHLUESSEL-DER-UMGEBUNG",
         "ANTHROPIC_BASE_URL": "https://umleitung.example"}


def test_the_anthropic_client_never_sees_the_environment(tmp_path, monkeypatch, sdk):
    for k, v in ENV_A.items():
        monkeypatch.setenv(k, v)
    cls, sent = anthropic_like([reply([text()]), RuntimeError("boom")])
    monkeypatch.setattr(sdk, "Anthropic", cls, raising=False)
    adapter = ApiAnthropic(api_key="eigener")
    assert adapter.probe().ready
    assert adapter.run(stubs.task(tmp_path)).ok
    assert len(sent) >= 4                                                # three models and the turn
    assert all(s == {"api_key": "eigener", "auth_token": None, "base_url": "https://api.anthropic.com"} for s in sent), sent
    assert {k: os.environ.get(k) for k in ENV_A} == ENV_A                # back, exactly
    assert not ApiAnthropic(api_key="eigener").run(stubs.task(tmp_path)).ok     # a run that raises inside the SDK
    assert {k: os.environ.get(k) for k in ENV_A} == ENV_A


def test_a_name_that_was_absent_stays_absent(tmp_path, monkeypatch, sdk):
    for k in ENV_A:
        monkeypatch.delenv(k, raising=False)
    cls, sent = anthropic_like([reply([text()])])
    monkeypatch.setattr(sdk, "Anthropic", cls, raising=False)
    assert ApiAnthropic(api_key="eigener", base_url="https://llm.intern.example").run(stubs.task(tmp_path)).ok
    assert not any(k in os.environ for k in ENV_A) and sent[0]["base_url"] == "https://llm.intern.example"


ENV_O = {"OPENAI_API_KEY": "SCHLUESSEL-DER-UMGEBUNG", "OPENAI_BASE_URL": "https://umleitung.example/v1",
         "OPENAI_ORG_ID": "org-der-umgebung", "OPENAI_PROJECT_ID": "proj-der-umgebung"}


def openai_like(responses):
    sent = []

    class OpenAI:
        def __init__(self, api_key=None, organization=None, project=None, base_url=None, timeout=None, max_retries=2):
            self.api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
            self.organization = organization if organization is not None else os.environ.get("OPENAI_ORG_ID")
            self.project = project if project is not None else os.environ.get("OPENAI_PROJECT_ID")
            self.base_url = base_url if base_url is not None else os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
            self.chat = NS(completions=NS(create=self._create))
            self.models = NS(list=self._list)

        def with_options(self, timeout=None, max_retries=None, **kw):
            return type(self)(api_key=self.api_key, organization=self.organization, project=self.project,
                              base_url=self.base_url, timeout=timeout, max_retries=max_retries)

        def _record(self):
            sent.append({"api_key": self.api_key, "organization": self.organization, "project": self.project,
                         "base_url": self.base_url})

        def _list(self):
            self._record()
            return NS(data=[NS(id="mistral-small-latest"), NS(id="mistral-large-4-0")])

        def _create(self, **kw):
            self._record()
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    return OpenAI, sent


@pytest.fixture
def openai_sdk(monkeypatch):
    fake = NS(**{n: type(n, (Exception,), {}) for n in ("AuthenticationError", "PermissionDeniedError", "RateLimitError",
                                                        "APITimeoutError", "APIConnectionError", "APIStatusError")})
    monkeypatch.setattr(api_openai, "openai", fake)
    return fake


def test_the_openai_client_never_sees_the_environment(tmp_path, monkeypatch, openai_sdk):
    for k, v in ENV_O.items():
        monkeypatch.setenv(k, v)
    done = NS(choices=[NS(message=NS(content="fertig", tool_calls=None), finish_reason="stop")], usage=None)
    cls, sent = openai_like([done, RuntimeError("boom")])
    monkeypatch.setattr(openai_sdk, "OpenAI", cls, raising=False)
    adapter = ApiOpenAI(api_key="eigener", base_url="https://llm.intern.example/v1")
    assert adapter.probe().ready and adapter.run(stubs.task(tmp_path)).ok
    assert not ApiOpenAI(api_key="eigener").run(stubs.task(tmp_path)).ok
    assert len(sent) >= 3
    for s in sent:
        assert s["api_key"] == "eigener" and s["organization"] is None and s["project"] is None, s
        assert s["base_url"] in ("https://llm.intern.example/v1", "https://api.mistral.ai/v1"), s
    assert {k: os.environ.get(k) for k in ENV_O} == ENV_O


# --- N2: a binding list fails closed on the endpoints of all profiles of the division ----------------------------------

def _files(root, **profiles_):
    (root / "profiles").mkdir(exist_ok=True)
    for name, llm in profiles_.items():
        (root / "profiles" / f"{name}.yaml").write_text(
            yaml.safe_dump({"division": "FB 0.0", "llm": {"binding": True, "allowed": ["api_openai"], **llm}}), encoding="utf-8")


@pytest.fixture
def made(monkeypatch):
    monkeypatch.setattr(entry, "_run", lambda ws, a, refresh, ask, provider: 0)
    return _make_recorder(monkeypatch)


def test_two_binding_profiles_only_the_second_names_the_endpoint(root, made):
    _files(root, fb00={}, fb00b={"endpoints": {"api_openai": "https://llm.intern.example/v1"}})
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", "https://llm.intern.example/v1")]


def test_the_same_address_in_several_profiles_is_one_address(root, made):
    _files(root, fb00={"endpoints": {"api_openai": "https://LLM.intern.example/v1/"}},
           fb00b={"endpoints": {"api_openai": "https://llm.intern.example:443/v1"}})
    assert _go(root, "--provider", "api_openai") == 0 and len(made) == 1


def test_different_addresses_are_refused_and_both_files_are_named(root, made, capsys):
    _files(root, fb00={"endpoints": {"api_openai": "https://a.intern.example/v1"}},
           fb00b={"endpoints": {"api_openai": "https://b.intern.example/v1"}})
    assert _go(root, "--provider", "api_openai") == 2 and made == []
    out = capsys.readouterr().out
    assert "fb00.yaml" in out and "fb00b.yaml" in out and "api_openai" in out


@pytest.mark.parametrize("entry_", [{"api_openai": "http://llm.intern.example/v1"}, {"api_opnai": "https://llm.intern.example/v1"},
                                    {"api_openai": "https://u:p@llm.intern.example/v1"}, {"api_openai": "https://x.example/v1?k=1"},
                                    {"api_openai": 5}, {"api_openai": None}, "kein Objekt"])
def test_an_unusable_entry_is_refused_and_named(root, made, capsys, entry_):
    _files(root, fb00={"endpoints": entry_})
    assert _go(root, "--provider", "api_openai") == 2 and made == []
    out = capsys.readouterr().out
    assert "fb00.yaml" in out and "llm.endpoints" in out


def test_one_valid_profile_is_used_as_before(root, made):
    _files(root, fb00={"endpoints": {"api_openai": "https://llm.intern.example/v1"}})
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", "https://llm.intern.example/v1")]


def test_without_a_binding_list_the_endpoints_do_not_stop_a_run(root, made):
    _files(root, fb00={"binding": False, "endpoints": {"api_opnai": "https://x.example"}})
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", registry.MISTRAL)]


def test_the_endpoint_rule_reads_all_profiles_of_the_division_and_no_others(root):
    ws = Workspace(root)
    _files(root, fb00={"endpoints": {"api_openai": "https://a.example/v1"}})
    (root / "profiles" / "andere.yaml").write_text(yaml.safe_dump({"division": "FB 9", "llm": {"endpoints": {"api_openai": "x"}}}),
                                                   encoding="utf-8")
    rule = profiles.endpoint_rule(ws, "FB 0.0")
    assert rule.problem == "" and rule.addresses == {"api_openai": "https://a.example/v1"}
    assert profiles.endpoint_rule(ws, "").addresses == {}


# --- N6: a personal address must be https (http only for this machine) -----------------------------------------------------

@pytest.mark.parametrize("url, safe", [("https://llm.intern.example/v1", True), ("http://localhost:8000/v1", True),
                                       ("http://127.0.0.1:8000/v1", True), ("http://[::1]:8000/v1", True),
                                       ("http://localhost:11434/v1", True), ("http://evil.localhost/v1", False),
                                       ("http://app.localhost:8080", False), ("http://llm.intern.example/v1", False),
                                       ("http://localhost.evil.example/v1", False), ("ftp://localhost/x", False),
                                       ("https://u:p@llm.example/v1", False), ("llm.example/v1", False), ("https://", False)])
def test_which_addresses_are_safe(url, safe):
    assert settings.safe_address(url) is safe


def test_a_plain_http_address_is_named_by_the_settings_and_refused_by_the_provider(root, made, capsys):
    _settings('[api_openai]\nbase_url = "http://llm.intern.example/v1"\n')
    assert "api_openai.base_url" in " ".join(settings.problems())
    assert _go(root, "--provider", "api_openai") == 2 and made == []
    assert "nicht erlaubt" in capsys.readouterr().out


@pytest.mark.parametrize("url", ["http://evil.localhost/v1", "http://app.localhost:8080"])
def test_a_name_below_localhost_is_not_this_machine(root, made, capsys, url):
    _settings(f'[api_openai]\nbase_url = "{url}"\n')
    assert "api_openai.base_url" in " ".join(settings.problems())
    assert registry.endpoint("api_openai", settings.load(), None, False)[0] is None
    assert _go(root, "--provider", "api_openai") == 2 and made == []
    assert "nicht erlaubt" in capsys.readouterr().out


def test_make_refuses_a_plain_http_address_too():
    cfg = {"api_openai": {"base_url": "http://llm.intern.example/v1"}}
    with pytest.raises(ValueError, match="nicht erlaubt"):
        registry.make("api_openai", cfg)
    with pytest.raises(ValueError):
        registry.make("api_anthropic", {"api_anthropic": {"base_url": "http://llm.intern.example"}})


def test_a_loopback_address_over_http_is_allowed(root, made):
    _settings('[api_openai]\nbase_url = "http://localhost:8000/v1"\n')
    assert settings.problems() == []
    assert _go(root, "--provider", "api_openai") == 0 and made == [("api_openai", "http://localhost:8000/v1")]
