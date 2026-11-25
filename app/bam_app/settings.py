"""Settings of the person (~/.bam_app/config.toml) and API keys. Keys never live in the work folder.

  provider = "claude_cli"            # claude_cli | vibe_cli | api_anthropic | api_openai
  personal_account = true            # CLI providers: use the personal login, keep API keys away from the CLI

  [claude_cli]
  isolate = false

  [api_openai]
  base_url = "https://api.mistral.ai/v1"
  key_env = "MISTRAL_API_KEY"        # name of the environment variable or keyring entry with the key

  [api_anthropic]
  key_env = "ANTHROPIC_API_KEY"

The settings never break the app: whatever cannot be used (a file that is missing, unreadable or not valid TOML, a value
of the wrong type) is ignored value by value, and problems() tells the person in German what was ignored.
"""

from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

FILE = Path.home() / ".bam_app" / "config.toml"
DEFAULTS = {"provider": "claude_cli", "personal_account": True}
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# provider sections and the values they may hold: key -> type
SECTIONS = {"claude_cli": {"isolate": bool}, "api_anthropic": {"base_url": str, "key_env": str},
            "api_openai": {"base_url": str, "key_env": str, "extra": dict}}
_TYPE_WORDS = {bool: "ein Wahrheitswert (true oder false)", str: "ein Text", dict: "eine Tabelle"}


def safe_address(url) -> bool:
    """May requests with a key and the content go to this address? https; http only to this machine itself."""
    try:
        parts = urlsplit(str(url).strip())
        host = (parts.hostname or "").casefold()
        parts.port                                      # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        return False
    if not host or "@" in parts.netloc:
        return False
    if parts.scheme.casefold() == "https":
        return True
    return parts.scheme.casefold() == "http" and (host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"))


def _read(path) -> tuple[dict, list[str]]:
    """The settings and the problems found. Never raises."""
    path = Path(FILE if path is None else path)
    cfg, problems = dict(DEFAULTS), []
    try:
        if not path.is_file():
            return cfg, problems
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError, MemoryError) as e:     # ValueError: bad TOML and bad UTF-8
        kind = "nicht gelesen werden" if isinstance(e, OSError) else "nicht als TOML verstanden werden"
        return cfg, [f"Die Einstellungsdatei {path.name} kann {kind}. Es gelten die Standardwerte."]
    except Exception:                                                    # noqa: BLE001 - settings never break the app
        return cfg, [f"Die Einstellungsdatei {path.name} kann nicht gelesen werden. Es gelten die Standardwerte."]
    provider = data.get("provider")
    if "provider" in data:
        if isinstance(provider, str) and provider.strip():
            cfg["provider"] = provider.strip()
        else:
            problems.append("Einstellung „provider“ muss ein Text sein. Es gilt der Standard.")
    if "personal_account" in data:
        if isinstance(data["personal_account"], bool):
            cfg["personal_account"] = data["personal_account"]
        else:
            problems.append("Einstellung „personal_account“ muss true oder false sein. Es gilt der Standard.")
    for section, keys in SECTIONS.items():
        if section not in data:
            continue
        table = data[section]
        if not isinstance(table, dict):
            problems.append(f"Einstellung „{section}“ muss ein Abschnitt [{section}] sein und wird ignoriert.")
            continue
        kept = {}
        for key, kind in keys.items():
            if key not in table:
                continue
            value = table[key]
            if isinstance(value, kind) and not (kind is str and not value.strip()):
                kept[key] = value.strip() if kind is str else value
            else:
                problems.append(f"Einstellung „{section}.{key}“ muss {_TYPE_WORDS[kind]} sein und wird ignoriert.")
        if "base_url" in kept and not safe_address(kept["base_url"]):
            problems.append(f"Einstellung „{section}.base_url“ muss eine https-Adresse sein (http nur für diesen Rechner selbst). "
                            "Der Anbieter wird nicht gestartet, solange das so ist.")      # the value stays: the provider refuses it
        if kept:
            cfg[section] = kept
    return cfg, problems


def load(path: Path | None = None) -> dict:
    """The defaults plus what the file says. Never raises; see problems() for what was ignored."""
    return _read(path)[0]


def problems(path: Path | None = None) -> list[str]:
    """German sentences about whatever in the settings file could not be used. Never raises."""
    return _read(path)[1]


def _keyring(name: str) -> str | None:
    try:
        import keyring
        value = keyring.get_password("bam_app", name)
    except Exception:                  # noqa: BLE001 - not installed, no backend, locked, failing: no key from here
        return None
    return value if isinstance(value, str) else None


def api_key(name) -> str | None:
    """Environment variable first, then the operating system's key store (service "bam_app").

    Never raises and never says what the key is. Only a name that looks like a variable name is looked up, and never
    one that belongs to openBIS or pybis: that token must not be used as an API key, also not by a setting."""
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return None
    if any(part in name.upper() for part in ("OPENBIS", "PYBIS")):
        return None
    value = os.environ.get(name, "").strip()
    if value:
        return value
    try:
        found = _keyring(name)
    except Exception:                  # noqa: BLE001
        return None
    found = found.strip() if isinstance(found, str) else ""
    return found or None
