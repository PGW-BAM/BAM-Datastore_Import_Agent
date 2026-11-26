"""Build a provider from its id and the person's settings; probe all of them."""

from __future__ import annotations

from urllib.parse import urlsplit

from .. import profile as profiles
from .. import settings
from . import models, presets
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


def address(url: str) -> str:
    """Scheme, host, port and path of an address: no user info, no query, no fragment."""
    try:
        parts = urlsplit(str(url).strip())
        return f"{parts.scheme.casefold()}://{(parts.hostname or '').casefold()}" + (f":{parts.port}" if parts.port else "") + parts.path.rstrip("/")
    except ValueError:
        return "(Adresse nicht lesbar)"


UNSAFE = ("Die Adresse des Anbieters ({shown}) ist nicht erlaubt: Schlüssel und Inhalte dürfen nur verschlüsselt (https) "
          "übertragen werden, http nur zu diesem Rechner selbst.")


def endpoint(provider_id: str, cfg: dict, profile, binding: bool, rule=None) -> tuple[str | None, str]:
    """(the address an API provider must use, a German problem text or "").

    The profile's address for that provider when it names one; else, when the division's list is not binding, the
    person's base_url from the settings; else the provider's default. When the list is binding, rule (profiles.
    endpoint_rule: all profiles of the division, failing closed) decides what the division names, and the person's own
    address is only accepted if it is the same one (scheme, host, port); otherwise nothing may be built.
    A personal address must be https (http only for this machine). The command-line providers have no address."""
    if provider_id not in DEFAULT_ENDPOINTS:
        return None, ""
    own = _text(_section(cfg, provider_id), "base_url")
    if own and not settings.safe_address(own):
        return None, UNSAFE.format(shown=shown(own))
    if binding and rule is not None:
        if rule.problem:
            return None, rule.problem
        fixed = rule.addresses.get(provider_id)
    else:
        fixed = profiles.endpoints(profile).get(provider_id)
    if not binding:
        return fixed or own or DEFAULT_ENDPOINTS[provider_id], ""
    allowed = fixed or DEFAULT_ENDPOINTS[provider_id]
    if own and _origin(own) != _origin(allowed):
        return None, ("Der Fachbereich hat die Anbieter verbindlich festgelegt. "
                      f"Ein eigener Endpunkt ({shown(own)}) ist dann nicht erlaubt; es gilt {shown(allowed)}.")
    return allowed, ""


def _check_address(url: str | None) -> None:
    if url and not settings.safe_address(url):
        raise ValueError(UNSAFE.format(shown=shown(url)))


VIBE_KEY_NAME = "VIBE_MISTRAL_API_KEY"     # where the key for Vibe is kept (key store or environment), see make()


def with_personal_models(provider_id: str, cfg: dict, overrides: dict | None) -> dict | None:
    """overrides (llm.models of the division profile) with the person's own models ([<provider>.models] of the settings)
    underneath: tier by tier the profile wins, the personal model applies where the profile names none. Only the API
    providers have personal models. The dictionary that was handed in is not changed. Entries that are not a tier with a
    valid model name are left out (the settings reader does that already; a dictionary built by hand may not)."""
    if provider_id not in settings.MODEL_SECTIONS:
        return overrides
    own = _section(cfg, provider_id).get("models")
    personal = {t: v.strip() for t, v in own.items() if t in models.TIERS and isinstance(v, str)
                and models.MODEL_NAME.fullmatch(v.strip())} if isinstance(own, dict) else {}
    if not personal:
        return overrides
    merged = dict(overrides) if isinstance(overrides, dict) else {}
    profile = merged.get(provider_id)
    profile = profile if isinstance(profile, dict) else {}
    merged[provider_id] = {**personal, **{t: v for t, v in profile.items() if v is not None}}
    return merged


