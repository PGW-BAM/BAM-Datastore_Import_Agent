"""The export of the instance, compared with the standard by the app: what can be counted is counted here, not by a model.

A model that had to find its way through the export (800 KB) and the catalog (2.4 MB) used up its rounds searching and
wrote nothing. It now gets this overview and only judges what matters for the project (inventory.md)."""

from __future__ import annotations

KINDS = {"ObjectType": ("Objekttyp", "objectTypes"), "CollectionType": ("Collection-Typ", "collectionTypes"),
         "DatasetType": ("Datensatz-Typ", "datasetTypes"), "VocabularyType": ("Vokabular", "vocabularies")}
SHOWN_MISSING = 6


def _cell(text, limit: int = 70) -> str:
    text = " ".join(str(text or "").split()).replace("|", "/")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _fields(entry: dict, kind: str) -> set[str]:
    """Codes of the fields of a type of the standard (with the inherited ones), or the terms of a vocabulary."""
    if kind == "VocabularyType":
        return {t["code"] for t in entry.get("terms") or [] if isinstance(t, dict) and t.get("code")}
    return {p["code"] for p in (entry.get("properties") or []) + (entry.get("inherited_properties") or [])
            if isinstance(p, dict) and p.get("code")}


def _live_fields(entry: dict, kind: str) -> set[str]:
    if kind == "VocabularyType":
        return {str(t) for t in entry.get("terms") or []}
    return {p["code"] for p in entry.get("properties") or [] if isinstance(p, dict) and p.get("code")}


def missing_projects(inv: dict) -> list[str]:
    """The projects that were to be read but do not exist on the instance (openBIS answers them with nothing)."""
    there = {str(p).upper() for p in inv.get("projects") or []}
    return [p for p in inv.get("read_projects") or [] if str(p).upper() not in there]


def similar_projects(path: str, inv: dict, n: int = 3) -> list[str]:
    import difflib
    names = [str(p) for p in inv.get("projects") or []]
    by_upper = {p.upper(): p for p in names}
    return [by_upper[m] for m in difflib.get_close_matches(path.upper(), list(by_upper), n=n, cutoff=0.6)]


def digest(inv: dict, catalog: dict, own: str) -> str:
    """inventar_kurz.md: Stand, every type of the standard with its state on the instance, the types only the instance
    has, the objects read (devices) and the codes in the own project. own: "/SPACE/PROJECT"."""
    own = own.upper().rstrip("/")
    server = inv.get("server") or {}
    lines = ["# Ist-Stand der Instanz, von der App ausgerechnet", "",
             "## Stand", "",
             f"- Instanz: {inv.get('instance', '')}",
             f"- Export vom: {inv.get('collected', '')}",
             f"- openBIS-Version: {server.get('openbis-version', 'unbekannt')}",
             f"- Gelesene Projekte: {', '.join(inv.get('read_projects') or []) or 'keine'}"]
    gone = missing_projects(inv)
    if gone:
        lines.append(f"- Auf der Instanz nicht vorhanden (noch nicht angelegt oder falsch geschrieben): {', '.join(gone)}")
    live = {kind: {str(e.get("code", "")).upper(): e for e in inv.get(key) or [] if isinstance(e, dict)}
            for kind, (_, key) in KINDS.items()}
    lines += ["", "## Typen des Standards auf der Instanz", "",
              "„veraltet“: auf der Instanz fehlen Felder (bei Vokabularen: Begriffe), die der Standard hat.", "",
              "| Code | Art | Stand | Felder Standard/Instanz | fehlende Felder | Beschreibung |", "|---|---|---|---|---|---|"]
    known: dict[str, set[str]] = {kind: set() for kind in KINDS}
    for t in sorted(catalog.get("types") or [], key=lambda x: (x.get("root", ""), x.get("code", ""))):
        kind = t.get("root")
        if kind not in KINDS or not t.get("code"):
            continue
        code = str(t["code"]).upper()
        known[kind].add(code)
        want, there = _fields(t, kind), live[kind].get(code)
        if there is None:
            state, counts, missing = "fehlt", f"{len(want)}/–", ""
        else:
            have = _live_fields(there, kind)
            gap = sorted(want - have)
            state = "veraltet" if gap else "vorhanden"
            counts = f"{len(want)}/{len(have)}"
            missing = ", ".join(gap[:SHOWN_MISSING]) + (f" (+{len(gap) - SHOWN_MISSING})" if len(gap) > SHOWN_MISSING else "")
        desc = (t.get("defs") or {}).get("description", "")
        lines.append(f"| `{code}` | {KINDS[kind][0]} | {state} | {counts} | {_cell(missing, 120)} | {_cell(desc)} |")
    lines += ["", "## Nur auf der Instanz (nicht im Standard)", "", "| Code | Art | Beschreibung |", "|---|---|---|"]
    for kind, (label, _) in KINDS.items():
        for code in sorted(set(live[kind]) - known[kind]):
            if not code.startswith("$"):
                lines.append(f"| `{code}` | {label} | {_cell(live[kind][code].get('description'))} |")
    objects = [o for o in inv.get("objects") or [] if isinstance(o, dict)]
    mine = [o for o in objects if str(o.get("identifier", "")).upper().startswith(own + "/")]
    lines += ["", "## Objekte der gelesenen Inventar-Projekte (Geräte, Materialien)", ""]
    others = [o for o in objects if o not in mine]
    if others:
        lines += ["| Identifier | Typ | Name |", "|---|---|---|"]
        lines += [f"| `{o.get('identifier', '')}` | `{o.get('type', '')}` | {_cell(o.get('name'))} |" for o in others]
    else:
        lines.append("Keine. Entweder sind die Inventar-Projekte leer, oder es wurden keine gelesen.")
    collections = [c for c in inv.get("collections") or [] if str(c.get("identifier", "")).upper().startswith(own + "/")]
    lines += ["", f"## Im eigenen Projekt {own} schon vergeben", ""]
    if collections or mine:
        lines += [f"- Collection `{c['identifier']}` ({c.get('type', '')})" for c in collections]
        lines += [f"- Objekt `{o['identifier']}` ({o.get('type', '')})" for o in mine]
    else:
        lines.append("Nichts: Das Projekt ist leer oder noch nicht angelegt.")
    return "\n".join(lines) + "\n"
