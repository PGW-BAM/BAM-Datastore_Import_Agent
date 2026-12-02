"""Checks for the result of an AI task. Each returns a list of problems in plain German (empty = fine).

The files are written by an AI and are untrusted: a validator never raises on what it finds in them, it reports.
The one exception is NotCheckable: the check itself cannot run (something is missing in the app's setup or in the
project), which no correction run of the AI can fix.
"""

from __future__ import annotations

import ast
import functools
import io
import json
import os
import re
import shutil
import stat
import tokenize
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


def _headings(path: Path, headings: tuple[str | tuple[str, ...], ...]) -> Errors:
    """Each heading must be there; a tuple names the same section in German and English (either one counts)."""
    text, errors = _text(path)
    if errors:
        return errors
    missing = []
    for h in headings:
        names = (h,) if isinstance(h, str) else h
        if not any(re.search(rf"(?m)^#{{1,3}}\s*{re.escape(n)}\s*$", text) for n in names):
            missing.append(f"{Path(path).name}: Abschnitt „{' / '.join(names)}“ fehlt")
    return missing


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
        principles = re.search(r"(?ms)^##\s*2\.[^\n]*\n(.*?)(?=^##\s|\Z)", text)
        absent = [f"P{n}" for n in range(1, 9) if not principles or not re.search(rf"(?m)^\|\s*P{n}\s*\|", principles.group(1))]
        if absent:
            errors.append(f"prd.md: Abschnitt 2 braucht die Tabelle aus in/prinzipien.md; es fehlt {', '.join(absent)}")
    if ablauf is not None and not re.search(FILLED_ROW, ablauf):
        errors.append("ablauf.md: die Tabelle braucht mindestens eine ausgefüllte Zeile „| 01 | Schritt | …“")
    return errors


@_validator
def inventory_md(d: RunDirs) -> Errors:
    return _headings(d.out / "inventory.md", INVENTORY_HEADINGS)


# German or English (the language of the project, design 2026-11-30; prompts/_sprache_en.md names the English ones)
INVENTORY_HEADINGS = (("Stand", "Status"), ("Standard-Typen", "Standard types"), ("Altbestand", "Legacy"),
                      ("Geräte", "Instruments"), ("Vergebene Codes", "Assigned codes"))


# --------------------------------------------------------------------------------------------
# checks that need the project

CLASSES = ("NUTZEN", "ERWEITERN", "NEU", "NACHZIEHEN", "GERÄT FEHLT", "ALTBESTAND")
REQUEST_CLASSES = ("ERWEITERN", "NEU", "NACHZIEHEN")          # these go to the Data Store team
ALIASES = {"REUSE": "NUTZEN", "EXTEND": "ERWEITERN", "CREATE": "NEU", "INSTANCE SYNC": "NACHZIEHEN", "SYNC": "NACHZIEHEN",
           "EQUIPMENT MISSING": "GERÄT FEHLT", "GERAET FEHLT": "GERÄT FEHLT", "LIVE-ONLY": "ALTBESTAND", "LIVE ONLY": "ALTBESTAND"}
OTHER_HEADINGS = ("ZUSAMMENFASSUNG", "SUMMARY")
OVERRIDES = ("prd", "design", "structure", "spec", "datamodel")   # path settings of projects from variant 2
HTML_TAGS = {"code", "br", "sub", "sup", "details", "summary", "b", "i", "em", "strong", "kbd", "p", "img", "a", "ul", "ol", "li", "table", "tr", "td", "th", "div", "span", "hr"}
CODE = r"[A-Z0-9_$][A-Z0-9_.$]+"


def _cfg(d: RunDirs) -> dict:
    try:
        cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as e:
        raise NotCheckable(f"Die Einstellungen des Projekts (project.yaml) sind nicht lesbar: {e}") from e
    if not isinstance(cfg, dict):
        raise NotCheckable("Die Einstellungen des Projekts (project.yaml) sind beschädigt.")
    missing = [k for k in ("instance", "space", "project") if not cfg.get(k)]
    if missing:
        raise NotCheckable(f"In den Einstellungen des Projekts (project.yaml) fehlt: {', '.join(missing)}.")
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
    cfg = _cfg(d)
    layout = data.get("layout") if isinstance(data.get("layout"), dict) else {}
    space = f"/{cfg['space']}".upper()
    for label, want in (("layout.space", space), ("layout.project", f"{space}/{cfg['project']}".upper())):
        if str(layout.get(label.split(".")[1]) or "").upper() != want:     # a model took the space of the example
            errors.append(f"design.json: „{label}“ muss „{want}“ sein (aus project.yaml), dort steht "
                          f"„{layout.get(label.split('.')[1])}“. Bitte auch die Skizze in design.md anpassen.")
    if errors:
        return errors
    root, name = _scratch(d, ("design.json",))
    return backend.check_project(root, name, ("design",), ("design",))[0]


