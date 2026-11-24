"""Checks for the result of an AI task. Each returns a list of problems in plain German (empty = fine).

The files are written by an AI and are untrusted: a validator never raises on what it finds in them, it reports.
The one exception is NotCheckable: the check itself cannot run (something is missing in the app's setup or in the
project), which no correction run of the AI can fix.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import yaml

from . import backend

Errors = list[str]
MAX_PROBLEMS = 20      # more lines than this flood the correction prompt and help nobody
MAX_CHARS = 300


class NotCheckable(RuntimeError):
    """The check cannot run for a reason the AI cannot fix (setup, a missing project file). Message for the person."""


@dataclass(frozen=True)
class RunDirs:
    pdir: Path   # the project
    work: Path   # work folder of the run
    out: Path    # candidate files


def _bounded(problems: Errors) -> Errors:
    out = [p if len(p) <= MAX_CHARS else p[:MAX_CHARS].rstrip() + " …" for p in problems]
    if len(out) > MAX_PROBLEMS:
        out = out[:MAX_PROBLEMS] + [f"… und {len(problems) - MAX_PROBLEMS} weitere Punkte"]
    return out


def _validator(fn):
    """Whatever goes wrong while reading bad content becomes one problem line; only NotCheckable passes through."""

    @functools.wraps(fn)
    def wrapper(d: RunDirs) -> Errors:
        try:
            return _bounded(fn(d))
        except NotCheckable:
            raise
        except Exception as e:  # noqa: BLE001 - untrusted content
            return [f"{fn.__name__}: Die Prüfung ist am Inhalt gescheitert ({type(e).__name__}: {str(e)[:200]})"]

    return wrapper


def _text(path: Path) -> tuple[str | None, Errors]:
    name = Path(path).name
    try:
        return Path(path).read_text(encoding="utf-8-sig"), []     # -sig: a byte order mark is not an error
    except FileNotFoundError:
        return None, [f"{name}: Datei fehlt"]
    except UnicodeDecodeError:
        return None, [f"{name}: nicht als UTF-8 gespeichert"]
    except OSError as e:
        return None, [f"{name}: nicht lesbar ({e})"]


def _json(path: Path) -> tuple[dict | None, Errors]:
    """A JSON object from a file. Anything else (missing, broken, a list at the top) is a problem line."""
    name = Path(path).name
    text, errors = _text(path)
    if errors:
        return None, errors
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return None, [f"{name}: kein gültiges JSON (Zeile {e.lineno}: {e.msg})"]
    if not isinstance(data, dict):
        return None, [f"{name}: ganz oben muss ein JSON-Objekt stehen"]
    return data, []


def _say(e: jsonschema.ValidationError) -> str:
    """A schema violation in one short German phrase (jsonschema's own messages print whole arrays)."""
    v, value = e.validator, e.validator_value
    if v == "required":
        return "Pflichtangabe fehlt: " + ", ".join(k for k in value if not isinstance(e.instance, dict) or k not in e.instance)
    if v == "type":
        return f"muss vom Typ {value} sein"
    if v in ("enum", "const"):
        return "erlaubt ist nur: " + (", ".join(map(str, value)) if isinstance(value, list) else str(value))
    if v == "maxItems":
        return f"höchstens {value} Einträge, es sind {len(e.instance)}"
    if v == "minItems":
        return f"mindestens {value} Einträge"
    if v == "minLength":
        return "darf nicht leer sein" if value == 1 else f"mindestens {value} Zeichen"
    if v == "pattern":
        return f"passt nicht zum Muster {value}"
    return str(e.message)[:200]


def _schema(path: Path, name: str) -> Errors:
    data, errors = _json(path)
    if errors:
        return errors
    sch = json.loads((backend.REPO / "schemas" / f"{name}.schema.json").read_text(encoding="utf-8"))
    found = sorted(jsonschema.Draft202012Validator(sch).iter_errors(data), key=lambda e: [str(x) for x in e.absolute_path])
    return [f"{Path(path).name}: {'/'.join(str(x) for x in e.absolute_path) or '(oben)'}: {_say(e)}" for e in found]


def _headings(path: Path, headings: tuple[str, ...]) -> Errors:
    text, errors = _text(path)
    if errors:
        return errors
    return [f"{Path(path).name}: Abschnitt „{h}“ fehlt" for h in headings
            if not re.search(rf"(?m)^#{{1,3}}\s*{re.escape(h)}\s*$", text)]


@_validator
def runde(d: RunDirs) -> Errors:
    return _schema(d.out / "runde.json", "runde")


@_validator
def requirements(d: RunDirs) -> Errors:
    return _schema(d.out / "requirements.json", "requirements")


@_validator
def findings(d: RunDirs) -> Errors:
    return _schema(d.out / "befunde.json", "befunde")


FILLED_ROW = r"(?m)^\|\s*\d{2}\s*\|\s*[^|\s]"      # a table row "| 01 | <something> |": the empty template row does not count


@_validator
def prd(d: RunDirs) -> Errors:
    text, errors = _text(d.out / "prd.md")
    ablauf, more = _text(d.out / "ablauf.md")
    errors = errors + more
    if text is not None:
        errors += [f"prd.md: Abschnitt {n} fehlt (Vorlage: in/vorlage/prd.md)" for n in range(1, 9)
                   if not re.search(rf"(?m)^##\s*{n}\.\s+\S", text)]
        errors += [f"prd.md: Platzhalter {p} ist noch nicht ersetzt" for p in ("<Titel>", "<Fachbereich>", "<Datum>") if p in text]
        if not re.search(FILLED_ROW, text):
            errors.append("prd.md: Abschnitt 3 braucht die Ablauftabelle mit mindestens einer ausgefüllten Zeile „| 01 | Schritt | …“")
    if ablauf is not None and not re.search(FILLED_ROW, ablauf):
        errors.append("ablauf.md: die Tabelle braucht mindestens eine ausgefüllte Zeile „| 01 | Schritt | …“")
    return errors


@_validator
def inventory_md(d: RunDirs) -> Errors:
    return _headings(d.out / "inventory.md", ("Stand", "Standard-Typen", "Altbestand", "Geräte", "Vergebene Codes"))


# --------------------------------------------------------------------------------------------
# checks that need the project

CLASSES = ("NUTZEN", "ERWEITERN", "NEU", "NACHZIEHEN", "GERÄT FEHLT", "ALTBESTAND")
REQUEST_CLASSES = ("ERWEITERN", "NEU", "NACHZIEHEN")          # these go to the Data Store team
ALIASES = {"REUSE": "NUTZEN", "EXTEND": "ERWEITERN", "CREATE": "NEU", "INSTANCE SYNC": "NACHZIEHEN", "SYNC": "NACHZIEHEN",
           "EQUIPMENT MISSING": "GERÄT FEHLT", "GERAET FEHLT": "GERÄT FEHLT", "LIVE-ONLY": "ALTBESTAND", "LIVE ONLY": "ALTBESTAND"}
OTHER_HEADINGS = ("ZUSAMMENFASSUNG", "SUMMARY")
OVERRIDES = ("prd", "design", "structure", "spec", "datamodel")   # path settings of projects from variant 2
HTML_TAGS = {"code", "br", "sub", "sup", "details", "summary", "b", "i", "em", "strong", "kbd"}
CODE = r"[A-Z0-9_$][A-Z0-9_.$]+"


def _cfg(d: RunDirs) -> dict:
    try:
        cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise NotCheckable(f"Die Einstellungen des Projekts (project.yaml) sind nicht lesbar: {e}") from e
    if not isinstance(cfg, dict):
        raise NotCheckable("Die Einstellungen des Projekts (project.yaml) sind beschädigt.")
    return cfg


def _project_json(d: RunDirs, key: str, default: str) -> dict:
    """A JSON file of the project itself (not a candidate). If it is unusable, no correction run can help."""
    data, errors = _json((d.pdir / str(_cfg(d).get(key, default))).resolve())
    if errors:
        raise NotCheckable(f"Im Projekt fehlt {default} oder die Datei ist nicht lesbar ({errors[0]}).")
    return data


def _scratch(d: RunDirs, files: tuple[str, ...]) -> tuple[Path, str]:
    """A tiny repo for tools that want one: the project's settings plus exactly the candidate files of the task.
    Nothing else from out/ is laid over the project, and path settings of variant-2 projects are dropped."""
    root, name = d.work / "check", d.pdir.name
    target = root / "projects" / name
    shutil.rmtree(root, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    cfg = {k: v for k, v in _cfg(d).items() if k not in OVERRIDES}
    (target / "project.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    for rel in files:
        if (d.out / rel).is_file():
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(d.out / rel, target / rel)
    return root, name


@_validator
def design(d: RunDirs) -> Errors:
    data, errors = _json(d.out / "design.json")
    _md, more = _text(d.out / "design.md")
    if errors or more:
        return errors + more
    for key in ("object_types", "vocabularies", "variants"):     # the tool assumes lists of objects here
        items = data.get(key, [])
        if not isinstance(items, list) or not all(isinstance(x, dict) for x in items):
            return [f"design.json: {key} muss eine Liste von Objekten sein"]
    root, name = _scratch(d, ("design.json",))
    return backend.check_project(root, name, ("design",), ("design",))[0]


@_validator
def structure(d: RunDirs) -> Errors:
    data, errors = _json(d.out / "structure.json")
    if errors:
        return errors
    root, name = _scratch(d, ("structure.json",))
    errors, _ = backend.check_project(root, name, ("structure",), ("structure",))
    if errors:
        return errors
    export = backend.load_project(d.pdir.parent.parent, d.pdir.name)["inventory"]    # of the project's instance
    if not export.is_file():
        return []
    inventory, problems = _json(export)
    if problems:
        raise NotCheckable(f"Der Export der Instanz ({export.name}) ist nicht lesbar. Bitte die Instanz neu lesen.")
    rep = backend.bridge.check(inventory, None, data)
    return [f"structure: {m['what']} ({m['kind']})" for m in rep["missing"] if m["who"] == "agent"]


def _heading(line: str) -> str | None:
    """Normalised text of a level 2 or 3 Markdown heading, else None. "## **NEU** (3)" and "### Create" give "NEU"."""
    m = re.match(r"^\s{0,3}#{2,3}(?!#)\s*(.*?)\s*#*\s*$", line)
    if not m:
        return None
    text = re.sub(r"[*_`]", "", m.group(1).replace(" ", " "))
    text = re.sub(r"^\d+[.)]\s*", "", text)                 # "3. NEU"
    text = re.split(r"[(:–—]| - ", text)[0]                 # "NEU (3)", "NEU: neue Typen"
    text = " ".join(text.split()).upper()
    return ALIASES.get(text, text)


def _gap_rows(text: str) -> tuple[dict[str, list[list[str]]], list[str]]:
    """Data rows (as cells) per class, and headings that are neither a class nor the summary.
    The first row of every table is its header; alignment rows are skipped."""
    rows: dict[str, list[list[str]]] = {c: [] for c in CLASSES}
    unknown: list[str] = []
    cur, in_table = None, False
    for line in text.splitlines():
        h = _heading(line)
        if h is not None:
            cur, in_table = (h if h in rows else None), False
            if cur is None and h not in OTHER_HEADINGS:
                unknown.append(h)
            continue
        if cur is None or re.match(r"^\s*\|[\s:|-]+\|?\s*$", line):
            continue
        if re.match(r"^\s*\|", line):
            if in_table:
                rows[cur].append([c.strip() for c in line.strip().strip("|").split("|")])
            in_table = True
        else:
            in_table = False
    return rows, unknown


def gap_classes(text: str) -> dict[str, int]:
    """Number of table rows per class."""
    return {c: len(r) for c, r in _gap_rows(text)[0].items()}


def needs_request(text: str) -> bool:
    """Does the Data Store team have to add or extend anything?

    Fails safe: a report the app cannot read with certainty (unknown headings, no table rows at all) never counts
    as "nothing to request".
    """
    rows, unknown = _gap_rows(text)
    if any(rows[c] for c in REQUEST_CLASSES):
        return True
    return bool(unknown) or not any(rows.values())


@_validator
def gap_report(d: RunDirs) -> Errors:
    text, errors = _text(d.out / "gap-report.md")
    if errors:
        return errors
    wanted = _project_json(d, "design", "design.json")
    rows, unknown = _gap_rows(text)
    errors = [f"gap-report.md: Überschrift „{h}“ ist keine Klasse. Erlaubt sind je einmal: {', '.join(CLASSES)}, "
              "dazu „Zusammenfassung“. Je Klasse genau eine Tabelle." for h in unknown]
    placed = {code for cells in (c for rs in rows.values() for c in rs) for code in re.findall(CODE, cells[0] if cells else "")}
    for kind in ("object_types", "vocabularies"):
        for item in wanted.get(kind) or []:
            code = item.get("code") if isinstance(item, dict) else None
            if code and code not in placed:
                errors.append(f"gap-report.md: {code} aus design.json steht in keiner Tabelle einer Klasse (erste Spalte)")
    for cls in ("NUTZEN", "ERWEITERN"):
        for cells in rows[cls]:
            cite = cells[2] if len(cells) > 2 else ""
            if not (re.search(r"\.py:\d+", cite) or "UNCONFIRMED" in cite.upper()):
                errors.append(f"gap-report.md: {cells[0]} ({cls}) braucht in der dritten Spalte einen Beleg datei.py:zeile oder UNCONFIRMED")
    if not any(_heading(line) in OTHER_HEADINGS for line in text.splitlines()):
        errors.append("gap-report.md: Abschnitt „Zusammenfassung“ fehlt")
    return errors


@_validator
def datamodel(d: RunDirs) -> Errors:
    spec, err = backend.export_spec(d.out / "datamodel")
    if spec is None:
        if "No module named 'bam_masterdata'" in err:
            raise NotCheckable("bam-masterdata ist auf diesem Rechner nicht eingerichtet; ohne es lassen sich neue Klassen "
                               "nicht prüfen. Bitte die App neu starten: sie richtet es beim Laden des Standards ein.")
        last = [line for line in err.strip().splitlines() if line.strip()][-1:] or ["ohne Meldung"]
        return [f"datamodel: Importtest gescheitert: {last[0]}"]
    res = backend.checker(d.out / "datamodel", d.work / "check")
    if res.get("ran") and res.get("errors"):
        return [f"datamodel: der checker meldet {res['errors']} Fehler (Protokoll: check/checker.log)"]
    return []


def _placeholders(text: str) -> list[str]:
    """Template placeholders like <Fachbereich> that are still there. HTML, code spans, comments, links do not count."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", "", text)
    found = re.findall(r"<([A-Za-zÄÖÜäöü][^<>\n]{0,40})>", text)
    return sorted({f"<{f}>" for f in found
                   if f != "Issue-Link" and "@" not in f and not f.lower().startswith(("http", "mailto"))
                   and f.split()[0].lower() not in HTML_TAGS})


@_validator
def request_texts(d: RunDirs) -> Errors:
    errors = []
    for rel in ("issue.md", "mail.txt"):
        text, problems = _text(d.out / "request" / rel)
        errors += problems or [f"{rel}: Platzhalter {p} ist noch nicht ersetzt" for p in _placeholders(text)]
    return errors


@_validator
def followup(d: RunDirs) -> Errors:
    reports = sorted((d.pdir / "reports").glob("check_*.json"))
    if not reports:
        raise NotCheckable("Es gibt noch keine Prüfung der Instanz (reports/check_*.json). Bitte zuerst die Lieferung prüfen.")
    rep, problems = _json(reports[-1])
    if problems:
        raise NotCheckable(f"Der Prüfbericht {reports[-1].name} ist nicht lesbar. Bitte die Lieferung erneut prüfen.")
    text, errors = _text(d.out / "request" / "nachfrage.md")
    if errors:
        return errors
    out = []
    for m in rep.get("missing") or []:
        if not isinstance(m, dict) or m.get("who") != "admin":
            continue
        what = re.sub(r"\s*\(.*\)\s*$", "", str(m.get("what", "")))      # drop "(used by S1-01)"
        absent = [c for c in (re.findall(CODE, what) or [what]) if c not in text]
        if absent:
            out.append(f"nachfrage.md: {', '.join(absent)} wird nicht genannt")
    return out
