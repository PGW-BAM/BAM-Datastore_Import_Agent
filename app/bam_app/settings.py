"""Settings of the person (~/.bam_app/config.toml) and API keys. Keys never live in the work folder.

  provider = "claude_cli"            # claude_cli | vibe_cli | api_anthropic | api_openai
  personal_account = true            # CLI providers: use the personal login, keep API keys away from the CLI
  workspace = "D:/BAM_DataStore_Arbeitsordner"   # absolute path of the work folder (a TOML string, so / or '...')
  model_choice = "nach_aufgabe"      # nach_aufgabe: harder tasks get the stronger model | leicht | mittel | schwer: that
                                     # tier's model for every task

  [claude_cli]
  isolate = false

  [api_openai]
  base_url = "https://api.mistral.ai/v1"
  key_env = "MISTRAL_API_KEY"        # name of the variable or key store entry with the key; it must end in _API_KEY

  [api_openai.models]                # the person's own model per tier (the division profile wins, tier by tier)
  leicht = "mistral-small-latest"

  [api_anthropic]
  key_env = "ANTHROPIC_API_KEY"

  [api_anthropic.models]             # the same for this provider: leicht | mittel | schwer

  [vibe_cli]
  own_key = false                    # true: the key stored under VIBE_MISTRAL_API_KEY goes to Vibe, for its runs only

Key names belong to services: REQUESTY_API_KEY only goes to Requesty's addresses and MISTRAL_API_KEY only to Mistral's.
An endpoint that is neither Mistral nor Requesty uses the key name BAM_APP_CUSTOM_API_KEY unless another name that
belongs to no service is set; MISTRAL_API_KEY and REQUESTY_API_KEY are refused for it (and BAM_APP_CUSTOM_API_KEY is
refused for the addresses of Mistral and Requesty). registry.make enforces this.

save() merges changes into the file and writes it atomically, one save at a time (a lock; the web server is threaded);
whatever the app does not know stays as it is (comments and formatting do not: the old file is then kept as
config.toml.bak, .bak2 ... .bak5, never overwriting an earlier one until all five exist, and last_note() says so; the
note belongs to the calling thread's own last save).
store_key() / forget_key() / has_key() keep API keys in the operating system's key store (service "bam_app"); a key is
never returned, shown, logged or part of a message.

Environment rule: api_key() reads os.environ only for the app's documented names: MISTRAL_API_KEY, REQUESTY_API_KEY,
ANTHROPIC_API_KEY, VIBE_MISTRAL_API_KEY and names starting with BAM_APP_. Every other valid name (OPENAI_API_KEY, ...) is
looked up only in the key store, where only an explicit store_key puts it: a key of another service lying in the
environment is never picked up just because a settings file names it. has_key() follows.

The settings never break the app: whatever cannot be used (a file that is missing, unreadable or not valid TOML, a value
of the wrong type) is ignored value by value, and problems() tells the person in German what was ignored.
"""

from __future__ import annotations

import contextlib
import os
import re
import tempfile
import threading
import time
import tomllib
import unicodedata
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
TOP_LEVEL = ("provider", "personal_account", "workspace", "model_choice", "language")
LANGUAGES = ("de", "en")      # bam_app.i18n.LANGUAGES: the language of the pages that belong to no project
MODEL_CHOICES = ("nach_aufgabe", "leicht", "mittel", "schwer")      # tiers.MODEL_CHOICES
MODEL_SECTIONS = ("api_anthropic", "api_openai")     # their "models" table: {tier: model name}
KEY_SERVICE = "bam_app"
MAX_KEY = 4096
_TYPE_WORDS = {bool: "ein Wahrheitswert (true oder false)", str: "ein Text", dict: "eine Tabelle"}