def _file_refs(node) -> list[str]:
    """Every string value in a JSON document that starts with @file:."""
    if isinstance(node, str):
        return [node] if node.startswith("@file:") else []
    if isinstance(node, dict):
        return [r for v in node.values() for r in _file_refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _file_refs(v)]
    return []


@_validator
def structure(d: RunDirs) -> Errors:
    data, errors = _json(d.out / "structure.json")
    if errors:
        return errors
    cfg = _cfg(d)
    project = data.get("project")
    for label, want, value in (("space", cfg["space"], data.get("space")),
                               ("project.code", cfg["project"], project.get("code") if isinstance(project, dict) else None)):
        if str(value).upper() != str(want).upper():      # the bridge upper-cases both anyway
            errors.append(f"structure: „{label}“ muss „{want}“ sein (nur der Code, ohne Schrägstrich), dort steht „{value}“")
    for ref in sorted(set(_file_refs(data))):
        name_ = ref[len("@file:"):]
        if not name_ or any(c in name_ for c in ("/", "\\", ":")) or ".." in name_:
            errors.append(f"structure: „{ref}“ ist kein Dateiname im Ergebnis (nur Dateien direkt unter out/)")
        elif not (d.out / name_).is_file():
            errors.append(f"structure: die Datei „{name_}“ aus einem @file:-Feld fehlt unter out/")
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


def _norm(text: str) -> str:
    """Heading text without markup, counts and remarks, upper case, English class names mapped to the German ones.
    "**NEU** (3)", "3. Neu: neue Typen" and "Create" all give "NEU"."""
    text = re.sub(r"[*_`#]", "", text.replace("\u00a0", " "))
    text = re.sub(r"^\s*\d+[.)]\s*", "", text)
    text = re.split(r"[(:–—]| - ", text)[0]
    text = " ".join(text.split()).upper()
    return ALIASES.get(text, text)


def _heading(line: str) -> tuple[int, str] | None:
    """(level, normalised text) of a Markdown heading line of any level, else None."""
    m = re.match(r"^\s{0,3}(#{1,6})(?!#)\s*(.*?)\s*$", line)
    return (len(m.group(1)), _norm(m.group(2))) if m else None


@dataclass
class _Gap:
    rows: dict[str, list[list[str]]]    # data rows (as cells) per class
    unknown: list[str]                  # level 2/3 headings that are neither a class nor the summary
    doubled: list[str]                  # classes with more than one table in a section


def _gap(text: str) -> _Gap:
    """Read a gap report. A section runs from a class heading to the next heading of ANY level; a line that consists
    only of a class name (bold or plain, e.g. a setext heading) also starts that class. The first row of a table is
    its header; alignment rows are skipped."""
    g = _Gap({c: [] for c in CLASSES}, [], [])
    cur, in_table, tables, deeper = None, False, 0, None     # deeper: unknown level 4+ heading, only an issue if a table follows
    for line in text.splitlines():
        is_row = bool(re.match(r"^\s*\|", line))
        h = _heading(line)
        name = h[1] if h else (None if is_row else (_norm(line) if _norm(line) in g.rows else None))
        if name is not None:
            cur, in_table, tables = (name if name in g.rows else None), False, 0
            deeper = name if cur is None and h and h[0] >= 4 and name not in OTHER_HEADINGS else None
            if cur is None and h and h[0] in (2, 3) and name not in OTHER_HEADINGS:
                g.unknown.append(name)
            continue
        if cur is None and deeper and is_row:
            g.unknown.append(deeper)
            deeper = None
        if cur is None or re.match(r"^\s*\|[\s:|-]+\|?\s*$", line):
            continue
        if is_row:
            if in_table:
                g.rows[cur].append([c.strip() for c in line.strip().strip("|").split("|")])
            else:
                tables += 1
                if tables == 2:
                    g.doubled.append(cur)
            in_table = True
        else:
            in_table = False
    return g


