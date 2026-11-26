"""Review of 8e2e7b5: a reported cost cannot switch the limit off, a key name belongs to its service, key names must end
in _API_KEY, personal models only where the caller says so, and the minor findings."""

import json
import os
import tomllib
from types import SimpleNamespace as NS

import pytest
import stubs
from test_api_openai import Client, call, reply, sdk  # noqa: F401 - sdk is an autouse fixture there
from test_vibe_cli import DONE, make_link

from bam_app import settings
from bam_app.providers import models, presets, registry
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import CliRun, Probe, ProviderError
from bam_app.providers.vibe_cli import VibeCli

SECRET = "vibe-schluessel-4711"
EVIL = "https://evil.example/v1"
REQUESTY_EU = "https://router.eu.requesty.ai/v1"
REQUESTY_WORLD = "https://router.requesty.ai/v1"
MISTRAL = "https://api.mistral.ai/v1"


def read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


# --- C1: a reported cost of nothing is not a reason to stop counting ---------------------------------------------------

def turn(cost, inp=1000, out=100, calls=True):
    r = reply([call("liste", {})] if calls else None, inp=inp, out=out)
    if cost is not None:
        r.usage.cost = cost
    return r


def test_cost_floor_is_the_cheapest_price_pair_of_the_table():
    assert models.cost_floor(200_000, 50_000) == pytest.approx(0.2 * 0.50 + 0.05 * 2.50)     # 0.225 USD
    assert models.cost_floor(0, 0) == 0.0
    table = {"prices": {"a": [3.0, 1.0], "b": [1.0, 9.0]}}
    assert models.cost_floor(1_000_000, 1_000_000, table) == pytest.approx(1.0 + 1.0)
    assert models.cost_floor(1_000_000, 1_000_000, {"prices": {}}) == 0.0
    assert models.cost_floor(-5, None, table) == 0.0


@pytest.mark.parametrize("cost", [0, 0.0, -0.0])
def test_a_reported_cost_of_zero_is_not_reported_and_counts_at_the_highest_price(tmp_path, cost):
    client = Client(*[turn(cost, inp=200_000, out=50_000) for _ in range(30)])
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=0.5))
    # 2.25 USD for the first turn at the highest price of the table (5.00 / 25.00): stopped before the second request
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and len(client.requests) == 1
    assert r.cost is None and r.cost_by_provider is False


def test_a_tiny_reported_cost_does_not_switch_the_limit_off(tmp_path):
    client = Client(*[turn(1e-9, inp=200_000, out=50_000) for _ in range(30)])
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=0.5))
    # 0.225 USD per turn at the cheapest price of the table: three turns are 0.675 > 0.5
    assert r.error is ProviderError.LIMIT and "Kosten" in r.message and len(client.requests) == 3
    assert r.cost_by_provider is True and r.cost < 1e-6                   # what is shown is still the endpoint's figure


def test_an_honest_small_cost_on_small_turns_does_not_trip_the_limit(tmp_path):
    # 1000 in / 100 out: the floor is 0.001 * 0.5 + 0.0001 * 2.5 = 0.00075 USD (0.0008 rounded as models.cost does);
    # the endpoint says 0.0005, so each turn counts 0.0008
    assert models.cost_floor(1000, 100) == pytest.approx(0.0008)
    client = Client(*[turn(0.0005) for _ in range(5)], turn(0.0005, calls=False))
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=0.01))
    assert r.ok and len(client.requests) == 6                      # 6 * 0.0008 = 0.0048 < 0.01
    assert r.cost == pytest.approx(0.003) and r.cost_by_provider is True       # the shown cost is the reported one


def test_an_honest_cost_above_the_floor_counts_as_reported(tmp_path):
    client = Client(turn(3.0), turn(3.0))
    r = ApiOpenAI(client=client).run(stubs.task(tmp_path, max_cost=2.0))
    assert r.error is ProviderError.LIMIT and len(client.requests) == 1 and r.cost == 3.0


@pytest.mark.parametrize("cost", [0, -0.0])
def test_a_cost_of_nothing_is_not_reported(tmp_path, cost):
    r = ApiOpenAI(client=Client(turn(cost, calls=False))).run(stubs.task(tmp_path))
    assert r.ok and r.cost is None and r.cost_by_provider is False


# --- I2: a key name ends in _API_KEY ----------------------------------------------------------------------------------

