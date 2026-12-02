import stubs  # noqa: F401
import yaml

from bam_app import __main__ as entry
from bam_app import settings
from bam_app.__main__ import main
from bam_app.providers import registry
from bam_app.providers.base import Probe, ProviderError, RunResult

REAL_KEYRING = settings._keyring     # taken before conftest.py replaces it for each test

# conftest.py points settings.FILE at a file that does not exist and makes the key store empty: nothing here reads
# the person's settings or keys, and nothing here starts claude or vibe (registry.make only constructs).


def test_settings_file_and_keys(tmp_path, monkeypatch):
    assert settings.load(tmp_path / "fehlt.toml") == {"provider": "claude_cli", "personal_account": True}
    path = tmp_path / "config.toml"
    path.write_text('provider = "api_openai"\npersonal_account = false\n\n[api_openai]\nbase_url = "https://llm.intern.example/v1"\n'
                    'key_env = "BAM_APP_INTERN_API_KEY"\n', encoding="utf-8")
    cfg = settings.load(path)
    assert cfg["provider"] == "api_openai" and cfg["api_openai"]["base_url"].startswith("https://llm.intern")
    assert settings.problems(path) == []
    monkeypatch.setenv("BAM_APP_INTERN_API_KEY", "abc")
    assert settings.api_key("BAM_APP_INTERN_API_KEY") == "abc"
    monkeypatch.delenv("BAM_APP_INTERN_API_KEY")
    monkeypatch.setattr(settings, "_keyring", lambda name: "aus dem Schlüsselspeicher" if name == "BAM_APP_INTERN_API_KEY" else None)
    assert settings.api_key("BAM_APP_INTERN_API_KEY") == "aus dem Schlüsselspeicher" and settings.api_key("ANDERER") is None


def test_the_default_settings_file_is_not_the_persons(tmp_path):
    assert settings.FILE.parent.parent == tmp_path and not settings.FILE.exists()
    assert settings.load() == {"provider": "claude_cli", "personal_account": True} and settings.problems() == []


def test_a_broken_settings_file_gives_the_defaults_and_a_sentence(tmp_path):
    defaults = {"provider": "claude_cli", "personal_account": True}
    path = tmp_path / "config.toml"
    path.write_text("das ist [kein toml", encoding="utf-8")
    assert settings.load(path) == defaults and "config.toml" in settings.problems(path)[0]
    path.write_bytes(b"provider = \"\xff\xfe\"")                       # not UTF-8
    assert settings.load(path) == defaults and len(settings.problems(path)) == 1
    assert settings.load(tmp_path) == defaults and settings.problems(tmp_path) == []     # a folder: like a missing file