def gap_classes(text: str) -> dict[str, int]:
    """Number of table rows per class."""
    return {c: len(r) for c, r in _gap(text).rows.items()}


def needs_request(text: str) -> bool:
    """Does the Data Store team have to add or extend anything?

    Fails safe: a report the app cannot read with certainty (unknown headings, a second table under one class,
    no table rows at all) never counts as "nothing to request".
    """
    g = _gap(text)
    if any(g.rows[c] for c in REQUEST_CLASSES):
        return True
    return bool(g.unknown or g.doubled) or not any(g.rows.values())


@_validator
def gap_report(d: RunDirs) -> Errors:
    text, errors = _text(d.out / "gap-report.md")
    if errors:
        return errors
    wanted = _project_json(d, "design", "design.json")
    g = _gap(text)
    errors = [f"gap-report.md: Überschrift „{h}“ ist keine Klasse. Erlaubt sind je einmal: {', '.join(CLASSES)}, "
              "dazu „Zusammenfassung“. Je Klasse genau eine Tabelle." for h in g.unknown]
    errors += [f"gap-report.md: unter „{c}“ stehen mehrere Tabellen. Je Klasse genau eine Tabelle; beginnt darunter eine "
               "andere Klasse, braucht sie eine eigene Überschrift „## KLASSE“." for c in g.doubled]
    placed = {code for cells in (c for rs in g.rows.values() for c in rs) for code in re.findall(CODE, cells[0] if cells else "")}
    for kind in ("object_types", "vocabularies"):
        for item in wanted.get(kind) or []:
            code = item.get("code") if isinstance(item, dict) else None
            if code and code not in placed:
                errors.append(f"gap-report.md: {code} aus design.json steht in keiner Tabelle einer Klasse (erste Spalte)")
    for cls in ("NUTZEN", "ERWEITERN"):
        for cells in g.rows[cls]:
            cite = cells[2] if len(cells) > 2 else ""
            if not (re.search(r"\.py:\d+", cite) or "UNCONFIRMED" in cite.upper()):
                errors.append(f"gap-report.md: {cells[0]} ({cls}) braucht in der dritten Spalte einen Beleg datei.py:zeile oder UNCONFIRMED")
    if not any((h := _heading(line)) and h[1] in OTHER_HEADINGS for line in text.splitlines()):
        errors.append("gap-report.md: Abschnitt „Zusammenfassung“ fehlt")
    return errors


DEFINITIONS = "bam_masterdata.metadata.definitions"
BASE_MODULES = ("bam_masterdata.datamodel.", "bam_masterdata.metadata.entities")
ALLOWED_DEFINITIONS = frozenset({"ObjectTypeDef", "PropertyTypeAssignment", "VocabularyTypeDef", "VocabularyTerm"})
MAX_MODULE_BYTES = 512 * 1024