@pytest.mark.parametrize("name, ok", [("MISTRAL_API_KEY", True), ("my_api_key", True), ("X_API_KEY", True), ("GITHUB_TOKEN", False),
                                      ("PATH", False), ("INTERN_KEY", False), ("API_KEY", False), ("A_API_KEY_X", False),
                                      ("OPENBIS_API_KEY", False), ("PYBIS_API_KEY", False), ("1_API_KEY", False), (None, False)])
def test_which_names_may_hold_a_key(name, ok):
    assert settings.valid_key_name(name) is ok


def test_other_names_are_neither_read_nor_stored(monkeypatch, keys, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-geheim-123456")
    assert settings.api_key("GITHUB_TOKEN") is None and settings.has_key("GITHUB_TOKEN") is False
    assert settings.has_key("PATH") is False
    assert settings.store_key("GITHUB_TOKEN", SECRET) and keys == {}
    assert settings.forget_key("PATH")
    path = tmp_path / "config.toml"
    path.write_text('[api_openai]\nkey_env = "GITHUB_TOKEN"\n', encoding="utf-8")
    assert "key_env" not in settings.load(path).get("api_openai", {}) and "key_env" in " ".join(settings.problems(path))
    assert settings.save({"api_openai": {"key_env": "GITHUB_TOKEN"}}, path)


# --- I1: a key name belongs to its service ------------------------------------------------------------------------------

def test_key_owner_and_default_key_env():
    assert presets.key_owner("REQUESTY_API_KEY") == "requesty" and presets.key_owner("mistral_api_key") == "mistral"
    assert presets.key_owner("BAM_APP_CUSTOM_API_KEY") is None and presets.key_owner("X_API_KEY") is None
    assert presets.key_owner(None) is None and presets.key_owner(5) is None
    for url, expected in ((REQUESTY_EU, "REQUESTY_API_KEY"), (REQUESTY_WORLD + "/", "REQUESTY_API_KEY"), (MISTRAL, "MISTRAL_API_KEY"),
                          (None, "MISTRAL_API_KEY"), ("", "MISTRAL_API_KEY"), (EVIL, "BAM_APP_CUSTOM_API_KEY"),
                          ("https://u:p@api.mistral.ai/v1", "BAM_APP_CUSTOM_API_KEY"), ("garbage", "BAM_APP_CUSTOM_API_KEY")):
        assert presets.default_key_env(url) == expected, url


def test_which_is_custom_for_an_address_with_user_info():
    assert presets.which({"api_openai": {"base_url": "https://u:p@api.mistral.ai/v1"}}) == "custom"
    assert presets.which({"api_openai": {"base_url": "https://x@router.eu.requesty.ai/v1"}}) == "custom"


def test_key_env_in_use_is_what_make_would_use():
    assert presets.key_env_in_use({}) == "MISTRAL_API_KEY"
    assert presets.key_env_in_use({"api_openai": {"base_url": REQUESTY_EU}}) == "REQUESTY_API_KEY"
    assert presets.key_env_in_use({"api_openai": {"base_url": EVIL}}) == "BAM_APP_CUSTOM_API_KEY"
    assert presets.key_env_in_use({"api_openai": {"base_url": EVIL, "key_env": "INTERN_API_KEY"}}) == "INTERN_API_KEY"
    assert presets.key_env_in_use({"api_openai": {"base_url": REQUESTY_EU}}, EVIL) == "BAM_APP_CUSTOM_API_KEY"      # url: the one really used
    assert presets.key_env_in_use({"api_openai": {"key_env": "REQUESTY_API_KEY"}}, REQUESTY_WORLD) == "REQUESTY_API_KEY"
    assert presets.key_env_in_use(None) == "MISTRAL_API_KEY"


def test_a_key_name_of_a_service_may_not_go_to_another_address(monkeypatch):
    monkeypatch.setenv("REQUESTY_API_KEY", "requesty-geheim-1234")
    with pytest.raises(ValueError) as e:
        registry.make("api_openai", {"api_openai": {"key_env": "REQUESTY_API_KEY", "base_url": EVIL}})
    text = str(e.value)
    assert "REQUESTY_API_KEY" in text and "Requesty" in text and "gehört" in text and "anderen Namen" in text
    assert "geheim" not in text
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "REQUESTY_API_KEY", "base_url": REQUESTY_EU}}, base_url=EVIL)
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "REQUESTY_API_KEY", "base_url": MISTRAL}})
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "MISTRAL_API_KEY", "base_url": REQUESTY_EU}})
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "MISTRAL_API_KEY"}}, base_url=EVIL)
    with pytest.raises(ValueError):
        registry.make("api_openai", {"api_openai": {"key_env": "MISTRAL_API_KEY", "base_url": "https://u:p@api.mistral.ai/v1"}})


