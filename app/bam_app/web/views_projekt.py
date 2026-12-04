"""The projects: a new one (/neues-projekt), the project page with every stop of a run (/projekt/<name>), the review page
for its frame (stored in review_docs and served at the open path /r/<token>, never under the session prefix) and the
live notices (/projekt/<name>/ereignisse, Server-Sent Events).

The server runs no step itself: "Weiterarbeiten" starts the worker of the project (app.state.runs, runs.Runs), the page
shows the worker's snapshot (RunView) and every answer goes through Runs.answer with the seq of the message the person
was shown. A project name from the address is used only when the work folder has that project (else 404), before any
path is built. Everything a stop, a say or an event carries is text written by a program or a model: it is turned into
plain strings here and escaped by the templates; nothing of it becomes markup, an address of the app or a header.

Secrets (an openBIS token or password) exist only in the POST body on its way to Runs.answer: never in a flash
message, a redirect, a template context or the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import queue
import re
import time
import zlib
from datetime import datetime
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException, Request
from starlette.responses import StreamingResponse

from .. import i18n
from .. import profile as profiles
from .. import settings
from ..providers import registry
from ..providers.base import is_link
from ..state import ROWS, State, StateError
from ..workspace import NAME_RE, Locked, Workspace, code_error
from . import flash
from .pages import redirect, render, url
from .security import form, sandboxed_document
from .texts import TEXTS, t

router = APIRouter()
MAX_PAGE = 5 * 1024 * 1024           # bytes of an embedded review page that are served
MAX_LAUF = 64 * 1024                 # bytes of a lauf.json that are read
KEEPALIVE = 15.0                     # seconds between two comment lines of the event stream
POLL = 0.25                          # seconds between two looks at the notices of the run
MIN_GAP = 1.0                        # seconds between two events (many changes at once become one)
EVENTS_SHOWN = 8
REASON_LIMIT = 2_000
ANSWERABLE = ("fragen", "freigabe", "vorprojekt", "openbis", "senden")
SHY = "\N{SOFT HYPHEN}"
FILES = ("interview.md", "ablauf.md", "prd.md", "requirements.json", "design.json", "gap-report.md", "spec.json",
         "request/issue.md", "delivery_check.md", "structure.json")
NEW_FIELDS = ("kurzname", "titel", "titel_en", "fachbereich", "instanz", "space", "projektcode")
REQUIRED = ("kurzname", "titel", "titel_en", "fachbereich", "instanz", "space", "projektcode")


# --- reading the work folder, never trusting it -----------------------------------------------------------------------

def _str(value) -> str:
    return value if isinstance(value, str) else ("" if value is None or isinstance(value, (dict, list)) else str(value))


def workspace_of(request: Request) -> Workspace | None:
    folder = request.app.state.config.workspace
    return Workspace(Path(folder)) if folder is not None else None


def project_or_404(request: Request, name: str) -> Workspace:
    """The work folder, when it has this project; else 404. Called before anything else uses the name."""
    ws = workspace_of(request)
    try:
        known = ws is not None and isinstance(name, str) and name in ws.project_names()
    except OSError:
        known = False
    if not known:
        raise HTTPException(404)
    i18n.set_current(i18n.project_language(ws, name))      # the pages of a project speak its language (bam_app.i18n)
    return ws


def runs_of(app):
    """The worker management of the current work folder (created on first use if it is missing)."""
    runs = getattr(app.state, "runs", None)
    if runs is None and app.state.config.workspace is not None:
        runs = app.state.runs = app.state.make_runs(app.state.config.workspace)
    return runs


def view_of(app, name: str):
    runs = runs_of(app)
    if runs is None:
        return None
    try:
        return runs.view(name)
    except Exception:  # noqa: BLE001 - no view is better than no page
        return None


def read_cfg(ws: Workspace, name: str) -> dict:
    """project.yaml as plain strings (title, division, ...); {} when it cannot be read."""
    try:
        data = yaml.safe_load((ws.project_dir(name) / "project.yaml").read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict):
        return {}
    out = {k: _str(data.get(k)).strip() for k in ("title", "title_en", "division", "instance", "space", "project")}
    inventory = data.get("inventory_projects")
    out["inventory"] = [_str(x) for x in inventory] if isinstance(inventory, list) else []
    return out


def load_state(ws: Workspace, name: str) -> tuple[State | None, str]:
    try:
        return State.load(ws.project_dir(name)), ""
    except StateError as e:
        return None, str(e)
    except Exception:  # noqa: BLE001
        return None, t("projekt.state_unreadable")


def _label(key: str) -> str:
    return t(key).replace(SHY, "")


def gate_state(state: State, gate: str) -> str:
    """The step bar's state of a checkpoint: frei (approved or not needed), offen (waiting for the person), wartend."""
    try:
        status = state.gate(gate)
    except Exception:  # noqa: BLE001 - a file that cannot be hashed: the checkpoint is not shown as approved
        return "wartend"
    if status in ("freigegeben", "entfällt"):
        return "frei"
    if status == "veraltet":
        return "offen"
    shown = state.data.get("shown")
    if gate == "D":
        try:
            return "offen" if state.gate("C") == "freigegeben" else "wartend"
        except Exception:  # noqa: BLE001
            return "wartend"
    return "offen" if isinstance(shown, dict) and gate in shown else "wartend"