def test_wrong_types_are_ignored_value_by_value(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('provider = 7\npersonal_account = "ja"\napi_openai = "x"\n\n[api_anthropic]\nbase_url = 5\nkey_env = "BAM_APP_MEIN_API_KEY"\n'
                    '[claude_cli]\nisolate = "ja"\n[vibe_cli]\nx = 1\n', encoding="utf-8")
    cfg = settings.load(path)
    assert cfg == {"provider": "claude_cli", "personal_account": True, "api_anthropic": {"key_env": "BAM_APP_MEIN_API_KEY"}}
    text = " ".join(settings.problems(path))
    for part in ("provider", "personal_account", "api_openai", "api_anthropic.base_url", "claude_cli.isolate"):
        assert part in text


def test_api_key_never_raises_and_only_looks_up_variable_names(monkeypatch):
    def broken(name):
        raise RuntimeError("Schlüsselspeicher gesperrt")

    monkeypatch.setattr(settings, "_keyring", broken)
    assert settings.api_key("GIBT_ES_NICHT_XY") is None
    for bad in ("", "1ABC", "A B", "A-B", "A=B", None, 5, "KEY\n"):
        assert settings.api_key(bad) is None
    monkeypatch.setenv("BAM_APP_MEIN_API_KEY", "  geheim \n")
    assert settings.api_key("BAM_APP_MEIN_API_KEY") == "geheim"
    monkeypatch.setenv("BAM_APP_MEIN_API_KEY", "   ")
    assert settings.api_key("BAM_APP_MEIN_API_KEY") is None
    monkeypatch.delenv("BAM_APP_MEIN_API_KEY")
    monkeypatch.setattr(settings, "_keyring", lambda name: "  ")
    assert settings.api_key("BAM_APP_MEIN_API_KEY") is None
    monkeypatch.setattr(settings, "_keyring", lambda name: 5)
    assert settings.api_key("BAM_APP_MEIN_API_KEY") is None


def test_the_keyring_failing_gives_no_key(monkeypatch):
    import sys
    import types

    def dead(service, name):
        raise RuntimeError("kein Backend")

    monkeypatch.setattr(settings, "_keyring", REAL_KEYRING)          # the real lookup, but on a fake keyring module
    monkeypatch.setitem(sys.modules, "keyring", types.SimpleNamespace(get_password=dead))
    assert settings._keyring("IRGENDWAS") is None
    monkeypatch.setitem(sys.modules, "keyring", None)                   # not installed
    assert settings._keyring("IRGENDWAS") is None


def test_registry_builds_every_provider_with_its_settings(monkeypatch):
    monkeypatch.setenv("BAM_APP_X_API_KEY", "m")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(settings, "_keyring", lambda name: None)
    cfg = {"provider": "vibe_cli", "personal_account": False, "api_openai": {"base_url": "https://x.example/v1", "key_env": "BAM_APP_X_API_KEY"}}
    overrides = {"claude_cli": {"schwer": "claude-fable-5-2"}}
    made = {pid: registry.make(pid, cfg, overrides) for pid in registry.IDS}
    assert [p.id for p in made.values()] == list(registry.IDS) == ["claude_cli", "vibe_cli", "api_anthropic", "api_openai"]
    assert made["claude_cli"].personal_account is False and made["claude_cli"].overrides == overrides
    assert made["api_openai"].base_url == "https://x.example/v1" and made["api_openai"].has_key
    assert not made["api_anthropic"].has_key           # no key of its own: it will not run (no SDK credentials from the environment)


def test_registry_names_the_variable_of_the_key_and_never_shows_the_key(monkeypatch):
    monkeypatch.setenv("BAM_APP_INTERN_API_KEY", "streng-geheim")
    cfg = {"api_openai": {"key_env": "BAM_APP_INTERN_API_KEY"}, "api_anthropic": {"key_env": "ANDERS_API_KEY"}}
    openai, anthropic = registry.make("api_openai", cfg), registry.make("api_anthropic", cfg)
    assert openai.key_env == "BAM_APP_INTERN_API_KEY" and anthropic.key_env == "ANDERS_API_KEY"
    assert openai.has_key and not anthropic.has_key
    assert "streng-geheim" not in repr(openai) and "streng-geheim" not in str(vars(openai).keys())
    default = registry.make("api_openai", {})
    assert default.key_env == "MISTRAL_API_KEY" and registry.make("api_anthropic", {}).key_env == "ANTHROPIC_API_KEY"


def test_registry_survives_a_settings_dictionary_with_wrong_values():
    cfg = {"personal_account": "nein", "claude_cli": "x", "api_anthropic": 3, "api_openai": {"base_url": 4, "key_env": [], "extra": "x"}}
    made = [registry.make(pid, cfg) for pid in registry.IDS]
    assert made[0].personal_account is True and made[3].key_env == "MISTRAL_API_KEY" and made[3].extra == {}


def test_registry_refuses_an_unknown_id_in_german():
    import pytest

    with pytest.raises(ValueError, match="Unbekannter KI-Anbieter „gibt_es_nicht“"):
        registry.make("gibt_es_nicht", {})


def test_probe_all_probes_each_once_in_order_and_never_raises(monkeypatch):
    calls = []

    class Fake:
        def __init__(self, pid):
            self.pid = pid

        def probe(self):
            calls.append(self.pid)
            if self.pid == "vibe_cli":
                raise OSError("Schlüssel sk-geheim")
            return Probe(True, "bereit")

    def make(pid, cfg, overrides=None, base_url=None, personal_models=False):
        if pid == "api_anthropic":
            raise KeyError("sk-geheim")
        return Fake(pid)

    monkeypatch.setattr(registry, "make", make)
    result = registry.probe_all({})
    assert list(result) == list(registry.IDS) and calls == ["claude_cli", "vibe_cli", "api_openai"]
    assert result["claude_cli"].ready and not result["vibe_cli"].ready and not result["api_anthropic"].ready
    assert result["vibe_cli"].detail == "OSError" and result["api_anthropic"].detail == "KeyError"
    assert "geheim" not in repr(result)


def test_doctor_lists_every_provider(monkeypatch, capsys):
    class Fake:
        def __init__(self, pid, probe):
            self.id, self._probe = pid, probe

        def probe(self):
            return self._probe

    probes = {"claude_cli": Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login", "2.1.197"),
              "vibe_cli": Probe(True, "bereit", "", "2.26.1"), "api_anthropic": Probe(False, "nicht installiert", "pip"),
              "api_openai": Probe(True, "bereit", "https://api.mistral.ai/v1")}
    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Fake(pid, probes[pid]))
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "claude_cli" in out and "nicht angemeldet" in out and "claude auth login" in out
    assert "vibe_cli" in out and "bereit" in out and "2.26.1" in out
    assert "Fachbereich" not in out and "Einstellungen:" not in out