def test_a_key_name_of_a_service_goes_to_its_own_addresses(monkeypatch):
    monkeypatch.setenv("REQUESTY_API_KEY", "requesty-geheim-1234")
    for url in (REQUESTY_EU, REQUESTY_WORLD + "/", "HTTPS://Router.Requesty.ai:443/v1"):
        a = registry.make("api_openai", {"api_openai": {"key_env": "REQUESTY_API_KEY", "base_url": url}})
        assert a.key_env == "REQUESTY_API_KEY" and a.has_key
    assert registry.make("api_openai", {"api_openai": {"key_env": "REQUESTY_API_KEY"}}, base_url=REQUESTY_WORLD).has_key


def test_without_a_key_name_the_default_for_the_address_really_used_applies(monkeypatch):
    monkeypatch.setenv("BAM_APP_CUSTOM_API_KEY", "eigener-1234567")
    assert registry.make("api_openai", {}).key_env == "MISTRAL_API_KEY"
    assert registry.make("api_openai", {"api_openai": {"base_url": REQUESTY_EU}}).key_env == "REQUESTY_API_KEY"
    a = registry.make("api_openai", {"api_openai": {"base_url": REQUESTY_EU}}, base_url=EVIL)        # the division's address wins
    assert a.key_env == "BAM_APP_CUSTOM_API_KEY" and a.has_key and a.base_url == EVIL
    assert registry.make("api_openai", {}, base_url="https://llm.intern.example/v1").key_env == "BAM_APP_CUSTOM_API_KEY"


def test_a_key_name_of_no_preset_may_go_to_any_allowed_address():
    for url in (EVIL, REQUESTY_EU, MISTRAL):
        assert registry.make("api_openai", {"api_openai": {"key_env": "INTERN_API_KEY", "base_url": url}}).key_env == "INTERN_API_KEY"
    with pytest.raises(ValueError, match="nicht erlaubt"):
        registry.make("api_openai", {"api_openai": {"key_env": "INTERN_API_KEY", "base_url": "http://evil.example/v1"}})