def _closed(state: State, n: int) -> bool:
    entry = state.data.get("steps", {}).get(str(n))
    return isinstance(entry, dict) and entry.get("state") in ("done", "skipped")


LOOK_GATES = ("A", "B", "C", "E")      # steps.CHANGEABLE: the checkpoints with a review page that can be looked at again
LOOK_SEQ = -1                          # the seq of a look-back page in the review store (views_rueckblick)


def step_items(state: State | None, open_gate: str | None = None, link=None) -> list[dict]:
    """The 8 steps and 5 checkpoints for ui.schritte. link(gate): the address of the look back at an approved checkpoint."""
    items = []
    current = state.step if state is not None else 1
    finished = state is not None and state.finished
    for row in ROWS:
        if isinstance(row, int):
            if state is not None and _closed(state, row):
                st = "fertig"
            elif row == current and not finished:
                st = "aktuell"
            else:
                st = "wartend"
            items.append({"mark": str(row), "label": t(f"muster.wf{row}"), "state": st})
        else:
            st = gate_state(state, row) if state is not None else "wartend"
            if open_gate == row:
                st = "offen"
            item = {"mark": row, "label": t(f"muster.cp{row}"), "state": st, "checkpoint": True}
            if link is not None and row in LOOK_GATES and open_gate != row and _approved(state, row):
                item["href"] = link(row)
            items.append(item)
    return items


def _approved(state: State | None, gate: str) -> bool:
    try:
        return state is not None and state.gate(gate) == "freigegeben"
    except Exception:  # noqa: BLE001 - a file that cannot be hashed: no look back offered
        return False


def first_open_gate(state: State | None) -> str | None:
    if state is None:
        return None
    return next((g for g in ("A", "B", "C", "D", "E") if gate_state(state, g) == "offen"), None)


def where(state: State | None) -> str:
    if state is None:
        return t("projekt.where_new")
    if state.finished:
        return t("projekt.where_done")
    return t("projekt.where", n=state.step, name=_label(f"muster.wf{state.step}"))


def _since(value) -> str:
    return _str(value).replace("T", " ")[:19] or t("projekt.unknown")


def lock_text(ws: Workspace, name: str) -> str:
    try:
        who = ws.locked_by(name)
    except Exception:  # noqa: BLE001
        return ""
    if not isinstance(who, dict):
        return ""
    return t("projekt.pill_locked", user=_str(who.get("user")) or t("projekt.unknown"), since=_since(who.get("since")))


def _mtime(ws: Workspace, name: str) -> float:
    pdir = ws.project_dir(name)
    for rel in ("status.json", "project.yaml"):
        try:
            return (pdir / rel).stat().st_mtime
        except OSError:
            continue
    return 0.0


def summaries(request: Request, ws: Workspace) -> list[dict]:
    """The projects for the start page, the one changed last first."""
    out = []
    try:
        names = ws.project_names()
    except OSError:
        names = []
    for name in names:
        cfg = read_cfg(ws, name)
        state, problem = load_state(ws, name)
        view = view_of(request.app, name)
        pills = []
        if view is not None and view.status != "ended":
            pills.append((t("projekt.pill_running"), "empfohlen"))
        else:
            locked = lock_text(ws, name)
            if locked:
                pills.append((locked, "fehlt"))
        gate = first_open_gate(state)
        if gate:
            pills.append((t("projekt.pill_gate", gate=gate), "wartet"))
        if state is not None and state.finished:
            pills.append((t("projekt.pill_done"), "bereit"))
        if problem:
            pills.append((t("pill.error"), "fehler"))
        out.append({"name": name, "title": cfg.get("title") or name,
                    "division": cfg.get("division") or t("projekt.division_none"),
                    "where": problem or where(state), "pills": pills, "changed": _mtime(ws, name)})
    return sorted(out, key=lambda p: -p["changed"])


def problems_of(ws: Workspace) -> list[str]:
    found = []
    try:
        found += profiles.problems(ws)
    except Exception:  # noqa: BLE001
        pass
    try:
        found += settings.problems()
    except Exception:  # noqa: BLE001
        pass
    return [_str(p) for p in found]