def test_doctor_shows_the_problems_of_the_settings_file_but_no_key(tmp_path, monkeypatch, capsys):
    settings.FILE.parent.mkdir(parents=True)
    settings.FILE.write_text('personal_account = "ja"\n[api_openai]\nkey_env = "BAM_APP_INTERN_API_KEY"\n', encoding="utf-8")
    monkeypatch.setenv("BAM_APP_INTERN_API_KEY", "streng-geheim")
    monkeypatch.setattr(registry, "probe_all", lambda cfg, overrides=None: {pid: Probe(True, "bereit") for pid in registry.IDS})
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "personal_account" in out and "streng-geheim" not in out


def test_doctor_ends_with_a_sentence_on_ctrl_c_or_a_closed_input(monkeypatch, capsys):
    for stop in (KeyboardInterrupt, EOFError):
        def probe_all(cfg, overrides=None, stop=stop):
            raise stop()

        monkeypatch.setattr(registry, "probe_all", probe_all)
        assert main(["doctor"]) == 130
        assert "Abgebrochen." in capsys.readouterr().out


class Writes:
    id = "vibe_cli"
    seen = None

    def probe(self):
        return Probe(True, "bereit")

    def run(self, task, on_event=None):
        Writes.seen = task.workdir
        (task.out / "wort.txt").write_text("ok", encoding="utf-8")
        return RunResult(ok=True, cost=0.05)


def test_doctor_try_runs_a_tiny_task(monkeypatch, capsys):
    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Writes())
    assert main(["doctor", "--try", "vibe_cli"]) == 0
    out = capsys.readouterr().out
    assert "besteht" in out and "0.05" in out
    assert "nicht für vertrauliche Inhalte" in out                   # a command-line provider: the notice comes first
    assert not Writes.seen.exists()                                   # the temporary folder is gone

    class Lazy(Writes):
        def run(self, task, on_event=None):
            Writes.seen = task.workdir
            return RunResult(ok=True)

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Lazy())
    assert main(["doctor", "--try", "vibe_cli"]) == 1
    assert "nicht geschrieben" in capsys.readouterr().out and not Writes.seen.exists()


def test_doctor_try_says_unknown_cost_and_gives_no_notice_to_an_api_provider(monkeypatch, capsys):
    class Api(Writes):
        id = "api_openai"

        def run(self, task, on_event=None):
            super().run(task)
            return RunResult(ok=True, cost=None)

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Api())
    assert main(["doctor", "--try", "api_openai"]) == 0
    out = capsys.readouterr().out
    assert "Kosten unbekannt" in out and "0.00" not in out and "vertrauliche" not in out


def test_doctor_try_reports_a_failed_run_and_a_provider_that_is_not_ready(monkeypatch, capsys):
    class Fails(Writes):
        def run(self, task, on_event=None):
            Writes.seen = task.workdir
            return RunResult(ok=False, error=ProviderError.LIMIT, message="Das Limit ist erreicht.")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Fails())
    assert main(["doctor", "--try", "vibe_cli"]) == 1
    out = capsys.readouterr().out
    assert "gescheitert" in out and "Das Limit ist erreicht." in out and not Writes.seen.exists()

    class NotReady(Writes):
        def probe(self):
            return Probe(False, "nicht angemeldet", "Im Terminal anmelden")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: NotReady())
    assert main(["doctor", "--try", "vibe_cli"]) == 1
    assert "nicht angemeldet" in capsys.readouterr().out


def test_doctor_try_removes_its_folder_on_ctrl_c(monkeypatch, capsys):
    class Interrupted(Writes):
        def run(self, task, on_event=None):
            Writes.seen = task.workdir
            raise KeyboardInterrupt

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: Interrupted())
    assert main(["doctor", "--try", "vibe_cli"]) == 130
    assert "Abgebrochen." in capsys.readouterr().out and not Writes.seen.exists()


def test_run_refuses_a_provider_that_is_not_ready(root, monkeypatch, capsys):
    class NotReady:
        id = "claude_cli"

        def probe(self):
            return Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: NotReady())
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "claude_cli", "--offline"]) == 2
    assert "claude auth login" in capsys.readouterr().out


def _profile(root, **llm):
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "fb00.yaml").write_text(yaml.safe_dump({"division": "FB 0.0", "llm": llm}, allow_unicode=True), encoding="utf-8")


def _built(monkeypatch, ready=True, pid="api_openai"):
    built = []

    class Ready:
        id = pid

        def probe(self):
            return Probe(ready, "bereit")

    monkeypatch.setattr(registry, "make", lambda p, cfg, overrides=None, base_url=None, **kw: built.append((p, overrides, kw)) or Ready())
    monkeypatch.setattr(entry, "_run", lambda ws, a, refresh, ask, provider: 0)
    return built