def valid_key_name(name) -> bool:
    """A name that looks like a variable name, ends in _API_KEY (upper or lower case) and does not belong to openBIS or
    pybis (that token must not be used as an API key, also not by a setting). Any other variable (GITHUB_TOKEN, PATH)
    is not an API key of this app."""
    return (isinstance(name, str) and bool(NAME_RE.fullmatch(name)) and name.upper().endswith("_API_KEY")
            and not any(part in name.upper() for part in ("OPENBIS", "PYBIS")))


DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
MAX_PATH_TEXT = 1024
PROTECTED_FOLDERS = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData", "USERPROFILE")   # variables; the folders themselves


def _folder_key(text: str) -> str:
    return os.path.normcase(os.path.normpath(text)).rstrip("\\/")


def valid_workspace(value) -> bool:
    """An absolute path for the work folder. Refused: characters of the Unicode categories Cc and Cf, a \\\\.\\ or \\\\?\\
    prefix, a relative path, a drive root, a UNC path without a share, a colon after the drive (alternate data stream),
    a .. part, a part that ends in a space or a dot, a part that is a Windows device name (con, nul, com1, also written
    with superscript digits), more than 1024 characters, and the Windows folder, the Program Files folders, ProgramData
    and the bare user profile folder themselves (their sub-folders are fine). A UNC share and a mapped drive are allowed."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if not text or len(text) > MAX_PATH_TEXT or any(unicodedata.category(c) in ("Cc", "Cf") for c in text):
        return False
    norm = text.replace("/", "\\")
    if norm.startswith(("\\\\?\\", "\\\\.\\")) or not Path(text).is_absolute():
        return False
    unc = norm.startswith("\\\\")
    comps = [c for c in norm.split("\\") if c]
    if len(comps) < 2:          # a UNC path needs server and share; a drive path needs more than the drive
        return False
    if any(":" in c for c in (comps if unc else comps[1:])):
        return False
    for part in comps[2:] if unc else comps[1:]:
        stem = unicodedata.normalize("NFKC", part).split(".")[0].rstrip(" ").upper()
        if part == ".." or part.endswith((" ", ".")) or stem in DEVICE_NAMES:
            return False
    own = _folder_key(text)
    return all(not (v := os.environ.get(var)) or _folder_key(v) != own for var in PROTECTED_FOLDERS)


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
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))      # a byte order mark (Notepad) is no part of the TOML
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
        if valid_workspace(value):
            cfg["workspace"] = value.strip()
        else:
            problems.append("Einstellung „workspace“ muss ein absoluter Pfad (ein Text) zu einem Ordner sein, nicht das "
                            "Hauptverzeichnis eines Laufwerks, ohne „..“, Gerätenamen wie con oder nul und Steuerzeichen; "
                            "sie wird ignoriert.")
    if "model_choice" in data:
        if data["model_choice"] in MODEL_CHOICES:
            cfg["model_choice"] = data["model_choice"]
        else:
            problems.append("Einstellung „model_choice“ muss nach_aufgabe, leicht, mittel oder schwer sein. Es gilt: nach Aufgabe.")
    if "language" in data:
        if data["language"] in LANGUAGES:
            cfg["language"] = data["language"]
        else:
            problems.append("Einstellung „language“ muss de oder en sein. Es gilt Deutsch.")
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
            problems.append(f"Einstellung „{section}.key_env“ muss ein Name aus Buchstaben, Ziffern und _ sein, "
                            "der auf _API_KEY endet (nie einer, der zu openBIS gehört); er wird ignoriert, es gilt der Standardname.")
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


ENV_NAMES = ("MISTRAL_API_KEY", "REQUESTY_API_KEY", "ANTHROPIC_API_KEY", "VIBE_MISTRAL_API_KEY")
ENV_PREFIX = "BAM_APP_"


def env_name_allowed(name) -> bool:
    """May the environment supply the key of this name? Only the app's documented names and those starting with BAM_APP_."""
    upper = name.upper() if isinstance(name, str) else ""
    return upper in ENV_NAMES or upper.startswith(ENV_PREFIX)


