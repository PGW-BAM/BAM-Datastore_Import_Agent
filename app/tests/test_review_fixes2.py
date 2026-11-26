"""Confirmation round on 2a9766a: saving is serialised, a custom key stays away from the presets' addresses, only the app's
own names are read from the environment, and the minor findings."""

import os
import threading
import tomllib

import pytest
import stubs
from test_api_openai import Client, call, reply, sdk  # noqa: F401 - sdk is an autouse fixture there

from bam_app import settings
from bam_app.providers import api_openai, models, presets, registry
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.vibe_cli import _scrub_folder

EVIL = "https://evil.example/v1"
REQUESTY_EU = "https://router.eu.requesty.ai/v1"
MISTRAL = "https://api.mistral.ai/v1"


def read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


# --- I-new-1: saving is serialised, the note belongs to the thread ---------------------------------------------------

def test_two_threads_saving_at_once_lose_nothing_and_see_only_their_own_note(tmp_path):
    path = tmp_path / "config.toml"
    for round_ in range(30):
        path.write_bytes(b"# Kommentar\n")
        seen, barrier = {}, threading.Barrier(2)

        def good():
            barrier.wait()
            seen["good"] = (settings.save({"claude_cli": {"isolate": True}}, path), settings.last_note())

        def bad():
            barrier.wait()
            seen["bad"] = (settings.save({"provider": 5}, path), settings.last_note())

        def other():
            barrier.wait()
            seen["other"] = (settings.save({"vibe_cli": {"own_key": True}}, path), settings.last_note())

        threads = [threading.Thread(target=f) for f in (good, other if round_ % 2 else bad)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if round_ % 2:
            assert seen["good"][0] == [] and seen["other"][0] == [], round_
            assert read(path) == {"claude_cli": {"isolate": True}, "vibe_cli": {"own_key": True}}, round_
            assert sum(1 for k in ("good", "other") if "Kommentare" in seen[k][1]) == 1       # only the first one lost comments
        else:
            assert seen["good"][0] == [] and "Kommentare" in seen["good"][1], round_
            assert seen["bad"][0] and seen["bad"][1] == "", round_
            assert read(path) == {"claude_cli": {"isolate": True}}
        for p in tmp_path.iterdir():
            p.unlink()


def test_the_note_of_another_thread_is_not_mine(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(b"# x\n")
    t = threading.Thread(target=lambda: settings.save({"claude_cli": {"isolate": True}}, path))
    t.start()
    t.join()
    assert settings.last_note() == ""


def test_replace_is_retried_on_a_permission_error(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "belegt")
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    monkeypatch.setattr("bam_app.settings.time.sleep", lambda s: None)
    assert settings.save({"provider": "vibe_cli"}, path) == [] and len(calls) == 3 and read(path) == {"provider": "vibe_cli"}
    calls.clear()
    monkeypatch.setattr(os, "replace", lambda s, d: (calls.append(1), (_ for _ in ()).throw(PermissionError(13, "belegt")))[1])
    assert settings.save({"provider": "api_openai"}, path) and len(calls) == 5
    assert read(path) == {"provider": "vibe_cli"} and [p.name for p in tmp_path.iterdir()] == ["config.toml"]


def test_an_earlier_backup_is_not_overwritten(tmp_path):
    path = tmp_path / "config.toml"
    olds = [f"# Notiz {i}\nprovider = \"vibe_cli\"\n".encode() for i in range(7)]
    names = ["config.toml.bak"] + [f"config.toml.bak{i}" for i in range(2, 6)]
    for i in range(5):
        path.write_bytes(olds[i])
        assert settings.save({"personal_account": bool(i % 2)}, path) == []
        os.utime(tmp_path / names[i], (1_000_000 + i, 1_000_000 + i))
        assert "Kommentare" in settings.last_note() and names[i] in settings.last_note()
    assert [(tmp_path / n).read_bytes() for n in names] == olds[:5]
    path.write_bytes(olds[5])
    assert settings.save({"personal_account": True}, path) == []
    assert (tmp_path / "config.toml.bak").read_bytes() == olds[5]                 # the oldest is reused
    assert [(tmp_path / n).read_bytes() for n in names[1:]] == olds[1:5]
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["config.toml", *names])


# --- I-new-2: a custom key stays away from the presets' addresses --------------------------------------------------------

def test_the_custom_key_name_has_an_owner():
    assert presets.key_owner("BAM_APP_CUSTOM_API_KEY") == "custom" and presets.key_owner("bam_app_custom_api_key") == "custom"
    assert presets.key_owner("X_API_KEY") is None


@pytest.mark.parametrize("cfg", [{"api_openai": {"key_env": "BAM_APP_CUSTOM_API_KEY", "base_url": REQUESTY_EU}},
                                 {"api_openai": {"key_env": "BAM_APP_CUSTOM_API_KEY"}},
                                 {"api_openai": {"key_env": "BAM_APP_CUSTOM_API_KEY", "base_url": MISTRAL}}])
def test_the_custom_key_is_refused_for_a_preset_address(cfg):
    with pytest.raises(ValueError, match="BAM_APP_CUSTOM_API_KEY"):
        registry.make("api_openai", cfg)
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "BAM_APP_CUSTOM_API_KEY", "base_url": EVIL}}, base_url=REQUESTY_EU)