# --- the run: what the page shows -------------------------------------------------------------------------------------

def paragraphs(text) -> list[str]:
    return [line.strip() for line in _str(text).splitlines() if line.strip()]


def fingerprint(view) -> str:
    """Changes whenever the page of the run would look different (the script compares it with its own)."""
    if view is None:
        return "leer"
    stop_seq = view.stop.get("seq") if isinstance(view.stop, dict) else None
    tail = zlib.crc32(("\n".join(view.says[-1:]) + "\n".join(view.events[-1:])).encode("utf-8", "replace"))
    return f"{view.status}.{view.seq}.{stop_seq}.{view.code}.{len(view.says)}.{len(view.events)}.{tail}"


def block_of(view) -> str:
    """start (no run, or it ended) | frage (a yes/no question) | halt (a stop waits for an answer) | laeuft."""
    if view is None or view.status == "ended":
        return "start"
    if view.seq is not None and isinstance(view.confirm, dict):
        return "frage"
    if (view.seq is not None and isinstance(view.stop, dict) and view.stop.get("kind") in ANSWERABLE
            and view.stop.get("seq") == view.seq):
        return "halt"
    return "laeuft"


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _questions(stop: dict) -> list[tuple[int, dict]]:
    """(index, question) of the questions of a fragen stop that have an id; the index names the form field."""
    data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
    return [(i, q) for i, q in enumerate(_list(data.get("fragen"))) if isinstance(q, dict) and isinstance(q.get("id"), str)]


def _precedents(stop: dict) -> list[tuple[int, dict]]:
    data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
    return [(i, p) for i, p in enumerate(_list(data.get("precedents"))) if isinstance(p, dict) and isinstance(p.get("project"), str)]