def _literal(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(_literal(e) for e in node.elts)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return isinstance(node.operand, ast.Constant)
    return False


def declarative(path: Path) -> Errors:
    """Is a generated module nothing but imports from bam_masterdata and classes of definitions?

    The app loads these modules to test them. This check comes first, so that loading cannot run anything of the
    provider's: no functions, no calls other than the definition classes, no expressions, no other imports."""
    try:
        raw = Path(path).read_bytes()      # the importer reads bytes and obeys a coding line: judge exactly that
    except OSError as e:
        return [f"{path.name}: nicht lesbar ({e})"]
    if len(raw) > MAX_MODULE_BYTES:
        return [f"{path.name}: Datei ist zu groß ({len(raw)} Bytes; erlaubt sind höchstens 512 KB)"]
    try:
        encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
    except (SyntaxError, LookupError) as e:
        return [f"{path.name}: Die Kodierungszeile ist ungültig ({e})"]
    if encoding not in ("utf-8", "utf-8-sig"):
        return [f"{path.name}: Die Datei erklärt die Kodierung „{encoding}“. Erlaubt ist nur UTF-8 ohne Kodierungszeile."]
    try:
        tree = ast.parse(raw)              # bytes: the compiler decodes them like the importer
    except SyntaxError as e:
        return [f"{path.name}: kein gültiges Python (Zeile {e.lineno}: {e.msg})"]
    except ValueError as e:                # null bytes
        return [f"{path.name}: kein gültiges Python ({e})"]
    defs: set[str] = set()
    bases: set[str] = set()
    out: Errors = []

    def bad(node: ast.AST, what: str) -> None:
        out.append(f"{path.name} Zeile {node.lineno}: {what}. Erlaubt sind nur Importe aus bam_masterdata und Klassen "
                   "mit Feld-Definitionen.")

    def docstring(node: ast.AST) -> bool:
        return isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)

    for node in tree.body:
        if docstring(node):
            continue
        if isinstance(node, ast.ImportFrom):
            module, names = node.module or "", {a.name for a in node.names}
            if any(a.asname is not None for a in node.names):
                bad(node, "Import mit „as“")
            elif node.level == 0 and module == DEFINITIONS and names <= ALLOWED_DEFINITIONS:
                defs |= names
            elif node.level == 0 and module.startswith(BASE_MODULES) and "*" not in names:
                bases |= names
            else:
                bad(node, f"Import aus „{module or '.'}“ ({', '.join(sorted(names))})")
        elif isinstance(node, ast.ClassDef):
            if node.name in ALLOWED_DEFINITIONS:
                bad(node, f"Klasse {node.name}: Der Name ist einer Definition vorbehalten")
            if node.decorator_list or node.keywords or not all(isinstance(b, ast.Name) and b.id in bases for b in node.bases):
                bad(node, f"Klasse {node.name}: Die Basisklasse ist nicht aus bam_masterdata importiert")
            for item in node.body:
                if docstring(item) or isinstance(item, ast.Pass):
                    continue
                call = item.value if isinstance(item, ast.Assign) and isinstance(item.value, ast.Call) else None
                scripts = [k.arg for k in call.keywords if k.arg and "script" in k.arg.lower().replace("description", "")] if call else []
                if scripts:      # such a value would run as server-side script on the instance
                    bad(item, f"Klasse {node.name}: Das Feld „{scripts[0]}“ ist nicht erlaubt (Skripte legt nur das "
                              "Data-Store-Team an)")
                    continue
                ok = (isinstance(item, ast.Assign) and len(item.targets) == 1 and isinstance(item.targets[0], ast.Name)
                      and not item.targets[0].id.startswith("__")
                      and isinstance(item.value, ast.Call) and isinstance(item.value.func, ast.Name)
                      and item.value.func.id in defs and all(_literal(a) for a in item.value.args)
                      and all(k.arg is not None and _literal(k.value) for k in item.value.keywords))
                if not ok:
                    bad(item, f"Klasse {node.name}: Anweisung, die keine Feld-Definition ist")
            bases.add(node.name)
        else:
            bad(node, f"{type(node).__name__} auf Modulebene")
    return out


def _extend_shape(path: Path) -> Errors:
    """extend.json as tools/build_request.py reads it: a list of {vocabulary, terms: [{code, label, ...}]}."""
    text, errors = _text(path)
    if errors:
        return errors
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return [f"extend.json: kein gültiges JSON (Zeile {e.lineno}: {e.msg})"]
    if not isinstance(data, list):
        return ["extend.json: ganz oben muss eine Liste stehen"]

    def filled(value) -> bool:
        return isinstance(value, str) and bool(value.strip())

    out: Errors = []
    for i, entry in enumerate(data, 1):
        if not isinstance(entry, dict):
            out.append(f"extend.json: Eintrag {i} muss ein Objekt sein")
            continue
        if not filled(entry.get("vocabulary")):
            out.append(f"extend.json: Eintrag {i}: „vocabulary“ fehlt oder ist leer")
        terms = entry.get("terms")
        if not isinstance(terms, list) or not terms:
            out.append(f"extend.json: Eintrag {i}: „terms“ fehlt oder ist leer")
            continue
        for j, term in enumerate(terms, 1):
            if not isinstance(term, dict) or not filled(term.get("code")) or not filled(term.get("label")):
                out.append(f"extend.json: Eintrag {i}, Begriff {j}: „code“ und „label“ müssen Text sein")
    return out