def test_the_custom_key_goes_to_a_custom_address(keys):
    keys["BAM_APP_CUSTOM_API_KEY"] = "eigener-schluessel"
    a = registry.make("api_openai", {"api_openai": {"key_env": "BAM_APP_CUSTOM_API_KEY", "base_url": EVIL}})
    assert a.has_key and a.key_env == "BAM_APP_CUSTOM_API_KEY"


def test_save_drops_a_custom_key_name_when_the_address_becomes_a_preset(tmp_path):
    path = tmp_path / "config.toml"
    for url in (REQUESTY_EU, MISTRAL, None):
        path.write_text(f'[api_openai]\nbase_url = "{EVIL}"\nkey_env = "BAM_APP_CUSTOM_API_KEY"\n', encoding="utf-8")
        assert settings.save({"api_openai": {"base_url": url}}, path) == []
        assert "key_env" not in read(path).get("api_openai", {}), url
    path.write_text(f'[api_openai]\nbase_url = "{EVIL}"\nkey_env = "BAM_APP_CUSTOM_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": "https://anders.example/v1"}}, path) == []
    assert read(path)["api_openai"]["key_env"] == "BAM_APP_CUSTOM_API_KEY"


@pytest.mark.parametrize("name", ["REQUESTY_API_KEY", "MISTRAL_API_KEY", "BAM_APP_CUSTOM_API_KEY", "mistral_api_key"])
def test_api_anthropic_refuses_a_name_that_belongs_to_another_service(name):
    with pytest.raises(ValueError, match="gehört"):
        registry.make("api_anthropic", {"api_anthropic": {"key_env": name}})


def test_api_anthropic_keeps_its_own_name_and_unowned_names(keys):
    assert registry.make("api_anthropic", {}).key_env == "ANTHROPIC_API_KEY"
    keys["MEIN_API_KEY"] = "schluessel-12345"
    a = registry.make("api_anthropic", {"api_anthropic": {"key_env": "MEIN_API_KEY"}})
    assert a.key_env == "MEIN_API_KEY" and a.has_key


# --- the environment rule ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["MISTRAL_API_KEY", "REQUESTY_API_KEY", "ANTHROPIC_API_KEY", "VIBE_MISTRAL_API_KEY",
                                  "BAM_APP_CUSTOM_API_KEY", "BAM_APP_ANDERS_API_KEY", "bam_app_klein_api_key"])
def test_the_apps_own_names_are_read_from_the_environment(monkeypatch, name):
    monkeypatch.setenv(name, "  aus-der-umgebung  ")
    assert settings.api_key(name) == "aus-der-umgebung" and settings.has_key(name)


@pytest.mark.parametrize("name", ["OPENAI_API_KEY", "X_API_KEY", "INTERN_API_KEY", "AWS_API_KEY", "MY_BAM_APP_API_KEY"])
def test_any_other_name_is_looked_up_only_in_the_key_store(monkeypatch, keys, name):
    monkeypatch.setenv(name, "fremder-schluessel")
    assert settings.api_key(name) is None and not settings.has_key(name)
    assert settings.store_key(name, "gespeicherter-schluessel") == ""
    assert settings.api_key(name) == "gespeicherter-schluessel" and settings.has_key(name)