def review_file(ws: Workspace, name: str, raw) -> Path | None:
    """The embedded review page of a stop: a regular file directly inside projects/<name>/review/embedded/, no link on
    the way (project folder, review/, embedded/, the file), at most 5 MiB. None for anything else."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return None
    try:
        pdir = ws.project_dir(name)
        folder = pdir / "review" / "embedded"
        given = Path(raw)
        if not given.name.endswith(".html") or given.name.startswith("."):
            return None
        target = folder / given.name
        if any(is_link(p) for p in (pdir, pdir / "review", folder, target)):
            return None
        if not target.is_file() or given.resolve() != target.resolve():
            return None
        if target.resolve().parent != folder.resolve() or target.stat().st_size > MAX_PAGE:
            return None
        return target
    except (OSError, ValueError, RuntimeError):
        return None


def _open_freigabe(view) -> dict | None:
    if block_of(view) == "halt" and view.stop.get("kind") == "freigabe":
        return view.stop
    return None


def _halt(ws: Workspace, name: str, view) -> dict:
    """The open stop as plain strings for the template."""
    stop = view.stop
    data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
    kind = stop.get("kind")
    out = {"kind": kind, "seq": view.seq, "text": paragraphs(stop.get("text")), "error": paragraphs(stop.get("error")),
           "gate": _str(stop.get("gate"))}
    if kind == "fragen":
        out["fragen"] = [{"i": i, "frage": _str(q.get("frage")), "vorschlag": _str(q.get("vorschlag")).strip()}
                         for i, q in _questions(stop)]
    elif kind == "freigabe":
        page = stop.get("page")
        out["page"] = Path(page).name if isinstance(page, str) and page else ""
    elif kind == "vorprojekt":
        out["precedents"] = [{"i": i, "title": _str(p.get("title")) or _str(p.get("project")),
                              "name_de": _str(p.get("name_de")), "summary_de": _str(p.get("summary_de"))}
                             for i, p in _precedents(stop)]
    elif kind == "senden":
        link = _str(data.get("url")).strip()
        safe = issue_address(link)
        out.update(issue=_str(data.get("issue")), mail=_str(data.get("mail")), url=safe, url_refused="" if safe else link)
    elif kind == "openbis":
        out.update(instance=_str(data.get("instance")), confirm=bool(data.get("confirm")), plan=_str(data.get("plan")))
    return out


def issue_address(link: str) -> str:
    """The address for "Neues Issue öffnen", only when it is an issue page of bam-masterdata on github.com (the text of a
    stop is written by a model: a look-alike address on a trusted button would be phishing). "" for anything else."""
    import posixpath
    from urllib.parse import unquote, urlsplit
    from .. import steps
    if not isinstance(link, str) or not link or re.search(r"[\s\\\x00-\x1f]", link):
        return ""
    try:
        parts = urlsplit(link)
        expected = urlsplit(steps.ISSUES)
        if parts.scheme.lower() != "https" or parts.netloc.lower() != expected.netloc.lower():
            return ""                                   # no user info, no other port, no other host
        path = unquote(parts.path)
        base = expected.path.rstrip("/")
        if posixpath.normpath(path) != path.rstrip("/") or not (path == base or path.startswith(base + "/")):
            return ""                                   # .. or // in the path, or another repository
    except ValueError:
        return ""
    return link


def lauf_info(ws: Workspace, name: str, started: float) -> dict:
    """task, part and tier of the newest .work/<NNN>-<task>/lauf.json of this run. {} for anything unexpected (missing,
    a link, not JSON, from before the run)."""
    try:
        pdir = ws.project_dir(name)
        work = pdir / ".work"
        if is_link(pdir) or is_link(work) or not work.is_dir():
            return {}
        numbered = [p for p in work.iterdir() if p.name.split("-")[0].isdigit()]
        numbered.sort(key=lambda p: int(p.name.split("-")[0]))
        if not numbered:
            return {}
        newest = numbered[-1]
        path = newest / "lauf.json"
        if is_link(newest) or is_link(path) or not path.is_file() or path.stat().st_size > MAX_LAUF:
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        begun = datetime.fromisoformat(_str(data.get("started"))).timestamp() if data.get("started") else 0.0
        if begun and begun < started - 5:
            return {}
        task = _str(data.get("task"))
        tier = _str(data.get("tier"))
        return {"task": t(f"task.{task}") if f"task.{task}" in TEXTS else task, "part": _str(data.get("part")),
                "tier": t(f"projekt.tier.{tier}") if f"projekt.tier.{tier}" in TEXTS else tier}
    except Exception:  # noqa: BLE001
        return {}


def _end(view) -> dict:
    code = view.code if view is not None else None
    text = _str(view.text) if view is not None else ""
    # Code 2 is the team's turn only when the worker ended on the "admin" stop: it alone appends the follow-up marker.
    # A run that could not start (AI provider not ready, not allowed, unknown project) also ends with 2: a problem.
    if code == 2 and "Nachfrage zum Kopieren ins Issue:" not in text:
        code = 1
    key = f"projekt.end.{code}"
    stop = view.stop if view is not None and isinstance(view.stop, dict) else {}
    data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
    followup = _str(data.get("followup")).strip() if code == 2 and stop.get("kind") == "admin" else ""
    if followup:            # the end text repeats it after this marker: shown once, in the block to copy
        text = text.split("\nNachfrage zum Kopieren ins Issue:")[0]
    return {"code": code, "title": t(key) if key in TEXTS else t("projekt.end.other"), "text": paragraphs(text),
            "followup": followup, "report": _str(view.text).strip() if code == 70 else "",
            "hint": t(f"projekt.end.{code}_text") if f"projekt.end.{code}_text" in TEXTS else ""}


def project_files(ws: Workspace, name: str) -> list[tuple[str, str]]:
    out = []
    try:
        pdir = ws.project_dir(name)
        for rel in FILES:
            path = pdir / rel
            if path.is_file() and not is_link(path):
                out.append((t(f"projekt.file.{rel}"), rel))
    except OSError:
        pass
    return out


def provider_options() -> list[tuple[str, str]]:
    names = {"claude_cli": t("ki.card.claude"), "vibe_cli": t("ki.card.vibe"), "api_anthropic": t("ki.card.anthropic"),
             "api_openai": t("ki.provider.api_openai")}
    return [("", t("projekt.provider_default"))] + [(pid, names.get(pid, pid)) for pid in registry.IDS]


def _size(state: State | None) -> dict | None:
    size = state.data.get("size") if state is not None else None
    if not isinstance(size, dict) or not isinstance(size.get("class"), str):
        return None
    label = lambda c: t(f"projekt.size.{c}") if f"projekt.size.{c}" in TEXTS else _str(c)   # noqa: E731
    return {"class": label(size.get("class")), "measured": label(size.get("measured"))}


# --- the pages ------------------------------------------------------------------------------------------------------

@router.get("/neues-projekt")
def new_page(request: Request):
    ws = workspace_of(request)
    if ws is None:
        return redirect(request, "/einrichtung")
    notes = flash.take(request)
    values = {}
    for n in notes:
        values.update(n.values)
    errors = {}
    for n in notes:
        if n.target:
            errors.setdefault(n.target, []).extend(n.sentences)
    divisions, instances = profile_choices(ws)
    return render(request, "projekt_neu.html", notes=[n for n in notes if not n.target], values=values, errors=errors,
                  divisions=divisions, instances=instances)


def profile_choices(ws: Workspace) -> tuple[list[str], list[tuple[str, str]]]:
    """The divisions the profiles name, and the instances they name ([(address, "division · key")])."""
    divisions, instances = [], []
    try:
        for path in profiles._files(ws):
            data = profiles._yaml(path, strict=True) or {}
            division = _str(data.get("division")).strip()
            if division and division not in divisions:
                divisions.append(division)
            found = data.get("instances")
            for key, entry in (found.items() if isinstance(found, dict) else []):
                address = _str(entry.get("url") if isinstance(entry, dict) else entry).strip()
                if address.startswith("https://") and address not in [a for a, _ in instances]:
                    instances.append((address, f"{division or path.stem} · {_str(key)}"))
    except Exception:  # noqa: BLE001 - a broken profile only takes the suggestions away
        pass
    return divisions, instances


@router.post("/neues-projekt")
async def new_save(request: Request):
    ws = workspace_of(request)
    if ws is None:
        return redirect(request, "/einrichtung")
    fields = await form(request)
    values = {k: fields.get(k, "").strip()[:2_000] for k in NEW_FIELDS}
    choice = fields.get("instanz_wahl", "").strip()
    if choice:
        values["instanz"] = choice
    language = fields.get("sprache", "de").strip() or "de"      # the language of the whole run (bam_app.i18n)
    inventory_raw = fields.get("inventar", "")[:5_000]
    keep = {**values, "instanz_wahl": choice, "inventar": inventory_raw, "sprache": language[:5]}
    errors: dict[str, list[str]] = {}
    for key in REQUIRED:
        if not values[key]:
            errors.setdefault(key, []).append(t("neues.required"))
    if language not in i18n.LANGUAGES:
        errors.setdefault("sprache", []).append(t("neues.language_rule"))
    if values["kurzname"] and not NAME_RE.fullmatch(values["kurzname"]):
        errors.setdefault("kurzname", []).append(t("neues.name_rule"))
    for key, label in (("space", "Space"), ("projektcode", "Projektcode")):
        problem = values[key] and code_error(values[key].upper(), label)
        if problem:
            errors.setdefault(key, []).append(problem)
    general: list[str] = []
    if not errors:
        try:
            ws.create_project(values["kurzname"], title=values["titel"], title_en=values["titel_en"],
                              division=values["fachbereich"], instance=values["instanz"], space=values["space"],
                              project=values["projektcode"], language=language,
                              inventory_projects=[x.strip() for x in inventory_raw.splitlines() if x.strip()])
        except FileExistsError:
            errors["kurzname"] = [t("neues.exists")]
        except ValueError as e:
            text = str(e)
            if text.startswith("Projektname"):
                errors["kurzname"] = [text]
            else:
                general.append(text)
        except OSError:
            general.append(t("neues.write_failed"))
    if errors or general:
        flash.put(request, "project_refused", "fehler", general, values=keep)
        for key, sentences in errors.items():
            flash.put(request, "field", "fehler", sentences, target=key)
        return redirect(request, "/neues-projekt")
    try:
        from .. import __main__ as app_main
        app_main.ensure_ignore(ws.root)
    except OSError:
        pass
    flash.put(request, "project_made", "erfolg")
    return redirect(request, f"/projekt/{values['kurzname']}")


@router.get("/projekt/{name}")
def project_page(name: str, request: Request):
    ws = project_or_404(request, name)
    notes = flash.take(request)
    cfg = read_cfg(ws, name)
    state, problem = load_state(ws, name)
    view = view_of(request.app, name)
    ending = is_ending(request.app, name, view)
    block = "laeuft" if ending else block_of(view)
    halt = _halt(ws, name, view) if block == "halt" else None
    values = {}
    for n in notes:
        values.update(n.values)
    errors = {}
    for n in notes:
        if n.target:
            errors.setdefault(n.target, []).extend(n.sentences)
    open_gate = halt["gate"] if halt and halt["kind"] == "freigabe" else None
    if ending:
        request.app.state.review_docs.drop(name)
        token = ""
    else:
        token = frame_token(request, ws, name, view)   # drops the project's old pages when nothing is open
    if halt is not None and halt["kind"] == "freigabe":
        # never through pages.url: the review page must not have an address under the session prefix
        halt["frame_src"] = "/r/" + token if token else ""
    confirm = None
    if block == "frage":
        cid = _str(view.confirm.get("id"))
        confirm = {"id": cid, "seq": view.seq, "text": paragraphs(view.confirm.get("text")),
                   "title": t(f"projekt.confirm.{cid}") if f"projekt.confirm.{cid}" in TEXTS else t("projekt.confirm.question")}
    running = None
    if block == "laeuft":
        running = {"lauf": lauf_info(ws, name, view.started), "events": list(view.events[-EVENTS_SHOWN:]),
                   "seit": max(0, int(time.time() - view.started))}
    title = cfg.get("title") or name
    division = cfg.get("division") or ""
    return render(request, "projekt.html", project=title, division=division, name=name, cfg=cfg, state_problem=problem,
                  steps=step_items(state, open_gate, link=lambda g: url(request, f"/projekt/{name}/rueckblick/{g}")),
                  size=_size(state), where=problem or where(state), overview=url(request, f"/projekt/{name}/uebersicht"),
                  block=block, halt=halt, confirm=confirm, running=running, ending=ending,
                  end=_end(view) if view is not None and view.status == "ended" else None,
                  finished=state is not None and state.finished, providers=provider_options(),
                  says=list(view.says) if view is not None else [], files=project_files(ws, name),
                  notes=[n for n in notes if not n.target], errors=errors, values=values,
                  ask_cancel=any(n.code == "ask_cancel" for n in notes), stand=fingerprint(view),
                  lauf_stamp=run_stamp(view), size_stamp=size_stamp(state),
                  demo_real=halt is not None and halt["kind"] == "openbis")


# --- what the person does ---------------------------------------------------------------------------------------------

def _back(request: Request, name: str, anchor: str = "naechster"):
    return redirect(request, f"/projekt/{name}#{anchor}")


@router.post("/projekt/{name}/weiter")
async def go_on(name: str, request: Request):
    project_or_404(request, name)
    fields = await form(request)
    provider = fields.get("anbieter", "").strip() or None
    if provider is not None and provider not in registry.IDS:
        flash.put(request, "start_refused", "fehler", [t("projekt.provider_unknown")])
        return _back(request, name)
    try:
        runs_of(request.app).start(name, provider)
    except ValueError as e:                 # German sentences of the run manager
        flash.put(request, "start_refused", "fehler", [str(e)])
    except OSError:
        flash.put(request, "start_refused", "fehler")
    return _back(request, name)


def run_stamp(view) -> str:
    """Which run a form belongs to: an old tab must not cancel the run that is working now."""
    return f"{view.started:.6f}" if view is not None and isinstance(view.started, (int, float)) else ""


def size_stamp(state: State | None) -> str:
    """Which size a form was shown for: an old tab must not move the size again."""
    size = state.data.get("size") if state is not None else None
    return f"{_str(size.get('class'))}/{_str(size.get('measured'))}" if isinstance(size, dict) else ""


@router.post("/projekt/{name}/abbrechen")
async def cancel(name: str, request: Request):
    project_or_404(request, name)
    fields = await form(request)
    view = view_of(request.app, name)
    if view is None or view.status == "ended":
        return _back(request, name)
    if fields.get("lauf", "") != run_stamp(view):
        flash.put(request, "answer_refused", "fehler", [t("projekt.stale_form")])
        return _back(request, name)
    if fields.get("bestaetigt") != "ja":
        flash.put(request, "ask_cancel", "vorsicht")
        return _back(request, name)
    runs_of(request.app).cancel(name)
    _cancelling(request.app)[name] = view.started          # until this run has ended: "Der Lauf wird beendet …"
    flash.put(request, "cancelling", "hinweis")
    return _back(request, name)


def _cancelling(app) -> dict:
    found = getattr(app.state, "cancelling", None)
    if found is None:
        found = app.state.cancelling = {}
    return found


def is_ending(app, name: str, view) -> bool:
    """A cancel was asked for this very run and it has not ended yet."""
    marks = _cancelling(app)
    if view is None or view.status == "ended" or marks.get(name) != view.started:
        marks.pop(name, None)
        return False
    return True


def answer_payload(view, fields: dict) -> tuple[dict | None, dict]:
    """The payload for Runs.answer from the posted fields, by the kind of the message that is open now (never by what
    the form says it is), and the non-secret values to show again when it is refused."""
    block = block_of(view)
    if block == "frage":
        return {"ok": fields.get("entscheidung") == "ja", "id": fields.get("id", "")}, {}
    if block != "halt":
        return None, {}
    stop = view.stop
    kind = stop.get("kind")
    data = stop.get("data") if isinstance(stop.get("data"), dict) else {}
    if kind == "fragen":
        keep = {f"antwort-{i}": fields.get(f"antwort-{i}", "") for i, _ in _questions(stop)}
        payload = {"answers": {q["id"]: keep[f"antwort-{i}"] for i, q in _questions(stop)}}
        if fields.get("ende") == "1":           # the second button: send the answers and end the interview
            payload["ende"] = True
        return payload, keep
    if kind == "freigabe":
        return approval_payload(_str(stop.get("gate")), fields)
    if kind == "vorprojekt":
        note = fields.get("notiz", "")
        offered = dict(_precedents(stop))
        pick = fields.get("wahl", "")
        keep = {"notiz": note, "wahl": pick}
        if pick.isdigit() and len(pick) < 6 and int(pick) in offered:
            return {"pick": offered[int(pick)]["project"], "mode": "adapt" if note.strip() else "adopt", "note": note}, keep
        return {"pick": None, "mode": "new", "note": note}, keep
    if kind == "senden":
        if fields.get("ohne_issue") == "ja":         # the second button: showing the app, nothing is sent
            return {"ohne_issue": True}, {}
        return {"link": fields.get("link", "").strip()}, {"link": fields.get("link", "")}
    if kind == "openbis":
        if data.get("confirm"):
            if fields.get("entscheidung") == "ja":
                return {"confirm": True, "plan": fields.get("plan", "")}, {}
            return {"confirm": False}, {}
        if fields.get("weg") == "passwort":
            return {"user": fields.get("benutzer", ""), "password": fields.get("passwort", "")}, {}
        return {"token": fields.get("token", "")}, {}
    return None, {}


class Refusal(dict):
    """answer_payload's way of saying no before anything goes to the run: the sentence is in ["sentence"]."""


