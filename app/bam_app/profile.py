"""Division profile (profiles/<fb>.yaml): recommendations, earlier projects, building blocks. Read only here.

Profiles are edited by hand by the division's data steward, and projects by many people: nothing here trusts a file.
A broken profile or project is skipped (problems() names broken profiles); it never breaks someone else's project.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .state import State, StateError
from .workspace import Workspace


@dataclass
class Profile:
    path: Path
    data: dict


def _norm(division) -> str:
    return "".join(str(division or "").casefold().split())


TOP_KEYS = ("division", "bam_oe", "maintainers", "instances", "inventory_projects", "standard", "recommendations",
            "precedents", "glossary", "interview_extra", "llm", "notes")
LLM_KEYS = ("allowed", "binding", "default", "models", "endpoints")
ENDINGS = (".yaml", ".yml")


class _Strict(yaml.SafeLoader):
    """SafeLoader that refuses a mapping with the same key twice."""


def _no_duplicates(loader, node, deep=False):
    keys = [repr(loader.construct_object(k, deep=True)) for k, _ in node.value]
    if len(keys) != len(set(keys)):
        raise yaml.constructor.ConstructorError(None, None, "doppelter Schlüssel", node.start_mark)
    return loader.construct_mapping(node, deep)


_Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicates)


def _yaml(path: Path, strict: bool = False) -> dict | None:
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
        data = yaml.load(text, Loader=_Strict) if strict else yaml.safe_load(text)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError, TypeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _files(ws: Workspace) -> list[Path]:
    """Profile files: *.yaml and *.yml, whatever the case of the ending."""
    if not ws.profiles_dir.is_dir():
        return []
    return sorted(p for p in ws.profiles_dir.iterdir() if p.is_file() and p.suffix.casefold() in ENDINGS)


def _misnamed(ws: Workspace) -> list[str]:
    """Files that were meant as profiles but are not read, e.g. fb72.yaml.txt as some editors save it."""
    if not ws.profiles_dir.is_dir():
        return []
    return sorted(p.name for p in ws.profiles_dir.iterdir() if p.is_file() and p.suffix.casefold() not in ENDINGS
                  and not p.name.endswith(("~", ".bak", ".orig"))
                  and any(e in p.name.casefold() for e in ENDINGS))


def _unknown_keys(data: dict) -> list[str]:
    """Entries the app does not know. A misspelled or misplaced key could hide the binding provider list,
    so an unknown entry makes the provider rule undeterminable."""
    out = [f"unbekannter Eintrag „{k}“" for k in data if k not in TOP_KEYS]
    llm = data.get("llm")
    if isinstance(llm, dict):
        out += [f"unbekannter Eintrag „llm.{k}“" for k in llm if k not in LLM_KEYS]
    return out


def _part(profile: Profile | None, key: str, kind: type = dict):
    """A section of the profile in the expected shape, else an empty one."""
    value = profile.data.get(key) if profile else None
    return value if isinstance(value, kind) else kind()


def _endpoint_problems(ws: Workspace) -> list[str]:
    out = []
    for path in _files(ws):
        data = _yaml(path, strict=True)
        llm = data.get("llm") if data else None
        raw = llm.get("endpoints") if isinstance(llm, dict) else None
        if raw is None:
            continue
        if not isinstance(raw, dict):
            out.append(f"{path.name}: „llm.endpoints“ ist keine Zuordnung von Anbieter zu Adresse und wird nicht beachtet")
            continue
        for key, value in raw.items():
            if not isinstance(key, str) or key.strip().casefold() not in API_PROVIDERS:
                out.append(f"{path.name}: „llm.endpoints“ nennt den Anbieter {key!r}, der keinen Endpunkt hat "
                           f"(möglich: {', '.join(API_PROVIDERS)})")
            elif _https_address(value) is None:
                out.append(f"{path.name}: „llm.endpoints.{key}“ ist keine https-Adresse ohne Benutzerangaben und wird nicht beachtet")
    return out


def problems(ws: Workspace) -> list[str]:
    """What is wrong with the profile files, for the person who maintains them."""
    out, seen = [f"{n}: wird nicht gelesen (falsche Dateiendung, erwartet .yaml)" for n in _misnamed(ws)], {}
    for path in _files(ws):
        data = _yaml(path, strict=True)
        if data is None:
            out.append(f"{path.name}: nicht lesbar (kein gültiges YAML oder kein Objekt)")
            continue
        out += [f"{path.name}: {fault}; erlaubt sind {', '.join(TOP_KEYS)} und unter llm {', '.join(LLM_KEYS)}"
                for fault in _unknown_keys(data)]
        if not _norm(data.get("division")):
            out.append(f"{path.name}: „division“ fehlt")
        else:
            seen.setdefault(_norm(data.get("division")), []).append(path.name)
        llm = data.get("llm")
        if llm is None:
            continue
        if not isinstance(llm, dict):
            out.append(f"{path.name}: „llm“ ist nicht lesbar; bis zur Korrektur ist kein KI-Anbieter erlaubt")
            continue
        if llm.get("binding") is not None and not isinstance(llm.get("binding"), bool):
            out.append(f"{path.name}: „llm.binding“ sollte true oder false sein; {llm.get('binding')!r} zählt als verbindlich")
        allowed = llm.get("allowed")
        if _binding(Profile(path, data)) and not isinstance(allowed, list):
            out.append(f"{path.name}: „llm.allowed“ ist keine Liste; bis zur Korrektur ist kein KI-Anbieter erlaubt")
        for a in allowed if isinstance(allowed, list) else []:
            if not isinstance(a, str) or a.strip().casefold() not in KNOWN_PROVIDERS:
                out.append(f"{path.name}: „llm.allowed“ nennt den unbekannten Anbieter {a!r} (bekannt: {', '.join(KNOWN_PROVIDERS)})")
    out += _endpoint_problems(ws)
    out += [f"{', '.join(names)}: mehrere Profile für denselben Fachbereich; für KI-Anbieter gilt die strengste Vorgabe"
            for names in seen.values() if len(names) > 1]
    return out


def for_division(ws: Workspace, division: str) -> Profile | None:
    if not _norm(division):
        return None
    for path in _files(ws):
        data = _yaml(path, strict=True)
        if data is not None and _norm(data.get("division")) == _norm(division):
            return Profile(path, data)
    return None


KNOWN_PROVIDERS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai", "fake")


def _binding(profile: Profile) -> bool:
    """Is the provider list binding? Only a missing llm section, a missing binding key or an explicit false leaves it
    open. A steward who writes "ja", 1 or an empty "binding:" means yes, and an llm section that is not readable as
    a mapping is treated as binding too."""
    raw = profile.data.get("llm")
    if raw is None:
        return False
    if not isinstance(raw, dict):
        return True
    return "binding" in raw and raw["binding"] is not False


def _allowed(profile: Profile) -> frozenset[str] | None:
    """The provider ids of a binding list; None when the list is not binding. A list that cannot be read allows nothing."""
    if not _binding(profile):
        return None
    allowed = _part(profile, "llm").get("allowed")
    if not isinstance(allowed, list):
        return frozenset()
    return frozenset(a.strip().casefold() for a in allowed if isinstance(a, str))


def is_binding(profile: Profile | None) -> bool:
    """Is the provider list of this profile binding? (For several profiles of one division: provider_rule().)"""
    return bool(profile) and _binding(profile)


API_PROVIDERS = ("api_anthropic", "api_openai")      # the providers that have an endpoint


def _https_address(value) -> str | None:
    """An https:// address with a host and without user info, query or fragment; else None."""
    if not isinstance(value, str) or not value.strip() or any(c.isspace() or ord(c) < 32 for c in value.strip()):
        return None
    try:
        parts = urlsplit(value.strip())
        parts.port                                  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        return None
    if parts.scheme.casefold() != "https" or not parts.hostname or "@" in parts.netloc or parts.query or parts.fragment:
        return None
    return value.strip()