def test_save_drops_a_key_name_of_another_service_when_only_the_address_changes(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(f'[api_openai]\nbase_url = "{REQUESTY_EU}"\nkey_env = "REQUESTY_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": EVIL}}, path) == []
    assert read(path) == {"api_openai": {"base_url": EVIL}}
    path.write_text(f'[api_openai]\nbase_url = "{REQUESTY_EU}"\nkey_env = "REQUESTY_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": MISTRAL}}, path) == [] and "key_env" not in read(path)["api_openai"]
    path.write_text(f'[api_openai]\nbase_url = "{MISTRAL}"\nkey_env = "REQUESTY_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": None}}, path) == [] and read(path) == {}          # the default is mistral: dropped
    path.write_text(f'[api_openai]\nbase_url = "{REQUESTY_EU}"\nkey_env = "REQUESTY_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": REQUESTY_WORLD}}, path) == []                      # the same service: kept
    assert read(path)["api_openai"] == {"base_url": REQUESTY_WORLD, "key_env": "REQUESTY_API_KEY"}


def test_save_keeps_a_key_name_that_belongs_to_no_preset_and_one_that_is_set_in_the_same_change(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[api_openai]\nbase_url = "https://a.example/v1"\nkey_env = "INTERN_API_KEY"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": EVIL}}, path) == []
    assert read(path)["api_openai"] == {"base_url": EVIL, "key_env": "INTERN_API_KEY"}
    path.write_text(f'[api_openai]\nkey_env = "REQUESTY_API_KEY"\nbase_url = "{REQUESTY_EU}"\n', encoding="utf-8")
    assert settings.save({"api_openai": {"base_url": EVIL, "key_env": "BAM_APP_CUSTOM_API_KEY"}}, path) == []
    assert read(path)["api_openai"] == {"base_url": EVIL, "key_env": "BAM_APP_CUSTOM_API_KEY"}


@pytest.mark.parametrize("preset_id", ["requesty", "mistral", "custom"])
def test_a_full_preset_change_always_writes_both(preset_id):
    change = presets.changes(preset_id, EVIL if preset_id == "custom" else None)
    assert set(change["api_openai"]) == {"base_url", "key_env"}
    assert presets.key_owner(change["api_openai"]["key_env"]) in (None if preset_id == "custom" else preset_id,)


# --- I3: personal models only where the caller says so -----------------------------------------------------------------

def test_personal_models_apply_only_when_the_caller_asks():
    cfg = {"api_openai": {"models": {"leicht": "mein-leicht", "mittel": "mein-mittel"}}}
    profile = {"api_openai": {"mittel": "profil-mittel"}}
    assert registry.make("api_openai", cfg).overrides is None
    assert registry.make("api_openai", cfg, profile).overrides == profile
    assert registry.make("api_openai", cfg, personal_models=False).overrides is None
    assert registry.make("api_openai", cfg, personal_models=True).overrides == {"api_openai": {"leicht": "mein-leicht", "mittel": "mein-mittel"}}
    assert registry.make("api_openai", cfg, profile, personal_models=True).overrides == {"api_openai": {"leicht": "mein-leicht", "mittel": "profil-mittel"}}
    assert registry.make("api_anthropic", {"api_anthropic": {"models": {"leicht": "x"}}}).overrides is None
    assert registry.make("api_anthropic", {"api_anthropic": {"models": {"leicht": "x"}}}, personal_models=True).overrides == {"api_anthropic": {"leicht": "x"}}


def test_probe_all_passes_personal_models_on(monkeypatch):
    seen = {}

    class Fake:
        def probe(self):
            return Probe(True, "bereit")

    def make(pid, cfg, overrides=None, base_url=None, personal_models=False):
        seen[pid] = personal_models
        return Fake()

    monkeypatch.setattr(registry, "make", make)
    registry.probe_all({})
    assert seen == dict.fromkeys(registry.IDS, True)


# --- M1, M2, M3, M6: save ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("changes", [{"provider": {"x": None}}, {"personal_account": {}}, {"workspace": {"a": None}},
                                     {"api_openai": {"base_url": {"x": None}}}, {"vibe_cli": {"own_key": {}}},
                                     {"api_openai": {"models": {"leicht": {"x": None}}}}, {"api_openai": []}])
def test_a_table_where_a_value_is_expected_is_refused_before_anything_is_removed(tmp_path, changes):
    path = tmp_path / "config.toml"
    original = 'provider = "vibe_cli"\npersonal_account = true\nworkspace = "D:/Arbeit"\n[vibe_cli]\nown_key = true\n'
    path.write_text(original, encoding="utf-8")
    assert settings.save(changes, path)
    assert path.read_text(encoding="utf-8") == original


def test_comments_are_kept_in_a_backup_and_the_note_says_so_once(tmp_path):
    path = tmp_path / "config.toml"
    old = b'# meine Notiz\nprovider = "vibe_cli"   # noch ein Kommentar\n'
    path.write_bytes(old)
    assert settings.save({"personal_account": False}, path) == []
    assert (tmp_path / "config.toml.bak").read_bytes() == old
    note = settings.last_note()
    assert "Kommentare" in note and "nicht übernommen" in note and "config.toml.bak" in note
    assert read(path) == {"provider": "vibe_cli", "personal_account": False}
    assert settings.save({"personal_account": True}, path) == []          # now the file is the app's own: nothing to say
    assert settings.last_note() == ""


def test_no_backup_for_a_file_that_loses_nothing(tmp_path):
    path = tmp_path / "config.toml"
    assert settings.save({"provider": "vibe_cli"}, path) == [] and settings.last_note() == ""
    assert settings.save({"personal_account": False}, path) == [] and settings.last_note() == ""
    assert [p.name for p in tmp_path.iterdir()] == ["config.toml"]


def test_a_failed_save_leaves_no_note(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(b'# x\nprovider = "vibe_cli"\n')
    settings.save({"personal_account": False}, path)
    assert settings.last_note()
    assert settings.save({"provider": 5}, path) and settings.last_note() == ""


def test_a_byte_order_mark_is_no_problem(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(b'\xef\xbb\xbfprovider = "vibe_cli"\n')
    assert settings.load(path)["provider"] == "vibe_cli" and settings.problems(path) == []
    assert settings.save({"personal_account": False}, path) == []
    assert read(path) == {"provider": "vibe_cli", "personal_account": False}
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_what_is_written_is_read_back_before_the_file_is_replaced(tmp_path, monkeypatch):
    import tomli_w

    path = tmp_path / "config.toml"
    monkeypatch.setattr(tomli_w, "dumps", lambda data: 'provider = "etwas-anderes"\n')
    problems = settings.save({"provider": "vibe_cli"}, path)
    assert problems and not path.exists() and list(tmp_path.iterdir()) == []


# --- M4, M5: workspace ---------------------------------------------------------------------------------------------------

def test_the_docstring_example_puts_workspace_above_the_first_table():
    doc = settings.__doc__
    assert doc.index("workspace =") < doc.index("[claude_cli]")


GOOD = ["D:\\BAM Arbeit\\Projekte", "D:/BAM_DataStore_Arbeitsordner", "\\\\server\\freigabe\\Fachbereich", "\\\\server\\freigabe"]
BAD = ["D:\\", "D:/", "C:", "D:\\a\\..\\b", "D:\\a\\CON", "D:\\a\\nul.txt", "D:\\a\\com1", "D:\\a\\LPT9", "D:\\prn\\x", "D:\\AUX",
       "\\\\?\\D:\\a", "\\\\.\\D:\\a", "//?/D:/a", "D:\\a\x07b", "D:\\a\nb", "D:\\" + "a" * 1030, "relativ\\x", ""]


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
@pytest.mark.parametrize("path_", GOOD)
def test_good_workspace_paths(tmp_path, path_):
    assert settings.save({"workspace": path_}, tmp_path / "c.toml") == [] and settings.load(tmp_path / "c.toml")["workspace"] == path_


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
@pytest.mark.parametrize("path_", BAD)
def test_bad_workspace_paths(tmp_path, path_):
    assert settings.save({"workspace": path_}, tmp_path / "c.toml")
    assert not (tmp_path / "c.toml").exists()
    if all(c >= " " for c in path_):
        (tmp_path / "d.toml").write_text(f"workspace = '{path_}'\n", encoding="utf-8")
        assert "workspace" not in settings.load(tmp_path / "d.toml") and "workspace" in " ".join(settings.problems(tmp_path / "d.toml"))


# --- M7: the form of a key -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["kurz", "1234567", "abc def ghi", "schlüssel-123456", "abc\"def12345", "abc{def}12345", "abc'def12345",
                                   "abc<def>12345", "abc\\def12345", "abc;def12345", "abc,def12345"])
def test_a_key_must_look_like_a_key(keys, value):
    problem = settings.store_key("MEIN_API_KEY", value)
    assert problem and keys == {} and value.strip() not in problem


@pytest.mark.parametrize("value", ["12345678", "sk-AbC.def_ghi~jkl+mno/pqr=stu:vwx-yz", "x" * 4096])
def test_a_key_of_the_allowed_form_is_stored(keys, value):
    assert settings.store_key("MEIN_API_KEY", value) == "" and keys["MEIN_API_KEY"] == value


# --- M7, M8, M9, M10: Vibe ---------------------------------------------------------------------------------------------------

def test_clean_also_replaces_the_json_escaped_form():
    key = 'ab"c\\d/é'
    adapter = VibeCli(api_key=key)
    escaped = json.dumps(key)[1:-1]
    assert escaped != key
    assert key not in adapter._clean(f"x {key} y") and escaped not in adapter._clean(f'{{"a": "{escaped}"}}')
    assert adapter._clean(f"a {key} b {escaped}") == "a *** b ***"


def vibe(tmp_path, own_key=True, scenario=None, **kw):
    cmd, folder = stubs.make(tmp_path, **{"export": DONE, "stdout": "[]", "env_probe": ["MISTRAL_API_KEY"], **(scenario or {})})
    return VibeCli(command=cmd, api_key=SECRET if own_key else None, own_key=own_key, **kw), folder


def test_files_vibe_left_behind_are_cleaned_too(tmp_path):
    task = stubs.task(tmp_path)
    escaped_form = json.dumps(SECRET)[1:-1]
    adapter, _ = vibe(tmp_path, scenario={"export": {**DONE, "spuren": SECRET}, "write": {
        "vibe/zweite.txt": f"vorher {SECRET} und {escaped_form} nachher", "vibe/unter/dritte.log": SECRET,
        "vibe/gross.bin": "a" * (5 * 1024 * 1024 + 10), "vibe/sauber.txt": "ohne"}})
    r = adapter.run(task)
    assert r.ok
    folder = task.workdir / "vibe"
    for name in ("export.json", "zweite.txt", "unter/dritte.log", "sauber.txt"):
        assert SECRET not in (folder / name).read_text(encoding="utf-8"), name
    assert (folder / "zweite.txt").read_text(encoding="utf-8") == "vorher *** und *** nachher"
    assert json.loads((folder / "export.json").read_text(encoding="utf-8"))["spuren"] == "***"
    assert (folder / "sauber.txt").read_text(encoding="utf-8") == "ohne" and not (folder / "gross.bin").exists()
    assert [p.name for p in folder.rglob("*.tmp")] == [] and not list(folder.rglob(".*"))


def test_files_are_cleaned_after_a_failed_run_too(tmp_path):
    task = stubs.task(tmp_path)
    adapter, _ = vibe(tmp_path, scenario={"exit": 2, "export": {"outcome": "infrastructure_failure", "error": {"message": f"x {SECRET}"}},
                                          "write": {"vibe/zweite.txt": SECRET}})
    assert not adapter.run(task).ok
    assert SECRET not in (task.workdir / "vibe" / "zweite.txt").read_text(encoding="utf-8")
    assert SECRET not in (task.workdir / "vibe" / "export.json").read_text(encoding="utf-8")


def test_a_link_in_place_of_the_report_folder_is_not_followed_when_cleaning(tmp_path):
    outside = tmp_path / "fremd"
    outside.mkdir()
    (outside / "export.json").write_text(f'{{"k": "{SECRET}"}}', encoding="utf-8")
    if not make_link(tmp_path / "probelink", outside):
        pytest.skip("links are not available here")
    (tmp_path / "probelink").rmdir() if os.name == "nt" else (tmp_path / "probelink").unlink()
    adapter, _ = vibe(tmp_path, scenario={"vibe_link_to": str(outside)})
    adapter.run(stubs.task(tmp_path))
    assert SECRET in (outside / "export.json").read_text(encoding="utf-8")


def test_nothing_is_cleaned_without_an_own_key(tmp_path):
    task = stubs.task(tmp_path)
    adapter, _ = vibe(tmp_path, own_key=False, scenario={"write": {"vibe/zweite.txt": SECRET}})
    assert adapter.run(task).ok and (task.workdir / "vibe" / "zweite.txt").read_text(encoding="utf-8") == SECRET


def test_the_probe_does_not_get_the_key(monkeypatch):
    seen = []
    monkeypatch.setattr("bam_app.providers.vibe_cli.run_cli", lambda args, cwd=None, env=None, **kw: seen.append(env) or CliRun(0, "vibe 2.26.1"))
    monkeypatch.setenv("MISTRAL_API_KEY", "aus-der-umgebung")
    adapter = VibeCli(command=["vibe"], api_key=SECRET, own_key=True, personal_account=False)
    assert adapter.probe().ready
    assert "MISTRAL_API_KEY" not in seen[0] or seen[0]["MISTRAL_API_KEY"] != SECRET
    assert SECRET not in json.dumps(seen[0])


NO_KEY = "In den Einstellungen ist ein eigener Schlüssel für Vibe gewählt, aber keiner gespeichert"


@pytest.mark.parametrize("personal_account", [True, False])
def test_own_key_without_a_stored_key_refuses_and_never_falls_back(tmp_path, keys, monkeypatch, personal_account):
    monkeypatch.setenv("MISTRAL_API_KEY", "geerbt")
    monkeypatch.delenv("VIBE_MISTRAL_API_KEY", raising=False)
    cfg = {"vibe_cli": {"own_key": True}, "personal_account": personal_account}
    adapter = registry.make("vibe_cli", cfg)
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", env_probe=["MISTRAL_API_KEY"])
    adapter.command = cmd
    assert not adapter.has_key
    p = adapter.probe()
    assert not p.ready and p.state == "nicht angemeldet" and NO_KEY in p.detail
    r = adapter.run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.NOT_LOGGED_IN and NO_KEY in r.message
    assert not (folder / "record.json").exists()                 # nothing was started


def test_own_key_with_a_stored_key_still_works(tmp_path, keys):
    keys["VIBE_MISTRAL_API_KEY"] = SECRET
    adapter = registry.make("vibe_cli", {"vibe_cli": {"own_key": True}})
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", env_probe=["MISTRAL_API_KEY"])
    adapter.command = cmd
    assert adapter.run(stubs.task(tmp_path)).ok and stubs.record(folder)["env"]["MISTRAL_API_KEY"] == SECRET


# --- M12 -----------------------------------------------------------------------------------------------------------------------

def test_list_models_drops_ids_longer_than_200_characters():
    ids = ("kurz", "a" * 200, "a" * 201, "b" * 5000)
    models_, problem = ApiOpenAI(client=Client(model_ids=ids)).list_models()
    assert problem == "" and models_ == ["a" * 200, "kurz"]
