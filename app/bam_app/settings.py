"""Settings of the person (~/.bam_app/config.toml) and API keys. Keys never live in the work folder.

  provider = "claude_cli"            # claude_cli | vibe_cli | api_anthropic | api_openai
  personal_account = true            # CLI providers: use the personal login, keep API keys away from the CLI

  [claude_cli]
  isolate = false

  workspace = "D:/BAM_DataStore_Arbeitsordner"   # absolute path of the work folder (a TOML string, so / or '...')

  [api_openai]
  base_url = "https://api.mistral.ai/v1"
  key_env = "MISTRAL_API_KEY"        # name of the environment variable or keyring entry with the key

  [api_openai.models]                # the person's own model per tier (the division profile wins, tier by tier)
  leicht = "mistral-small-latest"

  [api_anthropic]
  key_env = "ANTHROPIC_API_KEY"

  [api_anthropic.models]             # the same for this provider: leicht | mittel | schwer

  [vibe_cli]
  own_key = false                    # true: the key stored under VIBE_MISTRAL_API_KEY goes to Vibe, for its runs only

save() merges changes into the file and writes it atomically; whatever the app does not know stays as it is.
store_key() / forget_key() / has_key() keep API keys in the operating system's key store (service "bam_app"); a key is
never returned, shown, logged or part of a message.

The settings never break the app: whatever cannot be used (a file that is missing, unreadable or not valid TOML, a value
of the wrong type) is ignored value by value, and problems() tells the person in German what was ignored.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from .providers import models as _models

FILE = Path.home() / ".bam_app" / "config.toml"
DEFAULTS = {"provider": "claude_cli", "personal_account": True}
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# provider sections and the values they may hold: key -> type
SECTIONS = {"claude_cli": {"isolate": bool}, "vibe_cli": {"own_key": bool},
            "api_anthropic": {"base_url": str, "key_env": str, "models": dict},
            "api_openai": {"base_url": str, "key_env": str, "extra": dict, "models": dict}}
TOP_LEVEL = ("provider", "personal_account", "workspace")
MODEL_SECTIONS = ("api_anthropic", "api_openai")     # their "models" table: {tier: model name}
KEY_SERVICE = "bam_app"
MAX_KEY = 4096
_TYPE_WORDS = {bool: "ein Wahrheitswert (true oder false)", str: "ein Text", dict: "eine Tabelle"}


def valid_key_name(name) -> bool:
    """A name that looks like a variable name and does not belong to openBIS or pybis (that token must not be used
    as an API key, also not by a setting)."""
    return (isinstance(name, str) and bool(NAME_RE.fullmatch(name))
            and not any(part in name.upper() for part in ("OPENBIS", "PYBIS")))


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
    return parts.scheme.casefold() == "http" and host in ("localhost", "127.0.0.1", "::1")


def _model_table(section: str, table: dict, problems: list[str]) -> dict:
    """{tier: model name} of what is usable in a [section.models] table; the rest is named in problems."""
    kept = {}
    for tier, value in table.items():
        if tier not in _models.TIERS:
            problems.append(f"Einstellung „{section}.models“ kennt die Stufe „{str(tier)[:40]}“ nicht "
                            f"(erlaubt: {', '.join(_models.TIERS)}) und ignoriert sie.")
        elif isinstance(value, str) and _models.MODEL_NAME.fullmatch(value.strip()):
            kept[tier] = value.strip()
        else:
            problems.append(f"Einstellung „{section}.models.{tier}“ muss ein Modellname sein und wird ignoriert.")
    return kept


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
    return _parse(data, cfg, problems)


def _parse(data: dict, cfg: dict, problems: list[str]) -> tuple[dict, list[str]]:
    """What the values in data (the content of a settings file) mean, value by value: cfg and problems are extended."""
    provider = data.get("provider")
    if "provider" in data:
        if isinstance(provider, str) and provider.strip():
            cfg["provider"] = provider.strip()
        else:
            problems.append("Einstellung „provider“ muss ein Text sein. Es gilt der Standard.")
    if "workspace" in data:
        value = data["workspace"]
        if isinstance(value, str) and value.strip() and "\x00" not in value and Path(value.strip()).is_absolute():
            cfg["workspace"] = value.strip()
        else:
            problems.append("Einstellung „workspace“ muss ein absoluter Pfad (ein Text) sein und wird ignoriert.")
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
        if "key_env" in kept and not valid_key_name(kept["key_env"]):
            problems.append(f"Einstellung „{section}.key_env“ muss ein Name aus Buchstaben, Ziffern und _ sein "
                            "(nie einer, der zu openBIS gehört) und wird ignoriert.")
            del kept["key_env"]
        if "models" in kept:
            kept["models"] = _model_table(section, kept["models"], problems)
            if not kept["models"]:
                del kept["models"]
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


STORE_DOWN = ("Der Schlüsselspeicher des Betriebssystems ist nicht erreichbar. Ist das Paket keyring installiert "
              "(python -m pip install keyring) und gibt es auf diesem Rechner einen Schlüsselspeicher?")


def _keyring_set(name: str, value: str) -> str:
    """Put the key into the key store: "" on success, else a German sentence (never with the key or the SDK's text)."""
    try:
        import keyring
        keyring.set_password(KEY_SERVICE, name, value)
    except Exception:                  # noqa: BLE001 - not installed, no backend, locked, refused: the text may hold the key
        return STORE_DOWN
    return ""


def _keyring_delete(name: str) -> str:
    """Remove the key from the key store: "" on success (also when there was none), else a German sentence."""
    try:
        import keyring
        from keyring.errors import PasswordDeleteError
    except Exception:                  # noqa: BLE001
        return STORE_DOWN
    try:
        keyring.delete_password(KEY_SERVICE, name)
    except PasswordDeleteError:        # nothing stored under this name: as good as deleted
        return ""
    except Exception:                  # noqa: BLE001
        return STORE_DOWN
    return ""


def api_key(name) -> str | None:
    """Environment variable first, then the operating system's key store (service "bam_app").

    Never raises and never says what the key is. Only a name that looks like a variable name is looked up, and never
    one that belongs to openBIS or pybis: that token must not be used as an API key, also not by a setting."""
    if not valid_key_name(name):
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


def _key_name_problem(name) -> str:
    if valid_key_name(name):
        return ""
    return ("Der Name des Schlüssels muss aus Buchstaben, Ziffern und _ bestehen und mit einem Buchstaben oder _ beginnen; "
            "Namen, die zu openBIS gehören, sind nicht erlaubt.")


def store_key(name, value) -> str:
    """Put an API key into the operating system's key store. "" on success, else a German sentence; the key is never in it."""
    problem = _key_name_problem(name)
    if problem:
        return problem
    if not isinstance(value, str):
        return "Der Schlüssel muss ein Text sein."
    value = value.strip()
    if not value:
        return "Der Schlüssel ist leer."
    if len(value) > MAX_KEY:
        return f"Der Schlüssel ist zu lang (höchstens {MAX_KEY} Zeichen)."
    if any(c.isspace() or not c.isprintable() for c in value):
        return "Der Schlüssel darf keine Leerzeichen, Zeilenumbrüche oder Steuerzeichen enthalten."
    try:
        return _keyring_set(name, value)
    except Exception:                  # noqa: BLE001 - the text of an exception may hold the key
        return STORE_DOWN


def forget_key(name) -> str:
    """Remove an API key from the key store. "" on success, else a German sentence. An environment variable stays."""
    problem = _key_name_problem(name)
    if problem:
        return problem
    try:
        return _keyring_delete(name)
    except Exception:                  # noqa: BLE001
        return STORE_DOWN


def has_key(name) -> bool:
    """Whether api_key(name) would find a key (environment or key store). Never returns the key."""
    return api_key(name) is not None


# --- writing the settings --------------------------------------------------------------------------------------------

def _without_none(value):
    """The changes with every None (a key to remove) left out; empty tables that result are left out too."""
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        if v is None:
            continue
        v = _without_none(v)
        if not (isinstance(v, dict) and not v):
            out[k] = v
    return out


def _unknown(changes: dict) -> list[str]:
    """Names in changes that the app does not know: it would not read them back."""
    out = []
    for key, value in changes.items():
        if key in TOP_LEVEL:
            continue
        if key not in SECTIONS:
            out.append(f"Die Einstellung „{str(key)[:40]}“ kennt die App nicht.")
        elif isinstance(value, dict):
            out += [f"Die Einstellung „{key}.{str(k)[:40]}“ kennt die App nicht." for k in value if k not in SECTIONS[key]]
    return out


def _merge(base: dict, changes: dict) -> dict:
    """base with changes laid over it key by key (tables recursively); a None removes the key. base is not changed."""
    out = dict(base)
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            merged = _merge(out[key] if isinstance(out.get(key), dict) else {}, value)
            if merged:
                out[key] = merged
            else:
                out.pop(key, None)         # a table that is empty after the change is not kept
        else:
            out[key] = value
    return out


def save(changes: dict, path=None) -> list[str]:
    """Merge changes into the settings file and write it atomically. Returns German problem sentences; an empty list
    means it was written. Never raises. Top-level values and the tables of a provider are merged key by key, a value of
    None removes the key, and whatever the app does not know stays as it is. Nothing is written when a change would
    not be read back (the same rules as when the file is read), when the existing file is not valid TOML (it is not
    overwritten) or when the file or its folder cannot be written."""
    try:
        return _save(changes, Path(FILE if path is None else path))
    except Exception as e:             # noqa: BLE001 - save never raises
        return [f"Die Einstellungen konnten nicht gespeichert werden ({type(e).__name__})."]


def _save(changes, path: Path) -> list[str]:
    if not isinstance(changes, dict) or any(not isinstance(k, str) for k in changes):
        return ["Die Änderungen der Einstellungen müssen eine Liste von Namen und Werten sein."]
    wanted = _without_none(changes)
    refused = _unknown(changes)
    if not refused:
        _, refused = _parse(wanted, {}, [])
    if refused:
        return [*refused, "Es wurde nichts gespeichert."]
    existing: dict = {}
    if path.is_dir():
        return [f"{path.name} ist ein Ordner und keine Einstellungsdatei. Es wurde nichts gespeichert."]
    if path.exists():
        try:
            existing = tomllib.loads(path.read_text(encoding="utf-8"))
        except OSError:
            return [f"Die Einstellungsdatei {path.name} kann nicht gelesen werden. Es wurde nichts gespeichert."]
        except (ValueError, RecursionError, MemoryError):
            return [f"Die Einstellungsdatei {path.name} ist kein gültiges TOML und wird nicht überschrieben. "
                    "Bitte reparieren oder löschen Sie die Datei."]
    try:
        import tomli_w
        text = tomli_w.dumps(_merge(existing, changes))
    except ImportError:
        return ["Das Paket tomli-w fehlt: python -m pip install tomli-w"]
    except (TypeError, ValueError):
        return ["Die Änderungen enthalten einen Wert, der sich nicht als TOML schreiben lässt. Es wurde nichts gespeichert."]
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
        tmp = Path(tmp_name)
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        tmp = None
    except OSError:
        return [f"Die Einstellungsdatei {path.name} kann nicht geschrieben werden. Es wurde nichts gespeichert."]
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
    return []
