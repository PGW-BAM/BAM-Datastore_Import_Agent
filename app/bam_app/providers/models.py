"""Which model a provider uses for a tier, how hard it thinks, and what a run cost."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parent / "models.yaml"
FAMILY = {"api_anthropic": "anthropic", "claude_cli": "anthropic", "api_openai": "mistral", "vibe_cli": "vibe"}
TIERS = ("leicht", "mittel", "schwer")
NO_MODEL_REQUIRED = {"vibe"}       # these families may have no model for a tier: the provider uses its own configuration
# A model name is a name: it never starts with "-" (so it cannot become an option of a command line) and has no blanks.
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]*")


def load(path: Path = FILE) -> dict:
    """The model table, checked once. ValueError (in German) names what is wrong."""
    try:
        table = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise ValueError(f"Die Modelltabelle „{Path(path).name}“ lässt sich nicht lesen: {e}") from None
    _check(table, Path(path).name)
    return table


def _check(table, name: str) -> None:
    def bad(what: str):
        raise ValueError(f"Modelltabelle „{name}“: {what}")

    if not isinstance(table, dict):
        bad("Sie muss aus Abschnitten bestehen (anthropic, mistral, vibe, effort, prices).")
    for family in sorted(set(FAMILY.values())):
        entry = table.get(family)
        if not isinstance(entry, dict):
            bad(f"Der Abschnitt „{family}“ fehlt oder ist keine Liste von Stufen.")
        for tier, model in entry.items():
            if tier not in TIERS:
                bad(f"„{family}“ kennt die Stufe „{tier}“ nicht (erlaubt: {', '.join(TIERS)}).")
            if not isinstance(model, str) or not MODEL_NAME.fullmatch(model):
                bad(f"„{family}“, Stufe „{tier}“: „{model}“ ist kein gültiger Modellname.")
        if family not in NO_MODEL_REQUIRED:
            for tier in TIERS:
                if tier not in entry:
                    bad(f"„{family}“ hat kein Modell für die Stufe „{tier}“.")
    effort = table.get("effort")
    if not isinstance(effort, dict) or any(not isinstance(effort.get(t), str) or not effort[t] for t in TIERS):
        bad("„effort“ muss für jede Stufe (leicht, mittel, schwer) einen Wert haben.")
    prices = table.get("prices") or {}
    if not isinstance(prices, dict):
        bad("„prices“ muss eine Liste von Modellen mit Preisen sein.")
    for model, price in prices.items():
        if not (isinstance(price, (list, tuple)) and len(price) == 2
                and all(isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0 for x in price)):
            bad(f"Der Preis von „{model}“ muss aus zwei Zahlen (Eingabe, Ausgabe) von mindestens 0 bestehen.")


def _valid(provider_id: str, tier: str) -> str:
    if provider_id not in FAMILY:
        raise ValueError(f"Den Anbieter „{provider_id}“ gibt es nicht (bekannt: {', '.join(FAMILY)}).")
    if tier not in TIERS:
        raise ValueError(f"Die Stufe „{tier}“ gibt es nicht (erlaubt: {', '.join(TIERS)}).")
    return FAMILY[provider_id]


def model_for(provider_id: str, tier: str, overrides: dict | None = None, table: dict | None = None) -> str | None:
    """overrides: llm.models of the division profile, {provider id: {tier: model}}.
    An override that is missing or None (an empty value in the profile file) falls back to the table; any other
    override must be a valid model name or it is refused. None: this provider has no model of its own for the tier."""
    family = _valid(provider_id, tier)
    table = load() if table is None else table
    per_provider = (overrides or {}).get(provider_id)
    if isinstance(per_provider, dict) and per_provider.get(tier) is not None:
        value = per_provider[tier]
        if not isinstance(value, str) or not MODEL_NAME.fullmatch(value):
            raise ValueError(f"Der Modellname „{value}“ aus dem Fachbereichsprofil ist kein gültiger Name.")
        return value
    value = (table.get(family) or {}).get(tier)
    if value is None:
        return None
    if not isinstance(value, str) or not MODEL_NAME.fullmatch(value):
        raise ValueError(f"Der Modellname „{value}“ aus der Modelltabelle ist kein gültiger Name.")
    return value


def effort(tier: str, table: dict | None = None) -> str:
    if tier not in TIERS:
        raise ValueError(f"Die Stufe „{tier}“ gibt es nicht (erlaubt: {', '.join(TIERS)}).")
    return (load() if table is None else table)["effort"][tier]


def cost(model: str, input_tokens: int, output_tokens: int, table: dict | None = None) -> float | None:
    """USD, or None when the price of the model is not known (then only turns and time limit a run).
    Token counts that are missing or below zero count as zero."""
    prices = (load() if table is None else table).get("prices") or {}
    price = prices.get(model) if isinstance(model, str) else None
    if not (isinstance(price, (list, tuple)) and len(price) == 2):
        return None
    tokens_in, tokens_out = max(0, input_tokens or 0), max(0, output_tokens or 0)
    return round(tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1], 4)