def _is_link(path) -> bool:
    """A symbolic link, a Windows junction or any other reparse point (also on Python versions without isjunction)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


def declarative_folder(folder: Path) -> Errors:
    """`declarative` for every *.py below a folder (links are never followed) and the shape of its extend.json.
    Takes a plain path: it serves candidate results as well as the datamodel folder of a project."""
    folder = Path(folder)
    errors: Errors = []

    def link(path: Path) -> None:      # the tools of bam_masterdata follow links when they list *.py: they are errors
        rel = path.relative_to(folder).as_posix() if path != folder else folder.name
        errors.append(f"{rel}: Verknüpfungen sind im Ordner datamodel nicht erlaubt")

    if _is_link(folder):
        link(folder)
        return errors
    found: list[Path] = []
    for here, dirs, files in os.walk(folder, followlinks=False):
        for x in sorted(dirs):
            if _is_link(os.path.join(here, x)):
                link(Path(here) / x)
        dirs[:] = sorted(x for x in dirs if not _is_link(os.path.join(here, x)))
        for f in sorted(files):
            if _is_link(os.path.join(here, f)):
                if f.endswith(".py") or Path(here) == folder and f == "extend.json":
                    link(Path(here) / f)
            elif f.endswith(".py"):
                found.append(Path(here) / f)
    for path in sorted(found):
        errors += declarative(path)
    extend = folder / "extend.json"
    if extend.is_file() and not _is_link(extend):
        errors += _extend_shape(extend)
    return errors


@_validator
def datamodel(d: RunDirs) -> Errors:
    errors = declarative_folder(d.out / "datamodel")
    if errors:
        return errors
    spec, err = backend.export_spec(d.out / "datamodel")
    if spec is None:
        missing = re.search(r"No module named '([^']+)'", err)
        if missing and not missing.group(1).startswith("bam_masterdata."):
            package = missing.group(1)
            setup = "bam-masterdata" if package.split(".")[0] == "bam_masterdata" else package
            raise NotCheckable(f"Auf diesem Rechner fehlt das Python-Paket „{package}“, das für die Prüfung neuer "
                               f"Klassen gebraucht wird. Bitte einmalig einrichten: python -m pip install {setup}")
        last = [line for line in err.strip().splitlines() if line.strip()][-1:] or ["ohne Meldung"]
        if re.match(r"(\w+\.)*(ImportError|ModuleNotFoundError)\b", last[0]):
            frames = re.findall(r'File "([^"]+)", line', err)
            try:
                inside = bool(frames) and (d.out / "datamodel").resolve() in Path(frames[-1]).resolve().parents
            except (OSError, ValueError):
                inside = True
            if frames and not inside:
                raise NotCheckable(f"Die Prüfung neuer Klassen ist an bam-masterdata selbst gescheitert, nicht an den neuen Klassen "
                                   f"({last[0]}). Vermutlich braucht der aktuelle Stand von bam-masterdata ein Paket oder eine "
                                   "neuere Fassung davon. Bitte aktualisieren: python -m pip install --upgrade bam-masterdata. "
                                   "Hilft das nicht, kann der Fachbereich im Profil einen veröffentlichten Stand festlegen "
                                   "(standard.ref).")
        return [f"datamodel: Importtest gescheitert: {last[0]}"]
    res = backend.checker(d.out / "datamodel", d.work / "check")
    if not res.get("ran"):
        raise NotCheckable(f"Der checker von bam-masterdata lief nicht ({res.get('reason') or 'ohne Angabe'}). Ohne ihn lassen sich "
                           "neue Klassen nicht prüfen. Bitte einmalig einrichten oder aktualisieren: "
                           "python -m pip install --upgrade bam-masterdata")
    if res.get("ran") and res.get("errors"):
        return [f"datamodel: der checker meldet {res['errors']} Fehler (Protokoll: check/checker.log)"]
    return []


def _placeholders(text: str, keep: tuple[str, ...] = ("Issue-Link",)) -> list[str]:
    """Template placeholders like <Fachbereich> that are still there. HTML, code spans, comments, links do not count."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", "", text)
    found = re.findall(r"<([A-Za-zÄÖÜäöü][^<>\n]{0,40})>", text)
    return sorted({f"<{f}>" for f in found
                   if f not in keep and "@" not in f and not f.lower().startswith(("http", "mailto"))
                   and f.split()[0].lower().strip("/") not in HTML_TAGS})


@_validator
def request_texts(d: RunDirs) -> Errors:
    errors = []
    for rel in ("issue.md", "mail.txt"):
        text, problems = _text(d.out / "request" / rel)
        errors += problems or [f"{rel}: Platzhalter {p} ist noch nicht ersetzt" for p in _placeholders(text, keep=("Issue-Link", "Name"))]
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
        absent = [c for c in (re.findall(r"[A-Z0-9_$][A-Z0-9_.$]*", what) or [what]) if c not in text]
        if absent:
            out.append(f"nachfrage.md: {', '.join(absent)} wird nicht genannt")
    return out