def endpoints(profile: Profile | None) -> dict[str, str]:
    """llm.endpoints: the address each API provider must use. Only entries for a known provider whose address is
    https:// without user info; the others are named by problems()."""
    raw = _part(profile, "llm").get("endpoints")
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key, value in raw.items():
        address = _https_address(value)
        if isinstance(key, str) and key.strip().casefold() in API_PROVIDERS and address:
            out[key.strip().casefold()] = address
    return out


@dataclass(frozen=True)
class EndpointRule:
    addresses: dict[str, str]        # provider id -> the one address every profile of the division agrees on
    problem: str = ""                # set: the endpoints cannot be determined, so no API provider may be made


def _same_address(value: str) -> str:
    """An address as it is compared: scheme and host in lower case, no default port, no trailing slash."""
    parts = urlsplit(value.strip())
    port = f":{parts.port}" if parts.port and parts.port != 443 else ""
    return f"{parts.scheme.casefold()}://{(parts.hostname or '').casefold()}{port}{parts.path.rstrip('/')}"


def endpoint_rule(ws: Workspace, division: str) -> EndpointRule:
    """The endpoints of all profiles of a division, for a binding provider list. Fails closed like provider_rule():
    an entry under llm.endpoints that cannot be used (not an https address, user info or a query in it, a provider
    the app does not know, so that a misspelling cannot mean "the default"), or two profiles that name different
    addresses for one provider, give a problem that names the file and the entry."""
    problems_, named = [], {}
    for path in _files(ws):
        data = _yaml(path, strict=True)
        if data is None or not _norm(division) or _norm(data.get("division")) != _norm(division):
            continue            # an unreadable file is the business of provider_rule()
        llm = data.get("llm")
        raw = llm.get("endpoints") if isinstance(llm, dict) else None
        if raw is None:
            continue
        if not isinstance(raw, dict):
            problems_.append(f"{path.name}: „llm.endpoints“ ist keine Zuordnung von Anbieter zu Adresse")
            continue
        for key, value in raw.items():
            provider = key.strip().casefold() if isinstance(key, str) else None
            if provider not in API_PROVIDERS:
                problems_.append(f"{path.name}: „llm.endpoints“ nennt den Anbieter {key!r}, der keinen Endpunkt hat "
                                 f"(möglich: {', '.join(API_PROVIDERS)})")
            elif _https_address(value) is None:
                problems_.append(f"{path.name}: „llm.endpoints.{key}“ ist keine https-Adresse ohne Benutzerangaben")
            else:
                named.setdefault(provider, []).append((path.name, value.strip()))
    for provider, found in named.items():
        if len({_same_address(a) for _, a in found}) > 1:
            problems_.append(f"{', '.join(sorted({n for n, _ in found}))}: „llm.endpoints.{provider}“ nennt verschiedene Adressen")
    if problems_:
        return EndpointRule({}, "Die Endpunkte der KI-Anbieter lassen sich aus den Fachbereichsprofilen nicht sicher bestimmen: "
                                + "; ".join(problems_) + ". Solange darf kein KI-Anbieter über das Netz verwendet werden. "
                                "Bitte die Datei korrigieren lassen.")
    return EndpointRule({provider: found[0][1] for provider, found in named.items()})


