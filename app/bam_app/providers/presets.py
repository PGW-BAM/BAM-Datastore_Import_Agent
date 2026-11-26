"""Presets for the api_openai provider: where it talks to and under which name its key is kept.

A preset is data for the interface. Choosing one means handing changes() to settings.save(): that writes base_url and
key_env of the section [api_openai]. The keys of the other presets stay in the key store.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from .. import settings

DEFAULT = "mistral"        # what the adapter uses without a base_url


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    addresses: tuple[tuple[str, str], ...]     # (label of the address, base_url); empty: the person names it
    key_env: str
    description: str
    privacy: str


PRESETS = (
    Preset("requesty", "Requesty",
           (("EU (Frankfurt)", "https://router.eu.requesty.ai/v1"), ("Weltweit", "https://router.requesty.ai/v1")),
           "REQUESTY_API_KEY",
           "Ein Vermittler, über den Sie Modelle vieler Anbieter mit einem Schlüssel nutzen.",
           "Ihre Anfragen laufen über Requesty. Die EU-Adresse betrifft die eigene Verarbeitung bei Requesty; wo das Modell "
           "rechnet, bestimmt das gewählte Modell."),
    Preset("mistral", "Mistral",
           (("Mistral", "https://api.mistral.ai/v1"),),
           "MISTRAL_API_KEY",
           "Die Schnittstelle von Mistral AI selbst.",
           "Ihre Anfragen gehen direkt an Mistral AI; dort gelten deren Bedingungen für die Verarbeitung."),
    Preset("custom", "Eigener Endpunkt",
           (),
           "BAM_APP_CUSTOM_API_KEY",
           "Ein anderer Dienst, der wie die Schnittstelle von OpenAI antwortet, zum Beispiel ein Server der BAM.",
           "Ihre Anfragen und der Schlüssel gehen an die Adresse, die Sie eintragen. Prüfen Sie, wem sie gehört; "
           "erlaubt sind nur https-Adressen (http nur für diesen Rechner selbst)."),
)


def all() -> list[Preset]:
    return list(PRESETS)


def get(preset_id: str) -> Preset:
    for preset in PRESETS:
        if preset.id == preset_id:
            return preset
    raise ValueError(f"Die Vorlage „{str(preset_id)[:40]}“ gibt es nicht. Möglich: {', '.join(p.id for p in PRESETS)}")


def _norm(url) -> tuple | None:
    """Scheme, host, port (default port filled in), path without a trailing slash and query; None when unreadable."""
    try:
        parts = urlsplit(str(url).strip())
        scheme = parts.scheme.casefold()
        port = parts.port or {"https": 443, "http": 80}.get(scheme)
        if not parts.hostname:
            return None
        return (scheme, parts.hostname.casefold(), port, parts.path.rstrip("/"), parts.query)
    except ValueError:
        return None


def which(cfg: dict) -> str:
    """The id of the preset the settings select. Without a base_url that is the adapter's default (mistral); an address
    that no preset names is "custom"."""
    section = cfg.get("api_openai") if isinstance(cfg, dict) else None
    url = section.get("base_url") if isinstance(section, dict) else None
    if not isinstance(url, str) or not url.strip():
        return DEFAULT
    wanted = _norm(url)
    if wanted is not None:
        for preset in PRESETS:
            if any(_norm(address) == wanted for _, address in preset.addresses):
                return preset.id
    return "custom"


def changes(preset_id: str, base_url: str | None = None) -> dict:
    """What to hand to settings.save() to select the preset. A fixed preset may be given one of its own addresses (the
    first is used otherwise); "custom" needs an address that settings.safe_address accepts. ValueError (German) otherwise."""
    preset = get(preset_id)
    if preset.addresses:
        if base_url is None:
            url = preset.addresses[0][1]
        else:
            known = {_norm(address): address for _, address in preset.addresses}
            url = known.get(_norm(base_url))
            if url is None:
                raise ValueError(f"Die Adresse gehört nicht zur Vorlage „{preset.label}“. Möglich: "
                                 + ", ".join(address for _, address in preset.addresses))
    else:
        url = base_url.strip() if isinstance(base_url, str) else ""
        if not url:
            raise ValueError("Für einen eigenen Endpunkt brauchen Sie eine Adresse.")
        if not settings.safe_address(url):
            raise ValueError("Die Adresse ist nicht erlaubt: Sie muss mit https:// beginnen (http nur für diesen Rechner selbst) "
                             "und darf keine Zugangsdaten enthalten.")
    return {"api_openai": {"base_url": url, "key_env": preset.key_env}}
