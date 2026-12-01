"""Looking back at an approved checkpoint, and the overview of what has been decided (design of 2026-12-01).

Looking changes nothing: the page shows the review page as it was approved, its answer parts hidden. Only a change the
person writes, sees the consequences of on a second page and confirms there is noted (steps.request_change), under the
project lock; the next run revises the result and only then withdraws the approval. A run that is working is never
interrupted for it; one that waits at a stop is ended first (nothing is lost: the stop comes again).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import re

from fastapi import APIRouter, HTTPException, Request

from ..state import GATES, State
from ..workspace import Locked
from . import flash
from .pages import redirect, render, url
from .security import form
from .texts import t
from .views_projekt import (LOOK_GATES, LOOK_SEQ, _approved, _str, load_state, project_or_404, read_cfg, review_file,
                            runs_of, view_of)

router = APIRouter()
VIEW = {"A": "prd", "B": "struktur", "C": "antrag", "E": "trockenlauf"}         # steps.VIEW, without importing the core
# the answer parts of an approved page: nothing on it may look as if it could still be answered
HIDE_ANSWER = "<style>.fb,section.answer,#send{display:none!important}</style>"
CHANGE_LIMIT = 20_000


def _title(ws, name: str) -> tuple[str, str]:
    cfg = read_cfg(ws, name)
    return cfg.get("title") or name, cfg.get("division") or ""


def _stamp(state: State, gate: str) -> str:
    """Which approval a form was made for: an approval given anew in another tab makes the form stale."""
    g = state.data["gates"].get(gate) or {}
    raw = json.dumps([g.get("date"), g.get("text"), g.get("files")], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _look_frame(request: Request, ws, name: str, gate: str) -> str:
    """The frame address of the page as approved ("" when there is none): the embedded page of review/embedded/."""
    path = review_file(ws, name, str(ws.project_dir(name) / "review" / "embedded" / f"{VIEW[gate]}.html"))
    if path is None:
        return ""
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    body = body.replace("</head>", HIDE_ANSWER + "</head>", 1) if "</head>" in body else HIDE_ANSWER + body
    return "/r/" + request.app.state.review_docs.put(name, LOOK_SEQ, body)


def _gate_or_404(gate: str) -> str:
    gate = (gate or "").upper()
    if gate not in LOOK_GATES:
        raise HTTPException(status_code=404)
    return gate


def _approval(state: State, gate: str) -> dict:
    g = state.data["gates"].get(gate) or {}
    return {"date": _str(g.get("date")), "by": _str(g.get("by")), "text": _str(g.get("text")),
            "variant": _str(g.get("variant"))}


def _effects(state: State, gate: str) -> dict:
    from .. import steps
    e = steps.change_effects(state, gate)
    return {"steps": [t(f"muster.wf{n}") for n in e["steps"]], "gates": [t(f"muster.cp{g}") for g in e["gates"]],
            "sent": e["sent"], "created": e["created"]}


def _not_here(request: Request, name: str, gate: str):
    flash.put(request, "look_refused", "hinweis", [t("look.not_approved", gate=gate)])
    return redirect(request, f"/projekt/{name}")


@router.get("/projekt/{name}/rueckblick/{gate}")
def look(name: str, gate: str, request: Request):
    ws = project_or_404(request, name)
    gate = _gate_or_404(gate)
    state, _ = load_state(ws, name)
    if not _approved(state, gate):
        return _not_here(request, name, gate)
    notes = flash.take(request)
    values: dict = {}
    for n in notes:
        values.update(n.values)
    project, division = _title(ws, name)
    pending = state.data.get("change") if isinstance(state.data.get("change"), dict) else None
    return render(request, "rueckblick.html", project=project, division=division, name=name, gate=gate, mode="look",
                  approval=_approval(state, gate), frame_src=_look_frame(request, ws, name, gate),
                  notes=notes, values=values, stand=_stamp(state, gate), pending=pending)


@router.post("/projekt/{name}/rueckblick/{gate}/pruefen")
async def check(name: str, gate: str, request: Request):
    """The second page: what the change would set going. Nothing is written."""
    ws = project_or_404(request, name)
    gate = _gate_or_404(gate)
    fields = await form(request)
    text = fields.get("aenderung", "")
    state, _ = load_state(ws, name)
    if not _approved(state, gate):
        return _not_here(request, name, gate)
    if not text.strip() or len(text) > CHANGE_LIMIT:
        flash.put(request, "look_refused", "fehler", [t("look.empty" if not text.strip() else "look.too_long")],
                  values={"aenderung": text[:CHANGE_LIMIT]})
        return redirect(request, f"/projekt/{name}/rueckblick/{gate}#aendern")
    project, division = _title(ws, name)
    return render(request, "rueckblick.html", project=project, division=division, name=name, gate=gate, mode="confirm",
                  approval=_approval(state, gate), frame_src="", notes=[], values={"aenderung": text},
                  stand=_stamp(state, gate), effects=_effects(state, gate), pending=None)


@router.post("/projekt/{name}/rueckblick/{gate}/aendern")
async def change(name: str, gate: str, request: Request):
    """The confirmed change: noted under the project lock, then the run starts and carries it out."""
    from .. import steps
    ws = project_or_404(request, name)
    gate = _gate_or_404(gate)
    fields = await form(request)
    text = fields.get("aenderung", "")
    keep = {"aenderung": text[:CHANGE_LIMIT]}

    def refuse(sentence: str):
        flash.put(request, "look_refused", "fehler", [sentence], values=keep)
        return redirect(request, f"/projekt/{name}/rueckblick/{gate}#aendern")

    if fields.get("bestaetigt") != "ja":
        return refuse(t("look.not_confirmed"))
    if len(text) > CHANGE_LIMIT:
        return refuse(t("look.too_long"))
    runs = runs_of(request.app)
    view = view_of(request.app, name)
    if view is not None and view.status in ("starting", "working"):
        return refuse(t("look.running"))
    if view is not None and view.status == "waiting":
        runs.cancel(name, wait=True)                 # a stop that waits loses nothing: it comes again after the change
    try:
        with ws.lock(name, getpass.getuser()):
            state = State.load(ws.project_dir(name))
            if state is None or fields.get("stand", "") != _stamp(state, gate):
                return refuse(t("look.stale"))
            steps.request_change(state, gate, text, by=getpass.getuser())
            state.save()
    except Locked:
        return refuse(t("look.locked"))
    except (steps.NotReady, ValueError) as e:
        return refuse(str(e))
    except OSError:
        return refuse(t("look.failed"))
    try:
        runs.start(name)
    except (ValueError, OSError):
        flash.put(request, "look_noted", "hinweis", [t("look.noted_start")])
        return redirect(request, f"/projekt/{name}")
    flash.put(request, "look_noted", "erfolg", [t("look.noted", gate=gate)])
    return redirect(request, f"/projekt/{name}")


# --- the overview -----------------------------------------------------------------------------------------------------

ROW = re.compile(r"^\|\s*(\d{2})\s*\|\s*([^|]*?)\s*\|")


def _workflow(pdir) -> list[dict]:
    try:
        text = (pdir / "ablauf.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return [{"no": m.group(1), "name": m.group(2)} for line in text.splitlines() if (m := ROW.match(line)) and m.group(2)]


def _json(path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _design(pdir) -> dict:
    d = _json(pdir / "design.json")
    layout = d.get("layout") if isinstance(d.get("layout"), dict) else {}

    def names(items, *keys):
        out = []
        for x in items if isinstance(items, list) else []:
            if isinstance(x, dict):
                out.append(" / ".join(_str(x.get(k)) for k in keys if x.get(k)) or _str(x.get("code")))
        return [n for n in out if n]

    return {"variant": _str(d.get("variant")), "space": _str(layout.get("space")), "project": _str(layout.get("project")),
            "collections": names(layout.get("collections"), "$NAME"),
            "per_specimen": names(layout.get("per_specimen"), "name_de", "name_en"),
            "new_types": [_str(x.get("code")) for x in d.get("object_types", []) if isinstance(x, dict) and x.get("code")]}


@router.get("/projekt/{name}/uebersicht")
def overview(name: str, request: Request):
    ws = project_or_404(request, name)
    cfg = read_cfg(ws, name)
    state, problem = load_state(ws, name)
    pdir = ws.project_dir(name)
    gates = []
    for g in GATES:
        try:
            status = state.gate(g) if state is not None else "offen"
        except Exception:  # noqa: BLE001
            status = "offen"
        entry = (state.data["gates"].get(g) if state is not None else None) or {}
        gates.append({"gate": g, "title": t(f"muster.cp{g}"), "status": status, "date": _str(entry.get("date")),
                      "by": _str(entry.get("by")), "text": _str(entry.get("text")), "note": _str(entry.get("note")),
                      "look": url(request, f"/projekt/{name}/rueckblick/{g}") if g in LOOK_GATES and status == "freigegeben" else ""})
    steps_done = []
    for n in range(1, 9):
        entry = (state.data["steps"].get(str(n)) if state is not None else None) or {}
        steps_done.append({"n": n, "title": t(f"muster.wf{n}"), "done": entry.get("state") in ("done", "skipped"),
                           "date": _str(entry.get("date")), "note": _str(entry.get("note"))})
    project, division = _title(ws, name)
    inventory = cfg.get("inventory_projects") if isinstance(cfg.get("inventory_projects"), list) else []
    return render(request, "uebersicht.html", project=project, division=division, name=name, cfg=cfg,
                  inventory=[_str(x) for x in inventory], state_problem=problem, gates=gates, steps_done=steps_done,
                  workflow=_workflow(pdir), design=_design(pdir),
                  pending=state.data.get("change") if state is not None and isinstance(state.data.get("change"), dict) else None)