def provider_allowed(profile: Profile | None, provider_id: str) -> bool:
    """For one profile. The decision for a project is provider_rule(), which also sees broken and duplicate files."""
    allowed = _allowed(profile) if profile else None
    return allowed is None or provider_id.casefold() in allowed


@dataclass(frozen=True)
class ProviderRule:
    allowed: frozenset[str] | None = None    # None: every provider may be used
    problem: str = ""                        # set: the rule cannot be determined, so no AI task may run

    def permits(self, provider_id: str) -> bool:
        return not self.problem and (self.allowed is None or provider_id.casefold() in self.allowed)


def provider_rule(ws: Workspace, division: str) -> ProviderRule:
    """Which AI providers a project of this division may use.

    Fails closed, because the list exists for data protection: an unreadable profile file, or binding rules in the
    work folder that cannot be matched to the project's division, give a problem instead of "everything allowed".
    Several profiles for one division are combined strictly (binding if any is; allowed = what all of them allow).
    Unknown entries in a profile (typos in a key name) count like an unreadable file for its division, and for every
    division when the file names none; so do misnamed files such as fb72.yaml.txt.
    """
    everyone = [f"{n} (falsche Dateiendung, erwartet .yaml)" for n in _misnamed(ws)]   # problems that concern every division
    own: list[str] = []                                                                # problems in this division's profile
    profiles = []
    for path in _files(ws):
        data = _yaml(path, strict=True)
        if data is None:
            everyone.append(f"{path.name} (nicht lesbar)")
            continue
        unknown = _unknown_keys(data)
        theirs = _norm(data.get("division"))
        if unknown and not theirs:
            everyone.append(f"{path.name} ({'; '.join(unknown)})")      # we cannot tell whose profile this is
        elif unknown and theirs == _norm(division):
            own.append(f"{path.name} ({'; '.join(unknown)})")
        profiles.append(Profile(path, data))
    if everyone or own:
        return ProviderRule(problem="Ein Fachbereichsprofil lässt sich nicht sicher lesen: " + ", ".join(everyone + own)
                                    + ". Solange ist unklar, welche KI-Anbieter erlaubt sind. Bitte die Datei korrigieren lassen.")
    mine = [p for p in profiles if _norm(division) and _norm(p.data.get("division")) == _norm(division)]
    if not mine:
        if any(_binding(p) or _unknown_keys(p.data) for p in profiles):
            return ProviderRule(problem=f"Für den Fachbereich „{division}“ gibt es kein Profil, im Arbeitsordner gelten aber "
                                        "verbindliche Vorgaben für KI-Anbieter. Bitte die Schreibweise des Fachbereichs im "
                                        "Projekt prüfen.")
        return ProviderRule()
    lists = [a for a in (_allowed(p) for p in mine) if a is not None]
    if not lists:
        return ProviderRule()
    allowed = lists[0]
    for other in lists[1:]:
        allowed = allowed & other
    return ProviderRule(allowed=allowed)


def model_overrides(profile: Profile | None) -> dict:
    models = _part(profile, "llm").get("models")
    return {k: v for k, v in models.items() if isinstance(v, dict)} if isinstance(models, dict) else {}


