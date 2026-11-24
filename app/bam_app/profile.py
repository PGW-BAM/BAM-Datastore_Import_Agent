"""Division profile (profiles/<fb>.yaml): recommendations, earlier projects, building blocks. Read only here.

Profiles are edited by hand by the division's data steward, and projects by many people: nothing here trusts a file.
A broken profile or project is skipped (problems() names broken profiles); it never breaks someone else's project.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from .state import State, StateError
from .workspace import Workspace


@dataclass
class Profile:
    path: Path
    data: dict


def _norm(division) -> str:
    return "".join(str(division or "").casefold().split())


def _yaml(path: Path) -> dict | None:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    return data if isinstance(data, dict) else None


def _json(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _files(ws: Workspace) -> list[Path]:
    return sorted(ws.profiles_dir.glob("*.yaml")) if ws.profiles_dir.is_dir() else []


def _part(profile: Profile | None, key: str, kind: type = dict):
    """A section of the profile in the expected shape, else an empty one."""
    value = profile.data.get(key) if profile else None
    return value if isinstance(value, kind) else kind()


def problems(ws: Workspace) -> list[str]:
    """Profile files that cannot be used, for the person who maintains them."""
    out = []
    for path in _files(ws):
        data = _yaml(path)
        if data is None:
            out.append(f"{path.name}: nicht lesbar (kein gültiges YAML oder kein Objekt)")
        elif not _norm(data.get("division")):
            out.append(f"{path.name}: „division“ fehlt")
    return out


def for_division(ws: Workspace, division: str) -> Profile | None:
    if not _norm(division):
        return None
    for path in _files(ws):
        data = _yaml(path)
        if data is not None and _norm(data.get("division")) == _norm(division):
            return Profile(path, data)
    return None


def provider_allowed(profile: Profile | None, provider_id: str) -> bool:
    """Everything is allowed unless the profile makes its list binding. A binding list that cannot be read allows
    nothing: the list exists for data protection, so a mistake in it must not open the door."""
    llm = _part(profile, "llm")
    if llm.get("binding") is not True:
        return True
    allowed = llm.get("allowed")
    return isinstance(allowed, list) and provider_id in allowed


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
        cfg = _yaml(ws.project_dir(name) / "project.yaml")
        if cfg is None or _norm(cfg.get("division")) != _norm(division):
            continue
        try:
            state = State.load(ws.project_dir(name))
        except StateError:
            state = None        # a damaged project is no model for others
        out.append((name, cfg, state))
    return out


def precedents(ws: Workspace, division: str, profile: Profile | None = None, exclude: str | None = None) -> list[dict]:
    """Earlier projects of the division whose structure was approved (checkpoint B). Pinned ones first."""
    prefs = _part(profile, "precedents")
    pin = prefs.get("pin") if isinstance(prefs.get("pin"), list) else []
    hide = prefs.get("hide") if isinstance(prefs.get("hide"), list) else []
    found = []
    for name, cfg, state in _division_projects(ws, division, exclude):
        if name in hide or state is None or state.gate("B") != "freigegeben":
            continue
        design = _json(ws.project_dir(name) / "design.json")
        if design is None:
            continue
        variants = design.get("variants") if isinstance(design.get("variants"), list) else []
        chosen = next((v for v in variants if isinstance(v, dict) and v.get("id") == design.get("variant")), {})
        found.append({"project": name, "title": str(cfg.get("title") or name), "variant": design.get("variant"),
                      "name_de": str(chosen.get("name_de") or ""), "summary_de": str(chosen.get("summary_de") or ""),
                      "shape": str(chosen.get("shape") or ""), "pinned": name in pin})
    return sorted(found, key=lambda x: (not x["pinned"], x["project"]))


def building_blocks(ws: Workspace, division: str, exclude: str | None = None) -> dict:
    """Types and vocabularies the division already drafted, requested or received (from the projects' spec.json)."""
    blocks: dict[str, list[dict]] = {"object_types": [], "vocabularies": []}
    for name, _cfg, state in _division_projects(ws, division, exclude):
        spec = _json(ws.project_dir(name) / "spec.json")
        if spec is None:
            continue
        if state and state.data["steps"].get("7", {}).get("state") == "done":
            status = "geliefert"
        elif state and state.gate("D") in ("freigegeben", "veraltet"):
            status = "beantragt"
        else:
            status = "entwurf"
        for kind in blocks:
            items = spec.get(kind) if isinstance(spec.get(kind), list) else []
            blocks[kind] += [{"code": x["code"], "description": str(x.get("description") or ""), "project": name, "status": status}
                             for x in items if isinstance(x, dict) and x.get("code")]
    return blocks