def test_run_refuses_a_provider_the_division_does_not_allow_before_anything_is_built(root, monkeypatch, capsys):
    _profile(root, allowed=["api_openai", "vibe_cli"], binding=True)
    built = _built(monkeypatch)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "claude_cli", "--offline"]) == 2
    out = capsys.readouterr().out
    assert "lässt den KI-Anbieter „claude_cli“ nicht zu" in out and "Erlaubt: vibe_cli, api_openai" in out and built == []
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 0
    assert built[0][0] == "api_openai"


def test_personal_models_apply_only_where_the_division_list_is_not_binding(root, monkeypatch, capsys):
    """A person's own models per tier must not go around a binding division list (the model decides where data goes)."""
    built = _built(monkeypatch)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 0
    assert built[-1][2].get("personal_models") is True            # no profile: the person decides
    _profile(root, allowed=["api_openai"], binding=False)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 0
    assert built[-1][2].get("personal_models") is True            # a recommendation only
    _profile(root, allowed=["api_openai"], binding=True)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 0
    assert built[-1][2].get("personal_models") is False           # binding: only the profile's models or the table


def test_run_shows_the_sentence_when_the_settings_do_not_fit(root, monkeypatch, capsys):
    def make(p, cfg, overrides=None, base_url=None, **kw):
        raise ValueError("Der Schlüsselname REQUESTY_API_KEY gehört zu Requesty.")

    monkeypatch.setattr(registry, "make", make)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 2
    assert "gehört zu Requesty" in capsys.readouterr().out


def test_doctor_try_uses_the_persons_models(monkeypatch, capsys):
    seen = {}

    class NotReady:
        id = "api_openai"

        def probe(self):
            return Probe(False, "nicht angemeldet", "")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, **kw: seen.update(kw) or NotReady())
    assert main(["doctor", "--try", "api_openai"]) == 1
    assert seen.get("personal_models") is True


def test_run_refuses_when_the_rule_cannot_be_determined(root, monkeypatch, capsys):
    (root / "profiles").mkdir()
    (root / "profiles" / "fb00.yaml").write_text("division: [unbalanced\n", encoding="utf-8")
    built = _built(monkeypatch)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 2
    assert "Fachbereichsprofil" in capsys.readouterr().out and built == []


def test_a_default_in_the_profile_or_the_settings_cannot_get_around_the_rule(root, monkeypatch, capsys):
    _profile(root, allowed=["vibe_cli"], binding=True, default="api_openai")
    built = _built(monkeypatch)
    assert main(["--workspace", str(root), "run", "synthese", "--offline"]) == 2          # the profile's own default
    assert "„api_openai“ nicht zu" in capsys.readouterr().out and built == []
    _profile(root, allowed=["vibe_cli"], binding=True)
    settings.FILE.parent.mkdir(parents=True)
    settings.FILE.write_text('provider = "api_anthropic"\n', encoding="utf-8")             # the person's own default
    assert main(["--workspace", str(root), "run", "synthese", "--offline"]) == 2
    assert "„api_anthropic“ nicht zu" in capsys.readouterr().out and built == []
    settings.FILE.write_text('provider = "gibt_es_nicht"\n', encoding="utf-8")
    assert main(["--workspace", str(root), "run", "synthese", "--offline"]) == 2
    assert "Unbekannter KI-Anbieter" in capsys.readouterr().out and built == []


def test_the_profile_default_and_models_are_used_when_allowed(root, monkeypatch, capsys):
    _profile(root, default="vibe_cli", models={"vibe_cli": {"schwer": "x"}})
    built = _built(monkeypatch, pid="vibe_cli")
    assert main(["--workspace", str(root), "run", "synthese", "--offline"]) == 0
    assert [b[:2] for b in built] == [("vibe_cli", {"vibe_cli": {"schwer": "x"}})]
    assert "nicht für vertrauliche Inhalte" in capsys.readouterr().out


def test_replay_stays_possible_whatever_the_division_allows(root, tmp_path, monkeypatch, capsys):
    _profile(root, allowed=["api_openai"], binding=True)
    built = _built(monkeypatch)
    assert main(["--workspace", str(root), "run", "synthese", "--replay", str(tmp_path), "--offline"]) == 0
    assert built == []


def test_run_says_why_a_provider_is_not_ready_and_never_raises(root, monkeypatch, capsys):
    _built(monkeypatch, ready=False)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 2
    assert "nicht bereit" in capsys.readouterr().out

    def boom(pid, cfg, overrides=None, base_url=None, **kw):
        raise RuntimeError("sk-geheim")

    monkeypatch.setattr(registry, "make", boom)
    assert main(["--workspace", str(root), "run", "synthese", "--provider", "api_openai", "--offline"]) == 2
    out = capsys.readouterr().out
    assert "RuntimeError" in out and "geheim" not in out