def api_key(name) -> str | None:
    """The environment variable (only for the app's own names, see env_name_allowed), then the operating system's key
    store (service "bam_app").

    Never raises and never says what the key is. Only a name that looks like a variable name is looked up, and never
    one that belongs to openBIS or pybis: that token must not be used as an API key, also not by a setting."""
    if not valid_key_name(name):
        return None
    value = os.environ.get(name, "").strip() if env_name_allowed(name) else ""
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
    return ("Der Name des Schlüssels muss aus Buchstaben, Ziffern und _ bestehen, mit einem Buchstaben oder _ beginnen und "
            "auf _API_KEY enden; Namen, die zu openBIS gehören, sind nicht erlaubt.")


KEY_FORM = re.compile(r"[A-Za-z0-9._~+/=:-]{8,4096}")      # what an API key looks like: no blanks, quotes, backslashes, umlauts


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
    if not KEY_FORM.fullmatch(value):
        return ("Der Schlüssel hat nicht die übliche Form: erlaubt sind mindestens 8 Zeichen aus Buchstaben, Ziffern und "
                ". _ ~ + / = : - (ohne Anführungszeichen, Backslash, Umlaute). Bitte kopieren Sie ihn noch einmal.")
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


def _shape(changes: dict) -> list[str]:
    """A table where the app expects a single value (it would be dropped as empty and so remove the value): refused."""
    out = []
    for key, value in changes.items():
        if key in TOP_LEVEL:
            if isinstance(value, dict):
                out.append(f"Die Einstellung „{key}“ ist ein einzelner Wert, kein Abschnitt.")
        elif key in SECTIONS:
            if value is not None and not isinstance(value, dict):
                out.append(f"Die Einstellung „{key}“ muss ein Abschnitt sein.")
            elif isinstance(value, dict):
                for k, v in value.items():
                    if isinstance(v, dict) and SECTIONS[key].get(k) is not dict:
                        out.append(f"Die Einstellung „{key}.{str(k)[:40]}“ ist ein einzelner Wert, kein Abschnitt.")
                    elif k == "models" and isinstance(v, dict) and any(isinstance(x, dict) for x in v.values()):
                        out.append(f"Die Einstellung „{key}.models“ nennt je Stufe ein Modell, keinen Abschnitt.")
    return out


def _drop_foreign_key_env(merged: dict, changes: dict) -> None:
    """A change of api_openai.base_url without a key_env: a stored key_env that belongs to another service than the new
    address is removed, so that the default for the address applies (the key of one service must not go to another)."""
    section = changes.get("api_openai")
    if not isinstance(section, dict) or "base_url" not in section or "key_env" in section:
        return
    own = merged.get("api_openai")
    if not isinstance(own, dict):
        return
    from .providers import presets             # imported here: presets imports this module
    owner = presets.key_owner(own.get("key_env"))
    if owner is not None and presets.for_address(section["base_url"]) != owner:
        del own["key_env"]
        if not own:
            del merged["api_openai"]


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
    None removes the key, and whatever the app does not know stays as it is. A change of api_openai.base_url without a
    key_env in the same change removes a stored key_env that belongs to another service (REQUESTY_API_KEY, MISTRAL_API_KEY)
    than the new address, so that the default key name for the address applies. Nothing is written when a change would
    not be read back (the same rules as when the file is read, and a table where a single value belongs is refused),
    when the existing file is not valid TOML (it is not overwritten), when what is about to be written does not read
    back as the merged settings, or when the file or its folder cannot be written.

    Comments and formatting of an existing file do not survive (the file is written from its data): then the old file is
    first copied to <name>.bak, and last_note() returns the German sentence that says so (and "" after any other save).
    The file is read and written as UTF-8; a byte order mark is accepted and not written.

    One save runs at a time (a lock around the whole read, merge and write: the web server is threaded). os.replace is
    retried up to 5 times with 50 ms pauses on a PermissionError, since another process may hold the file for a moment.
    The note is kept per thread: last_note() returns that of the calling thread's own last save."""
    _note.text = ""
    try:
        with _save_lock:
            return _save(changes, Path(FILE if path is None else path))
    except Exception as e:             # noqa: BLE001 - save never raises
        _note.text = ""
        return [f"Die Einstellungen konnten nicht gespeichert werden ({type(e).__name__})."]


