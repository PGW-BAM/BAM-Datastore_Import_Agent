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
