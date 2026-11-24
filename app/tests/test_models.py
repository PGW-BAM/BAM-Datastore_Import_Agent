from bam_app.providers import models


def test_default_models_per_tier():
    table = models.load()
    assert models.model_for("api_anthropic", "leicht", table=table) == "claude-haiku-5-5"
    assert models.model_for("claude_cli", "mittel", table=table) == "claude-sonnet-5-5"
    assert models.model_for("api_anthropic", "schwer", table=table) == "claude-opus-5-5"
    assert models.model_for("api_openai", "schwer", table=table) == "mistral-large-4-0"
    assert models.model_for("vibe_cli", "schwer", table=table) is None      # Vibe uses its own configured model


def test_profile_overrides_one_tier_of_one_provider():
    table = models.load()
    overrides = {"api_anthropic": {"schwer": "claude-fable-5-2"}}
    assert models.model_for("api_anthropic", "schwer", overrides, table) == "claude-fable-5-2"
    assert models.model_for("api_anthropic", "mittel", overrides, table) == "claude-sonnet-5-5"
    assert models.model_for("claude_cli", "schwer", overrides, table) == "claude-opus-5-5"


def test_effort_and_cost():
    table = models.load()
    assert [models.effort(t, table) for t in ("leicht", "mittel", "schwer")] == ["low", "medium", "high"]
    assert models.cost("claude-opus-5-5", 1_000_000, 100_000, table) == 6.0
    assert models.cost("unbekanntes-modell", 1_000_000, 100_000, table) is None


# ---- the table is checked when it is loaded; a model name is a name ---------------------------------------------

import pytest


def _write(tmp_path, text):
    path = tmp_path / "models.yaml"
    path.write_text(text, encoding="utf-8")
    return path


GOOD = """
anthropic: {leicht: a-1, mittel: a-2, schwer: a-3}
mistral: {leicht: m-1, mittel: m-2, schwer: m-3}
vibe: {}
effort: {leicht: low, mittel: medium, schwer: high}
prices: {a-1: [0.1, 0.5]}
"""


def test_a_good_table_loads(tmp_path):
    assert models.load(_write(tmp_path, GOOD))["anthropic"]["schwer"] == "a-3"


@pytest.mark.parametrize("text, word", [
    ("[1, 2]", "Abschnitten"),
    (GOOD.replace("vibe: {}\n", ""), "vibe"),
    (GOOD.replace("mittel: a-2, ", ""), "Stufe „mittel“"),
    (GOOD.replace("schwer: m-3", "schwer: ''"), "kein gültiger Modellname"),
    (GOOD.replace("schwer: m-3", "schwer: 4"), "kein gültiger Modellname"),
    (GOOD.replace("leicht: a-1", "leicht: '--x'"), "kein gültiger Modellname"),
    (GOOD.replace("vibe: {}", "vibe: {extrem: x}"), "extrem"),
    (GOOD.replace("mittel: medium, ", ""), "effort"),
    (GOOD.replace("[0.1, 0.5]", "[-1, 0.5]"), "Preis"),
    (GOOD.replace("[0.1, 0.5]", "[1]"), "Preis"),
    (GOOD.replace("[0.1, 0.5]", "[a, b]"), "Preis"),
    ("a: [", "lässt sich nicht lesen"),
])
def test_a_wrong_table_is_refused_with_a_german_message(tmp_path, text, word):
    with pytest.raises(ValueError, match=word):
        models.load(_write(tmp_path, text))


def test_a_missing_file_is_a_value_error_naming_the_file(tmp_path):
    with pytest.raises(ValueError, match="fehlt.yaml"):
        models.load(tmp_path / "fehlt.yaml")


def test_the_real_table_is_valid():
    models.load()


@pytest.mark.parametrize("value", ["--permission-mode=x", "-m", "a b", "claude; rm", 4.5, "", ["x"], 0])
def test_a_bad_override_is_refused(value):
    table = models.load()
    with pytest.raises(ValueError, match="Fachbereichsprofil"):
        models.model_for("claude_cli", "schwer", {"claude_cli": {"schwer": value}}, table)


def test_an_override_of_none_falls_back_to_the_table():
    table = models.load()
    assert models.model_for("claude_cli", "schwer", {"claude_cli": {"schwer": None}}, table) == "claude-opus-5-5"
    assert models.model_for("claude_cli", "schwer", {"claude_cli": None}, table) == "claude-opus-5-5"


def test_a_valid_override_may_have_dots_colons_and_slashes():
    table = models.load()
    for name in ("claude-opus-5.5", "mistral/large:2024-11", "ft:model@v2", "A_b"):
        assert models.model_for("api_openai", "mittel", {"api_openai": {"mittel": name}}, table) == name


def test_unknown_provider_and_tier_are_named():
    table = models.load()
    with pytest.raises(ValueError, match="gibt_es_nicht"):
        models.model_for("gibt_es_nicht", "leicht", table=table)
    with pytest.raises(ValueError, match="extrem"):
        models.model_for("api_anthropic", "extrem", table=table)
    with pytest.raises(ValueError, match="extrem"):
        models.effort("extrem", table)


def test_an_empty_table_given_on_purpose_is_not_reloaded():
    assert models.model_for("vibe_cli", "leicht", table={}) is None
    assert models.cost("claude-opus-5-5", 1, 1, table={}) is None


def test_cost_never_raises_and_never_goes_negative():
    table = models.load()
    assert models.cost("claude-opus-5-5", -5, -5, table) == 0.0
    assert models.cost("claude-opus-5-5", None, None, table) == 0.0
    assert models.cost("claude-opus-5-5", 1_000_000, -1, table) == 4.0
    assert models.cost("unbekannt", 1, 1, table) is None
    assert models.cost(None, 1, 1, table) is None
    assert models.cost("x", 1, 1, {"prices": {"x": None}}) is None