def recommendations_md(profile: Profile | None) -> str:
    lines = []
    for r in _part(profile, "recommendations", list):
        if not isinstance(r, dict) or not r.get("key"):
            continue
        value = r.get("value")
        value = ", ".join(map(str, value)) if isinstance(value, list) else str("" if value is None else value)
        reason = f" Grund: {r['reason']}" if r.get("reason") else ""
        source = f" (aus Projekt {r['source']})" if r.get("source") else ""
        lines.append(f"- {r['key']}: {value}.{reason}{source}")
    glossary = [g for g in _part(profile, "glossary", list) if isinstance(g, dict) and g.get("de") and g.get("en")]
    if glossary:
        lines += ["", "Feste Übersetzungen des Fachbereichs:"] + [f"- {g['de']} = {g['en']}" for g in glossary]
    if lines:
        lines = ["Empfehlungen, keine Vorschriften. Weicht das Ergebnis ab, die Abweichung im Ergebnis begründen.", ""] + lines
    return "\n".join(lines)


def _division_projects(ws: Workspace, division: str, exclude: str | None) -> list[tuple[str, dict, State | None]]:
    if not _norm(division):
        return []
    out = []
    for name in ws.project_names():
        if name == exclude:
            continue
        try:
            cfg = _yaml(ws.project_dir(name) / "project.yaml")
            if cfg is None or _norm(cfg.get("division")) != _norm(division):
                continue
            try:
                state = State.load(ws.project_dir(name))
            except StateError:
                state = None        # a damaged project is no model for others
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            continue
        out.append((name, cfg, state))
    return out


def _precedent(ws: Workspace, name: str, cfg: dict, state: State | None, pin: list, hide: list) -> dict | None:
    if name in hide or state is None or state.gate("B") != "freigegeben":
        return None
    design = _json(ws.project_dir(name) / "design.json")
    if design is None:
        return None
    variants = design.get("variants") if isinstance(design.get("variants"), list) else []
    chosen = next((v for v in variants if isinstance(v, dict) and v.get("id") == design.get("variant")), None)
    if chosen is None:
        return None
    approved = state.data["gates"]["B"].get("variant")
    if approved is not None and approved != design.get("variant"):
        return None         # the design was changed after the approval
    return {"project": name, "title": str(cfg.get("title") or name), "variant": design.get("variant"),
            "name_de": str(chosen.get("name_de") or ""), "summary_de": str(chosen.get("summary_de") or ""),
            "shape": str(chosen.get("shape") or ""), "pinned": name in pin}


def precedents(ws: Workspace, division: str, profile: Profile | None = None, exclude: str | None = None) -> list[dict]:
    """Earlier projects of the division whose structure was approved (checkpoint B). Pinned ones first."""
    prefs = _part(profile, "precedents")
    pin = prefs.get("pin") if isinstance(prefs.get("pin"), list) else []
    hide = prefs.get("hide") if isinstance(prefs.get("hide"), list) else []
    found = []
    for name, cfg, state in _division_projects(ws, division, exclude):
        try:
            item = _precedent(ws, name, cfg, state, pin, hide)
        except (StateError, OSError, ValueError, TypeError, AttributeError, KeyError):
            continue        # a damaged project is skipped, it is nobody else's problem
        if item:
            found.append(item)
    return sorted(found, key=lambda x: (not x["pinned"], x["project"]))


def _blocks_of(ws: Workspace, name: str, state: State | None) -> dict[str, list[dict]] | None:
    spec = _json(ws.project_dir(name) / "spec.json")
    if spec is None:
        return None
    if state and state.data["steps"].get("7", {}).get("state") == "done":
        status = "geliefert"
    elif state and state.gate("D") in ("freigegeben", "veraltet"):
        status = "beantragt"
    else:
        status = "entwurf"
    out = {}
    for kind in ("object_types", "vocabularies"):
        items = spec.get(kind) if isinstance(spec.get(kind), list) else []
        out[kind] = [{"code": x["code"].strip(), "description": str(x.get("description") or ""), "project": name, "status": status}
                     for x in items if isinstance(x, dict) and isinstance(x.get("code"), str) and x["code"].strip()]
    return out


def building_blocks(ws: Workspace, division: str, exclude: str | None = None) -> dict:
    """Types and vocabularies the division already drafted, requested or received (from the projects' spec.json)."""
    blocks: dict[str, list[dict]] = {"object_types": [], "vocabularies": []}
    for name, _cfg, state in _division_projects(ws, division, exclude):
        try:
            found = _blocks_of(ws, name, state)
        except (StateError, OSError, ValueError, TypeError, AttributeError, KeyError):
            continue        # a damaged project is skipped, it is nobody else's problem
        for kind in blocks:
            blocks[kind] += (found or {}).get(kind, [])
    return blocks