def test_a_foreign_key_in_the_environment_is_not_used_because_a_setting_names_it(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fremd-1234567")
    a = registry.make("api_openai", {"api_openai": {"key_env": "OPENAI_API_KEY", "base_url": EVIL}})
    assert not a.has_key


# --- M-new-1, M-new-2 ----------------------------------------------------------------------------------------------------

def test_cost_floor_ignores_free_entries():
    table = {"prices": {"lokal": [0, 0], "a": [1.0, 4.0], "b": [3.0, 2.0]}}
    assert models.cost_floor(1_000_000, 1_000_000, table) == pytest.approx(1.0 + 2.0)
    assert models.cost_floor(1_000_000, 1_000_000, {"prices": {"lokal": [0, 0], "x": [0, 5.0]}}) == pytest.approx(5.0)   # input: no price > 0
    assert models.cost_floor(1_000_000, 1_000_000, {"prices": {"lokal": [0, 0], "x": [0.0, 0.0]}}) == 0.0              # nothing above 0
    assert models.cost_floor(1_000_000, 1_000_000, {"prices": {"a": [2.0, 3.0], "x": [0, 0]}}) == pytest.approx(5.0)


def turn(cost, inp=200_000, out=50_000):
    r = reply([call("liste", {})], inp=inp, out=out)
    if cost is not None:
        r.usage.cost = cost
    return r


def test_the_limit_message_says_why_for_a_model_without_a_price(tmp_path):
    r = ApiOpenAI(client=Client(turn(0.0001), turn(0.0001))).run(stubs.task(tmp_path, max_cost=0.2))
    assert "überschritten" in r.message and "ohne Preis in der Tabelle der App" in r.message and "niedrigsten Preis" in r.message
    assert "ohne Preis in der Tabelle der App" in open(r.log, encoding="utf-8").read()
    r = ApiOpenAI(client=Client(turn(None), turn(None))).run(stubs.task(tmp_path, max_cost=0.2))
    assert "ohne Preis in der Tabelle der App" in r.message and "höchsten Preis" in r.message
    r = ApiOpenAI(client=Client(turn(None, inp=900_000), turn(None)), overrides={"api_openai": {"mittel": "claude-sonnet-5-5"}}).run(
        stubs.task(tmp_path, max_cost=1.0))
    assert "überschritten" in r.message and "ohne Preis" not in r.message              # a model with a price: no extra sentence


# --- M-new-3: workspace ---------------------------------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
@pytest.mark.parametrize("path_", ["D:\\a:strom", "D:\\a\\b:x:$DATA", "D:\\ordner \\x", "D:\\ordner.\\x", "D:\\x\\y.",
                                   "D:\\a\u202eb", "D:\\a\u200bb", "D:\\COM\u00b9", "D:\\x\\LPT\u00b2.txt", "D:\\x\\LPT\u00b3",
                                   "\\\\srv", "\\\\srv\\", "//srv", "\\\\"])
def test_more_refused_workspace_paths(path_):
    assert settings.valid_workspace(path_) is False


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
@pytest.mark.parametrize("path_", ["D:\\aux_data", "D:\\console", "D:\\BAM Arbeit\\Projekte", "Z:\\Freigabe\\x", "\\\\srv\\share",
                                   "\\\\srv\\share\\Fachbereich", "D:\\" + "a" * 200 + "\\" + "b" * 200, "D:\\com10", "D:\\x\\.versteckt"])
def test_what_passed_before_still_passes(path_):
    assert settings.valid_workspace(path_) is True


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
def test_system_folders_themselves_are_refused_but_not_their_subfolders(monkeypatch):
    for var, value in (("SystemRoot", "D:\\Windows"), ("ProgramFiles", "D:\\Programme"), ("ProgramFiles(x86)", "D:\\Programme (x86)"),
                       ("ProgramData", "D:\\Daten"), ("USERPROFILE", "D:\\Benutzer\\ich")):
        monkeypatch.setenv(var, value)
        assert settings.valid_workspace(value) is False, var
        assert settings.valid_workspace(value.lower() + "\\") is False, var
        assert settings.valid_workspace(value.replace("\\", "/").upper()) is False, var
        assert settings.valid_workspace(value + "\\Arbeit") is True, var
        monkeypatch.delenv(var)
        assert settings.valid_workspace(value) is True, var


# --- M-new-4: the clean-up does not write through a planted hard link ----------------------------------------------------

@pytest.mark.parametrize("planted", ["export.json.bam-tmp", "export.json.tmp", "export.json.bam-tmp.tmp", "tmp", ".tmp"])
def test_scrub_does_not_write_through_a_hard_link_under_a_temporary_name(tmp_path, planted):
    outside = tmp_path / "fremd.txt"
    outside.write_text("fremde Datei", encoding="utf-8")
    folder = tmp_path / "vibe"
    folder.mkdir()
    (folder / "export.json").write_text('{"k": "geheim-schluessel"}', encoding="utf-8")
    try:
        os.link(outside, folder / planted)
    except OSError:
        pytest.skip("hard links are not available here")
    _scrub_folder(folder, ["geheim-schluessel"])
    assert outside.read_text(encoding="utf-8") == "fremde Datei"
    assert (folder / "export.json").read_text(encoding="utf-8") == '{"k": "***"}'
    assert (folder / planted).read_text(encoding="utf-8") == "fremde Datei"
    assert sorted(p.name for p in folder.iterdir()) == sorted(["export.json", planted])


# --- M-new-5: said in the docstrings -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("doc", [settings.__doc__, api_openai.__doc__])
def test_the_docstrings_say_which_key_name_an_other_endpoint_uses(doc):
    assert "BAM_APP_CUSTOM_API_KEY" in doc and "MISTRAL_API_KEY" in doc and "REQUESTY_API_KEY" in doc and "refused" in doc


def test_the_settings_docstring_names_the_environment_rule():
    assert "environment" in settings.__doc__ and "BAM_APP_" in settings.__doc__ and "VIBE_MISTRAL_API_KEY" in settings.__doc__