OTHER_GATE_LINE = re.compile(r"\s*([A-E])\s+(?:gesendet|sent)\b.*", re.IGNORECASE)    # never "freigegeben": that one is refused


def _other_gate_line(gate: str, line: str) -> bool:
    m = OTHER_GATE_LINE.fullmatch(line)
    return bool(m) and m.group(1).upper() != gate.upper()


def approval_payload(gate: str, fields: dict) -> tuple[dict, dict]:
    """A checkpoint's answer. An approval needs the person's own tick on this page ("freigeben"), never only a text:
    the text may come from the review page in the frame, which a model had a hand in. A tick with an empty text is
    "<gate> freigegeben"; a tick with a change request, or an approval without the tick, is refused."""
    from ..state import is_approval
    text = fields.get("text", "")
    ticked = fields.get("freigeben") == "ja"
    keep = {"text": text}
    # a status line of another checkpoint ("D gesendet: <link>", from an older review page) is no change request:
    # sent as one, it only made the app build the same result again
    text = "\n".join(line for line in text.splitlines() if not _other_gate_line(gate, line)).strip()
    if ticked and not text.strip():
        text = f"{gate} freigegeben"
    approval = is_approval(gate, text)
    if (approval or not text.strip()) and not ticked:
        return Refusal(sentence=t("projekt.approve_needs_tick", gate=gate)), keep
    if ticked and not approval:
        return Refusal(sentence=t("projekt.approve_tick_with_changes", gate=gate)), keep
    return {"text": text}, keep


