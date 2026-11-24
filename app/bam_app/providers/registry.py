"""Build a provider from its id and the person's settings; probe all of them."""

from __future__ import annotations

from .. import settings
from .api_anthropic import ApiAnthropic
from .api_openai import MISTRAL, ApiOpenAI
from .base import Probe, Provider
from .claude_cli import ClaudeCli
from .vibe_cli import VibeCli

IDS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai")
CLI_IDS = ("claude_cli", "vibe_cli")      # programs that run on this machine and see more than the work folder


def _section(cfg: dict, name: str) -> dict:
    own = cfg.get(name) if isinstance(cfg, dict) else None
    return own if isinstance(own, dict) else {}


def _text(own: dict, key: str, default: str | None = None) -> str | None:
    value = own.get(key)
    return value.strip() if isinstance(value, str) and value.strip() else default


def make(provider_id: str, cfg: dict, overrides: dict | None = None) -> Provider:
    """overrides: llm.models of the division profile. Only constructs: nothing is started or contacted."""
    personal = (cfg.get("personal_account", True) if isinstance(cfg, dict) else True) is not False
    if provider_id == "claude_cli":
        return ClaudeCli(overrides=overrides, personal_account=personal, isolate=_section(cfg, "claude_cli").get("isolate") is True)
    if provider_id == "vibe_cli":
        return VibeCli(overrides=overrides, personal_account=personal)
    if provider_id == "api_anthropic":
        own = _section(cfg, "api_anthropic")
        key_env = _text(own, "key_env", "ANTHROPIC_API_KEY")
        return ApiAnthropic(overrides=overrides, api_key=settings.api_key(key_env), base_url=_text(own, "base_url"), key_env=key_env)
    if provider_id == "api_openai":
        own = _section(cfg, "api_openai")
        key_env = _text(own, "key_env", "MISTRAL_API_KEY")
        return ApiOpenAI(overrides=overrides, api_key=settings.api_key(key_env), base_url=_text(own, "base_url", MISTRAL),
                         extra=own.get("extra") if isinstance(own.get("extra"), dict) else None, key_env=key_env)
    raise ValueError(f"Unbekannter KI-Anbieter „{provider_id}“. Möglich: {', '.join(IDS)}")


def probe_all(cfg: dict, overrides: dict | None = None) -> dict[str, Probe]:
    """Each provider once, in the order of IDS. Never raises: what cannot be built or asked is not ready."""
    out = {}
    for pid in IDS:
        try:
            out[pid] = make(pid, cfg, overrides).probe()
        except Exception as e:         # noqa: BLE001 - the class of the problem only: its text might hold a secret
            out[pid] = Probe(False, "nicht prüfbar", type(e).__name__)
    return out
