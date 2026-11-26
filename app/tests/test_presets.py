import pytest

from bam_app import settings
from bam_app.providers import presets


def test_the_presets_as_data():
    assert [p.id for p in presets.all()] == ["requesty", "mistral", "custom"]
    requesty = presets.get("requesty")
    assert requesty.addresses == (("EU (Frankfurt)", "https://router.eu.requesty.ai/v1"), ("Weltweit", "https://router.requesty.ai/v1"))
    assert requesty.key_env == "REQUESTY_API_KEY" and "Requesty" in requesty.privacy and "Modell" in requesty.privacy
    assert presets.get("mistral").addresses == (("Mistral", "https://api.mistral.ai/v1"),) and presets.get("mistral").key_env == "MISTRAL_API_KEY"
    assert presets.get("custom").addresses == () and presets.get("custom").key_env == "BAM_APP_CUSTOM_API_KEY"
    for p in presets.all():
        assert p.label and p.description and p.privacy and settings.valid_key_name(p.key_env)
        assert all(settings.safe_address(url) for _, url in p.addresses)
    with pytest.raises(ValueError, match="gibt es nicht"):
        presets.get("nope")


@pytest.mark.parametrize("cfg, expected", [
    ({}, "mistral"), ({"api_openai": {}}, "mistral"), ({"api_openai": {"key_env": "X"}}, "mistral"),
    ({"api_openai": {"base_url": "https://router.eu.requesty.ai/v1"}}, "requesty"),
    ({"api_openai": {"base_url": "https://ROUTER.requesty.ai:443/v1/"}}, "requesty"),
    ({"api_openai": {"base_url": "HTTPS://Api.Mistral.AI/v1"}}, "mistral"),
    ({"api_openai": {"base_url": "https://router.requesty.ai/v2"}}, "custom"),
    ({"api_openai": {"base_url": "http://api.mistral.ai/v1"}}, "custom"),
    ({"api_openai": {"base_url": "https://llm.intern.example/v1"}}, "custom"),
    ({"api_openai": {"base_url": "https://api.mistral.ai:8443/v1"}}, "custom"),
    ({"api_openai": {"base_url": 5}}, "mistral"), ({"api_openai": "x"}, "mistral"), (None, "mistral"),
])
def test_which_preset_the_settings_select(cfg, expected):
    assert presets.which(cfg) == expected


def test_changes_select_a_preset_and_survive_a_round_trip(tmp_path):
    path = tmp_path / "config.toml"
    for preset_id, url, expected in (("requesty", None, "https://router.eu.requesty.ai/v1"),
                                     ("requesty", "https://router.requesty.ai/v1/", "https://router.requesty.ai/v1"),
                                     ("mistral", None, "https://api.mistral.ai/v1"),
                                     ("custom", " https://llm.intern.example/v1 ", "https://llm.intern.example/v1")):
        change = presets.changes(preset_id, url)
        assert change == {"api_openai": {"base_url": expected, "key_env": presets.get(preset_id).key_env}}
        assert settings.save(change, path) == [] and settings.problems(path) == []
        assert presets.which(settings.load(path)) == preset_id


@pytest.mark.parametrize("url", [None, "", "  ", "http://llm.intern.example/v1", "ftp://x", "https://u:p@x.example/v1", "x.example/v1", 5])
def test_a_custom_endpoint_needs_a_safe_address(url):
    with pytest.raises(ValueError):
        presets.changes("custom", url)
    assert presets.changes("custom", "http://localhost:8000/v1")["api_openai"]["base_url"] == "http://localhost:8000/v1"


def test_a_fixed_preset_refuses_a_foreign_address_and_an_unknown_one():
    with pytest.raises(ValueError, match="gehört nicht zur Vorlage"):
        presets.changes("mistral", "https://llm.intern.example/v1")
    with pytest.raises(ValueError):
        presets.changes("nope")