_save_lock = threading.Lock()
_note = threading.local()
MAX_BACKUPS = 5
REPLACE_TRIES = 5
REPLACE_PAUSE = 0.05


def last_note() -> str:
    """A German sentence about the calling thread's last save() (comments of the file were not kept; where the old version
    lies), or "" (also after a save that failed)."""
    return getattr(_note, "text", "")


def _backup_path(path: Path) -> Path:
    """<name>.bak, then .bak2 ... .bak5: the first that does not exist yet; when all exist, the oldest one."""
    names = [path.with_name(path.name + (".bak" if i == 1 else f".bak{i}")) for i in range(1, MAX_BACKUPS + 1)]
    for candidate in names:
        if not candidate.exists():
            return candidate
    def age(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    return min(names, key=age)


def _replace(src: Path, dst: Path) -> None:
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_PAUSE)


def _save(changes, path: Path) -> list[str]:
    if not isinstance(changes, dict) or any(not isinstance(k, str) for k in changes):
        return ["Die Änderungen der Einstellungen müssen eine Liste von Namen und Werten sein."]
    refused = _unknown(changes) + _shape(changes)
    if not refused:
        _, refused = _parse(_without_none(changes), {}, [])
    if refused:
        return [*refused, "Es wurde nichts gespeichert."]
    existing: dict = {}
    raw = None
    if path.is_dir():
        return [f"{path.name} ist ein Ordner und keine Einstellungsdatei. Es wurde nichts gespeichert."]
    if path.exists():
        try:
            raw = path.read_bytes()
            old_text = raw.decode("utf-8-sig")
            existing = tomllib.loads(old_text)
        except OSError:
            return [f"Die Einstellungsdatei {path.name} kann nicht gelesen werden. Es wurde nichts gespeichert."]
        except (ValueError, RecursionError, MemoryError):
            return [f"Die Einstellungsdatei {path.name} ist kein gültiges TOML und wird nicht überschrieben. "
                    "Bitte reparieren oder löschen Sie die Datei."]
    try:
        import tomli_w
        merged = _merge(existing, changes)
        _drop_foreign_key_env(merged, changes)
        text = tomli_w.dumps(merged)
        loses = raw is not None and old_text.replace("\r\n", "\n").strip() != tomli_w.dumps(existing).strip()
    except ImportError:
        return ["Das Paket tomli-w fehlt: python -m pip install tomli-w"]
    except (TypeError, ValueError):
        return ["Die Änderungen enthalten einen Wert, der sich nicht als TOML schreiben lässt. Es wurde nichts gespeichert."]
    try:
        readable = tomllib.loads(text) == merged
    except (ValueError, RecursionError):
        readable = False
    if not readable:
        return ["Die Einstellungen ließen sich nicht sicher als TOML schreiben (sie wären anders gelesen worden). "
                "Es wurde nichts gespeichert."]
    backup = _backup_path(path)
    if loses:
        try:
            backup.write_bytes(raw)
        except OSError:
            return [f"Die alte Fassung von {path.name} ließ sich nicht als {backup.name} sichern. Es wurde nichts gespeichert."]
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
        tmp = Path(tmp_name)
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
        tmp = None
    except OSError:
        return [f"Die Einstellungsdatei {path.name} kann nicht geschrieben werden. Es wurde nichts gespeichert."]
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink()
    if loses:
        _note.text = (f"Kommentare der Datei {path.name} wurden nicht übernommen; "
                      f"die alte Fassung liegt in {backup.name}.")
    return []
