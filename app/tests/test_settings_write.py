"""Writing the settings, the new settings values, and the key store (always the in-memory one of conftest.py)."""

import os
import tomllib

import pytest

from bam_app import settings

SECRET = "sk-sehr-geheim-0815"
REAL_SET, REAL_DELETE = settings._keyring_set, settings._keyring_delete     # taken before conftest.py replaces them


def read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


# --- save -------------------------------------------------------------------------------------------------------------

def test_save_creates_the_folder_and_the_file(tmp_path):
    path = tmp_path / "neu" / "unter" / "config.toml"
    assert settings.save({"provider": "api_openai", "api_openai": {"key_env": "MEIN_API_KEY"}}, path) == []
    assert read(path) == {"provider": "api_openai", "api_openai": {"key_env": "MEIN_API_KEY"}}
    assert [p.name for p in path.parent.iterdir()] == ["config.toml"]          # no temporary file is left


def test_save_defaults_to_the_settings_file_of_conftest(tmp_path):
    assert settings.save({"personal_account": False}) == []
    assert settings.FILE.parent.parent == tmp_path and settings.load()["personal_account"] is False


def test_save_merges_key_by_key_and_keeps_what_it_does_not_know(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('provider = "vibe_cli"\nzukunft = 3\n[api_openai]\nbase_url = "https://a.example/v1"\nkey_env = "A_API_KEY"\n'
                    'unbekannt = "bleibt"\n[api_openai.models]\nleicht = "klein"\n[andere]\nx = 1\n', encoding="utf-8")
    assert settings.save({"api_openai": {"key_env": "B_API_KEY", "models": {"mittel": "mittelgross"}}}, path) == []
    assert read(path) == {"provider": "vibe_cli", "zukunft": 3, "andere": {"x": 1},
                          "api_openai": {"base_url": "https://a.example/v1", "key_env": "B_API_KEY", "unbekannt": "bleibt",
                                         "models": {"leicht": "klein", "mittel": "mittelgross"}}}


def test_none_removes_a_key_and_an_emptied_table(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('provider = "vibe_cli"\n[vibe_cli]\nown_key = true\n[api_openai.models]\nleicht = "klein"\n', encoding="utf-8")
    assert settings.save({"provider": None, "vibe_cli": {"own_key": None}, "api_openai": {"models": {"leicht": None}}}, path) == []
    assert read(path) == {}
    assert settings.save({"api_openai": None, "workspace": None}, path) == []        # nothing there: nothing to do


def test_a_broken_file_is_not_overwritten(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("das ist [kein toml", encoding="utf-8")
    problems = settings.save({"provider": "vibe_cli"}, path)
    assert len(problems) == 1 and "TOML" in problems[0] and "config.toml" in problems[0]
    assert path.read_text(encoding="utf-8") == "das ist [kein toml"
    path.write_bytes(b'provider = "\xff"')
    assert settings.save({"provider": "vibe_cli"}, path) and path.read_bytes() == b'provider = "\xff"'


def test_a_folder_in_place_of_the_file_is_a_sentence(tmp_path):
    (tmp_path / "config.toml").mkdir()
    assert settings.save({"provider": "vibe_cli"}, tmp_path / "config.toml")


def test_an_unwritable_place_is_a_sentence_and_the_file_stays(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('provider = "vibe_cli"\n', encoding="utf-8")

    def refuse(src, dst):
        raise PermissionError(13, "gesperrt " + SECRET)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", refuse)
        problems = settings.save({"provider": "api_openai"}, path)
    assert problems and SECRET not in " ".join(problems)
    assert path.read_text(encoding="utf-8") == 'provider = "vibe_cli"\n'
    assert [p.name for p in tmp_path.iterdir()] == ["config.toml"]          # the temporary file is gone
    blocked = tmp_path / "datei"
    blocked.write_text("x", encoding="utf-8")
    assert settings.save({"provider": "vibe_cli"}, blocked / "unter" / "config.toml")      # a folder cannot be made below a file


@pytest.mark.parametrize("changes", [
    {"provider": 5}, {"provider": ""}, {"personal_account": "ja"}, {"workspace": "relativ/pfad"}, {"workspace": 7},
    {"api_openai": "x"}, {"api_openai": {"base_url": "http://llm.intern.example/v1"}}, {"api_openai": {"base_url": 4}},
    {"api_openai": {"key_env": "A B"}}, {"api_openai": {"key_env": "OPENBIS_TOKEN"}}, {"api_anthropic": {"key_env": "PYBIS_X"}},
    {"api_openai": {"key_env": "1ABC"}}, {"api_openai": {"models": {"leicht": "--böse"}}}, {"api_openai": {"models": {"leicht": 5}}},
    {"api_openai": {"models": {"extrem": "x"}}}, {"api_anthropic": {"models": "x"}}, {"vibe_cli": {"own_key": "ja"}},
    {"claude_cli": {"isolate": 1}}, {"unbekannt": 1}, {"vibe_cli": {"unbekannt": 1}}, {"api_openai": {"extra": "x"}},
    {"provider": object()}, "kein dict", {5: 1},
])
def test_a_change_that_would_not_be_read_back_is_refused(tmp_path, changes):
    path = tmp_path / "config.toml"
    path.write_text('provider = "vibe_cli"\n', encoding="utf-8")
    assert settings.save(changes, path)
    assert path.read_text(encoding="utf-8") == 'provider = "vibe_cli"\n'


def test_what_is_written_is_read_back_without_problems(tmp_path):
    path = tmp_path / "config.toml"
    changes = {"provider": "api_openai", "personal_account": False, "workspace": str(tmp_path / "Arbeit mit Leerzeichen"),
               "claude_cli": {"isolate": True}, "vibe_cli": {"own_key": True},
               "api_openai": {"base_url": "https://router.eu.requesty.ai/v1", "key_env": "REQUESTY_API_KEY",
                              "models": {"leicht": "anthropic/claude-sonnet-5-5", "mittel": "claude-sonnet-5-5@eu"}},
               "api_anthropic": {"models": {"schwer": "claude-opus-5-5"}}}
    assert settings.save(changes, path) == []
    assert settings.problems(path) == []
    assert settings.load(path) == changes
    assert settings.save({"api_openai": {"base_url": "http://localhost:8000/v1"}}, path) == []


def test_save_never_raises(tmp_path, monkeypatch):
    import tempfile

    def boom(**kw):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(tempfile, "mkstemp", boom)
    problems = settings.save({"provider": "vibe_cli"}, tmp_path / "c.toml")
    assert problems and SECRET not in " ".join(problems) and "RuntimeError" in " ".join(problems)


# --- the new values of the settings -----------------------------------------------------------------------------------

def test_workspace_must_be_an_absolute_path(tmp_path):
    path = tmp_path / "config.toml"
    good = str(tmp_path / "Arbeitsordner")
    path.write_text(f"workspace = '{good}'\n", encoding="utf-8")
    assert settings.load(path)["workspace"] == good and settings.problems(path) == []
    for bad in ("'relativ'", "5", "''", "'~/x'"):
        path.write_text(f"workspace = {bad}\n", encoding="utf-8")
        assert "workspace" not in settings.load(path) and "workspace" in " ".join(settings.problems(path)), bad


def test_model_tables_are_read_value_by_value(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[api_openai.models]\nleicht = "anthropic/claude-sonnet-5-5"\nmittel = "claude-sonnet-5-5@eu"\n'
                    'schwer = "--option"\nextrem = "x"\n[api_anthropic.models]\nleicht = 5\n[vibe_cli]\nown_key = true\n', encoding="utf-8")
    cfg = settings.load(path)
    assert cfg["api_openai"]["models"] == {"leicht": "anthropic/claude-sonnet-5-5", "mittel": "claude-sonnet-5-5@eu"}
    assert "api_anthropic" not in cfg and cfg["vibe_cli"] == {"own_key": True}
    text = " ".join(settings.problems(path))
    assert "api_openai.models.schwer" in text and "extrem" in text and "api_anthropic.models.leicht" in text


def test_a_bad_key_env_is_ignored_with_a_sentence(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[api_openai]\nkey_env = "OPENBIS_TOKEN"\n[api_anthropic]\nkey_env = "A B"\n', encoding="utf-8")
    assert settings.load(path) == {"provider": "claude_cli", "personal_account": True}
    assert "api_openai.key_env" in " ".join(settings.problems(path))


# --- the key store ----------------------------------------------------------------------------------------------------

def test_a_key_goes_to_the_store_and_is_found_but_never_returned(keys):
    assert not settings.has_key("MEIN_API_KEY")
    assert settings.store_key("MEIN_API_KEY", f"  {SECRET}  ") == ""
    assert keys == {"MEIN_API_KEY": SECRET}                       # stripped
    assert settings.has_key("MEIN_API_KEY") and settings.api_key("MEIN_API_KEY") == SECRET
    assert settings.forget_key("MEIN_API_KEY") == "" and keys == {} and not settings.has_key("MEIN_API_KEY")
    assert settings.forget_key("MEIN_API_KEY") == ""              # nothing there: still fine


def test_has_key_sees_the_environment_too(monkeypatch):
    monkeypatch.setenv("BAM_APP_UMGEBUNGS_API_KEY", "x")
    assert settings.has_key("BAM_APP_UMGEBUNGS_API_KEY") is True


@pytest.mark.parametrize("name", ["", "1ABC", "A B", "A-B", "A=B", None, 5, "OPENBIS_TOKEN", "my_pybis_key", "KEY\n"])
def test_a_bad_name_is_refused_everywhere(keys, name):
    assert settings.store_key(name, SECRET) and settings.forget_key(name) and keys == {} and settings.has_key(name) is False


@pytest.mark.parametrize("value", ["", "   ", "a b", "a\nb", "a\tb", "a\x00b", "a\x1bb", "a b", "a​b", "x" * 4097, None, 5, b"abc"])
def test_a_bad_value_is_refused_and_not_named(keys, value):
    problem = settings.store_key("MEIN_API_KEY", value)
    assert problem and keys == {}
    if isinstance(value, str) and value.strip():
        assert value.strip() not in problem


def test_the_longest_allowed_value_is_stored(keys):
    assert settings.store_key("MEIN_API_KEY", "x" * 4096) == "" and len(keys["MEIN_API_KEY"]) == 4096


def test_the_store_failing_gives_a_sentence_without_the_key(keys, monkeypatch):
    def broken(name, value):
        raise RuntimeError(f"Backend sagt {value}")

    monkeypatch.setattr(settings, "_keyring_set", broken)
    problem = settings.store_key("MEIN_API_KEY", SECRET)
    assert problem and SECRET not in problem
    monkeypatch.setattr(settings, "_keyring_delete", lambda name: (_ for _ in ()).throw(RuntimeError(SECRET)))
    assert settings.forget_key("MEIN_API_KEY") and SECRET not in settings.forget_key("MEIN_API_KEY")


def test_the_real_hooks_on_a_fake_keyring_module(monkeypatch):
    import sys
    import types

    store = {}
    errors = types.SimpleNamespace(PasswordDeleteError=type("PasswordDeleteError", (Exception,), {}))

    def delete(service, name):
        if (service, name) not in store:
            raise errors.PasswordDeleteError("nicht da")
        del store[(service, name)]

    fake = types.SimpleNamespace(set_password=lambda s, n, v: store.__setitem__((s, n), v), delete_password=delete, errors=errors)
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.setitem(sys.modules, "keyring.errors", errors)
    assert REAL_SET("MEIN_API_KEY", SECRET) == "" and store == {("bam_app", "MEIN_API_KEY"): SECRET}
    assert REAL_DELETE("MEIN_API_KEY") == "" and store == {}
    assert REAL_DELETE("MEIN_API_KEY") == ""                   # nothing stored: as good as deleted
    fake.set_password = lambda s, n, v: (_ for _ in ()).throw(RuntimeError(v))
    out = REAL_SET("MEIN_API_KEY", SECRET)
    assert out.startswith("Der Schlüsselspeicher des Betriebssystems ist nicht erreichbar") and SECRET not in out


def test_a_missing_keyring_package_is_a_sentence(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "keyring", None)
    monkeypatch.setitem(sys.modules, "keyring.errors", None)
    assert REAL_SET("MEIN_API_KEY", SECRET).startswith("Der Schlüsselspeicher des Betriebssystems ist nicht erreichbar")
    assert REAL_DELETE("MEIN_API_KEY").startswith("Der Schlüsselspeicher")


def test_no_test_reaches_the_real_store(keys):
    for hook in ("_keyring", "_keyring_set", "_keyring_delete"):
        assert getattr(settings, hook).__module__ != "bam_app.settings", hook
