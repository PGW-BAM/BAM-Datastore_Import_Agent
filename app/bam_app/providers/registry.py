"""Build a provider from its id and the person's settings; probe all of them."""

from __future__ import annotations

from urllib.parse import urlsplit

from .. import profile as profiles
from .. import settings
from .api_anthropic import DEFAULT_URL, ApiAnthropic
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


DEFAULT_ENDPOINTS = {"api_anthropic": DEFAULT_URL, "api_openai": MISTRAL}


def _origin(url: str) -> tuple[str, str, int | None] | None:
    """(scheme, host, port) in lower case with the default port filled in; None when it cannot be read."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme.casefold())
        return (parts.scheme.casefold(), (parts.hostname or "").casefold(), port) if parts.hostname else None
    except ValueError:
        return None


def shown(url: str) -> str:
    """Scheme, host and port of an address, never user info, path or query."""
    try:
        parts = urlsplit(str(url).strip())
        return f"{parts.scheme}://{parts.hostname}" + (f":{parts.port}" if parts.port else "")
    except ValueError:
        return "(Adresse nicht lesbar)"


def endpoint(provider_id: str, cfg: dict, profile, binding: bool) -> tuple[str | None, str]:
    """(the address an API provider must use, a German problem text or "").

    The profile's address for that provider when it names one; else, when the division's list is not binding, the
    person's base_url from the settings; else the provider's default. When the list is binding, the person's own
    address is only accepted if it is the same one (scheme, host, port); otherwise nothing may be built.
    The command-line providers have no address: (None, "")."""
    if provider_id not in DEFAULT_ENDPOINTS:
        return None, ""
    fixed = profiles.endpoints(profile).get(provider_id)
    own = _text(_section(cfg, provider_id), "base_url")
    if not binding:
        return fixed or own or DEFAULT_ENDPOINTS[provider_id], ""
    allowed = fixed or DEFAULT_ENDPOINTS[provider_id]
    if own and _origin(own) != _origin(allowed):
        return None, ("Der Fachbereich hat die Anbieter verbindlich festgelegt. "
                      f"Ein eigener Endpunkt ({shown(own)}) ist dann nicht erlaubt; es gilt {shown(allowed)}.")
    return allowed, ""


def make(provider_id: str, cfg: dict, overrides: dict | None = None, base_url: str | None = None) -> Provider:
    """overrides: llm.models of the division profile. base_url: the address endpoint() decided on (else the person's
    own or the default). Only constructs: nothing is started or contacted."""
    personal = (cfg.get("personal_account", True) if isinstance(cfg, dict) else True) is not False
    # the variables the app's own API keys come from (as the settings name them) must not reach a command-line program
    drop = tuple(n for n in (_text(_section(cfg, p), "key_env") for p in ("api_anthropic", "api_openai")) if n)
    if provider_id == "claude_cli":
        return ClaudeCli(overrides=overrides, personal_account=personal, isolate=_section(cfg, "claude_cli").get("isolate") is True,
                         drop_env=drop)
    if provider_id == "vibe_cli":
        return VibeCli(overrides=overrides, personal_account=personal, drop_env=drop)
    if provider_id == "api_anthropic":
        own = _section(cfg, "api_anthropic")
        key_env = _text(own, "key_env", "ANTHROPIC_API_KEY")
        return ApiAnthropic(overrides=overrides, api_key=settings.api_key(key_env), base_url=base_url or _text(own, "base_url"), key_env=key_env)
    if provider_id == "api_openai":
        own = _section(cfg, "api_openai")
        key_env = _text(own, "key_env", "MISTRAL_API_KEY")
        return ApiOpenAI(overrides=overrides, api_key=settings.api_key(key_env), base_url=base_url or _text(own, "base_url", MISTRAL),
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