@router.post("/projekt/{name}/antwort")
async def answer(name: str, request: Request):
    project_or_404(request, name)
    fields = await form(request)
    raw = fields.get("seq", "")
    seq = int(raw) if raw.isdigit() and len(raw) < 12 else None
    view = view_of(request.app, name)
    payload, keep = answer_payload(view, fields)
    fields.clear()                                  # a token or password lives on only in the payload
    if isinstance(payload, Refusal):
        sentence = payload["sentence"]
    elif payload is None:
        sentence = t("projekt.nothing_open")
    else:
        sentence = runs_of(request.app).answer(name, payload, seq)
        payload.clear()
        if not sentence:
            request.app.state.review_docs.drop(name)        # the page belonged to the stop just answered
    if sentence:
        flash.put(request, "answer_refused", "fehler", [sentence], values=keep)
    return _back(request, name)


@router.post("/projekt/{name}/groesse")
async def size(name: str, request: Request):
    ws = project_or_404(request, name)
    fields = await form(request)
    direction = {"kleiner": "kleiner", "groesser": "größer"}.get(fields.get("richtung", ""))
    reason = fields.get("grund", "").strip()
    keep = {"grund": reason[:REASON_LIMIT], "richtung": fields.get("richtung", "")}

    def refuse(sentence: str, target: str = ""):
        flash.put(request, "size_refused", "fehler", [] if target else [sentence], values=keep)
        if target:
            flash.put(request, "field", "fehler", [sentence], target=target)
        return _back(request, name, "groesse")

    view = view_of(request.app, name)
    if view is not None and view.status != "ended":
        return refuse(t("projekt.size_running"))
    state, _ = load_state(ws, name)
    if fields.get("stand", "") != size_stamp(state):
        return refuse(t("projekt.stale_form"))
    if direction is None:
        return refuse(t("projekt.size_direction"), "richtung")
    if not reason:
        return refuse(t("projekt.size_reason_missing"), "grund")
    if len(reason) > REASON_LIMIT:
        return refuse(t("projekt.size_too_long"), "grund")
    from .. import __main__ as app_main
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):        # the console's logic, which prints its sentence
            code = app_main._size(ws, name, direction, reason)
    except Locked:
        return refuse(t("projekt.size_locked"))
    except (OSError, StateError, ValueError, KeyError, TypeError):
        return refuse(t("projekt.size_failed"))
    text = said.getvalue().strip()
    if code != 0:
        return refuse(text or t("projekt.size_failed"))
    flash.put(request, "size_saved", "erfolg", [text] if text else [])
    return _back(request, name, "groesse")


