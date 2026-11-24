"""Which model a provider uses for a tier, how hard it thinks, and what a run cost."""

from __future__ import annotations

from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parent / "models.yaml"
FAMILY = {"api_anthropic": "anthropic", "claude_cli": "anthropic", "api_openai": "mistral", "vibe_cli": "vibe"}


def load(path: Path = FILE) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def model_for(provider_id: str, tier: str, overrides: dict | None = None, table: dict | None = None) -> str | None:
    """overrides: llm.models of the division profile, {provider id: {tier: model}}."""
    table = table or load()
    override = ((overrides or {}).get(provider_id) or {}).get(tier)
    return override or (table.get(FAMILY[provider_id]) or {}).get(tier)


def effort(tier: str, table: dict | None = None) -> str:
    return (table or load())["effort"][tier]


def cost(model: str, input_tokens: int, output_tokens: int, table: dict | None = None) -> float | None:
    """USD, or None when the price of the model is not known (then only turns and time limit a run)."""
    price = ((table or load()).get("prices") or {}).get(model)
    if not price:
        return None
    return round(input_tokens / 1e6 * price[0] + output_tokens / 1e6 * price[1], 4)