KEY_NOT_FOR_ADDRESS = ("Der Schlüsselname {key_env} gehört zu {owner} und darf nicht an {shown} gehen. "
                       "(REQUESTY_API_KEY gehört zu Requesty, MISTRAL_API_KEY zu Mistral, BAM_APP_CUSTOM_API_KEY zu eigenen "
                       "Endpunkten.) "
                       "Tragen Sie für diese Adresse in den Einstellungen unter [api_openai] key_env einen anderen Namen ein, "
                       "zum Beispiel BAM_APP_CUSTOM_API_KEY, oder lassen Sie key_env weg.")


def make(provider_id: str, cfg: dict, overrides: dict | None = None, base_url: str | None = None,
         personal_models: bool = False) -> Provider:
    """overrides: llm.models of the division profile. personal_models: the person's own models from the settings apply
    where the profile names none (see with_personal_models); the default is False, because a binding list of the
    division must not be undone by them, and the caller says when they may count. base_url: the address endpoint()
    decided on (else the person's own or the default). api_openai: without a key_env in the settings the key name that
    belongs to the address applies; a key name that belongs to a service (REQUESTY_API_KEY, MISTRAL_API_KEY) is only
    used for that service's addresses (ValueError, German, otherwise). Only constructs: nothing is started or contacted."""
    if personal_models:
        overrides = with_personal_models(provider_id, cfg, overrides)
    personal = (cfg.get("personal_account", True) if isinstance(cfg, dict) else True) is not False
    # the variables the app's own API keys come from (as the settings name them) must not reach a command-line program
    drop = tuple(n for n in (_text(_section(cfg, p), "key_env") for p in ("api_anthropic", "api_openai")) if n)
    if provider_id == "claude_cli":
        return ClaudeCli(overrides=overrides, personal_account=personal, isolate=_section(cfg, "claude_cli").get("isolate") is True,
                         drop_env=drop)
    if provider_id == "vibe_cli":
        chosen = _section(cfg, "vibe_cli").get("own_key") is True
        return VibeCli(overrides=overrides, personal_account=personal, drop_env=drop, own_key=chosen,
                       api_key=settings.api_key(VIBE_KEY_NAME) if chosen else None)
    if provider_id == "api_anthropic":
        own = _section(cfg, "api_anthropic")
        key_env = _text(own, "key_env", "ANTHROPIC_API_KEY")
        owner = presets.key_owner(key_env)
        if owner is not None:
            raise ValueError(f"Der Schlüsselname {key_env} gehört zu {presets.get(owner).label} und darf nicht für Anthropic "
                             "verwendet werden. Tragen Sie unter [api_anthropic] key_env einen anderen Namen ein "
                             "(Standard: ANTHROPIC_API_KEY).")
        url = base_url or _text(own, "base_url")
        _check_address(url)
        return ApiAnthropic(overrides=overrides, api_key=settings.api_key(key_env), base_url=url, key_env=key_env)
    if provider_id == "api_openai":
        own = _section(cfg, "api_openai")
        url = base_url or _text(own, "base_url", MISTRAL)
        _check_address(url)
        key_env = _text(own, "key_env") or presets.default_key_env(url)
        owner = presets.key_owner(key_env)
        if owner is not None and presets.for_address(url) != owner:
            raise ValueError(KEY_NOT_FOR_ADDRESS.format(key_env=key_env, owner=presets.get(owner).label, shown=shown(url)))
        return ApiOpenAI(overrides=overrides, api_key=settings.api_key(key_env), base_url=url,
                         extra=own.get("extra") if isinstance(own.get("extra"), dict) else None, key_env=key_env)
    raise ValueError(f"Unbekannter KI-Anbieter „{provider_id}“. Möglich: {', '.join(IDS)}")


def probe_all(cfg: dict, overrides: dict | None = None) -> dict[str, Probe]:
    """Each provider once, in the order of IDS. Never raises: what cannot be built or asked is not ready."""
    out = {}
    for pid in IDS:
        try:
            out[pid] = make(pid, cfg, overrides, personal_models=True).probe()
        except Exception as e:         # noqa: BLE001 - the class of the problem only: its text might hold a secret
            out[pid] = Probe(False, "nicht prüfbar", type(e).__name__)
    return out