# --- the review page in the frame, the live notices --------------------------------------------------------------------

def read_review(ws: Workspace, name: str, stop: dict | None) -> str | None:
    """The embedded review page of the open freigabe stop (all checks of review_file), or None."""
    path = review_file(ws, name, stop.get("embedded_page")) if stop is not None else None
    if path is None:
        return None
    try:
        with open(path, "rb") as fh:
            body = fh.read(MAX_PAGE + 1)
    except OSError:
        return None
    if len(body) > MAX_PAGE:
        return None
    return body.decode("utf-8", errors="replace")


def frame_token(request: Request, ws: Workspace, name: str, view) -> str:
    """The token of /r/<token> for the open freigabe stop ("" when its page cannot be shown)."""
    stop = _open_freigabe(view)
    body = read_review(ws, name, stop)
    store = request.app.state.review_docs
    if body is None:
        store.drop(name)
        return ""
    store.drop(name, keep_seq=view.seq)
    return store.put(name, view.seq, body)


def review_document(app, token: str):
    """GET /r/<token> (an open path, see server.py): the stored page while its stop is still the open one."""
    from starlette.responses import Response
    store = app.state.review_docs
    doc = store.get(token)
    if doc is not None and doc.seq != LOOK_SEQ:      # a look-back page belongs to no stop: it lives its 15 minutes
        stop = _open_freigabe(view_of(app, doc.project))
        if stop is None or stop.get("seq") != doc.seq:
            store.drop(doc.project)
            doc = None
    if doc is None:
        return Response("", status_code=404)
    return sandboxed_document(doc.body)


async def event_stream(app, name: str, disconnected, sleep=asyncio.sleep, clock=time.monotonic):
    """One "data: <fingerprint>" event at the start and after each change the run manager notices (at most one per
    MIN_GAP seconds), a comment line every KEEPALIVE seconds; ends when the client goes away or the server stops."""
    runs = runs_of(app)
    q = runs.subscribe(name)
    try:
        last, last_sent, last_beat, pending = None, -1e9, clock(), True
        yield "retry: 3000\n\n"
        while True:
            if getattr(app.state, "stopping", False) or await disconnected():
                return
            try:
                q.get_nowait()
                pending = True
            except queue.Empty:
                pass
            now = clock()
            if pending and now - last_sent >= MIN_GAP:
                pending = False
                mark = fingerprint(view_of(app, name))
                if mark != last:
                    last, last_sent, last_beat = mark, now, now
                    yield f"data: {mark}\n\n"
            if now - last_beat >= KEEPALIVE:
                last_beat = now
                yield ": da\n\n"
            await sleep(POLL)
    finally:
        runs.unsubscribe(name, q)


MAX_STREAMS = 10            # open event streams per project; one more is refused with 429 (the oldest keep working)


class _Slot:
    """One of the MAX_STREAMS places of a project; given back once, when its stream ends (or is never started)."""

    def __init__(self, counts: dict, lock, name: str):
        self.counts, self.lock, self.name, self.held = counts, lock, name, True

    def release(self) -> None:
        with self.lock:
            if self.held:
                self.held = False
                self.counts[self.name] = max(0, self.counts.get(self.name, 1) - 1)


def _take_slot(app, name: str) -> _Slot | None:
    import threading
    state = app.state
    if getattr(state, "stream_lock", None) is None:
        state.stream_lock, state.stream_counts = threading.Lock(), {}
    with state.stream_lock:
        if state.stream_counts.get(name, 0) >= MAX_STREAMS:
            return None
        state.stream_counts[name] = state.stream_counts.get(name, 0) + 1
    return _Slot(state.stream_counts, state.stream_lock, name)


async def _held(stream, slot: _Slot):
    try:
        async for chunk in stream:
            yield chunk
    finally:
        slot.release()


@router.get("/projekt/{name}/ereignisse")
def events(name: str, request: Request):
    import weakref
    from .pages import error_response
    project_or_404(request, name)
    if runs_of(request.app) is None:
        raise HTTPException(404)
    slot = _take_slot(request.app, name)
    if slot is None:                 # many tabs of one project: this one goes without live updates (its links still work)
        return error_response(request.app, request.scope, 429)
    body = _held(event_stream(request.app, name, request.is_disconnected), slot)
    weakref.finalize(body, slot.release)
    return StreamingResponse(body, media_type="text/event-stream", headers={"x-accel-buffering": "no"})
