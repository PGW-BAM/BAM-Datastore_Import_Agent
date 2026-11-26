"""The set-up pages: (1) work folder, (2) connect an AI (the content of /ki in the set-up frame), (3) done.

The folder dialog of the operating system runs as a job (pick_folder) in a child process. Every POST ends with a
redirect to a GET (303); what the next page should say is kept on the server (flash).
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Request

from .. import settings
from . import flash, jobs as jobs_module, views_ki
from .pages import redirect, render, url
from .security import form
from .texts import t

router = APIRouter()
DEFAULT_FOLDER_NAME = "BAM_DataStore_Arbeitsordner"


def steps(current: int, app=None) -> list[dict]:
    """The three set-up steps for ui.schritte; with app the links carry the server's prefix."""
    names = [t("setup.step1"), t("setup.step2"), t("setup.step3")]
    hrefs = ["/einrichtung/ordner", "/einrichtung/ki", "/einrichtung/fertig"]
    return [{"mark": str(i + 1), "label": name, "href": url(app, hrefs[i]) if app is not None else hrefs[i],
             "state": "fertig" if i + 1 < current else ("aktuell" if i + 1 == current else "wartend")}
            for i, name in enumerate(names)]


def default_folder() -> str:
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return str(Path(home) / DEFAULT_FOLDER_NAME)


@router.get("/einrichtung")
def setup(request: Request):
    return redirect(request, "/einrichtung/ordner")


@router.get("/einrichtung/ordner")
def folder_page(request: Request):
    notes = flash.take(request)
    cfg = request.app.state.config
    draft = next((n.values.get("ordner") for n in notes if "ordner" in n.values), None)
    value = draft if draft is not None else (str(cfg.workspace) if cfg.workspace else
                                             settings.load().get("workspace") or default_folder())
    errors = [s for n in notes if n.target == "ordner" for s in n.sentences]
    picking = None
    job = request.app.state.jobs.get(request.query_params.get("auftrag"))
    if job is not None and job.action == "pick_folder":
        if job.status == "done":
            if job.result.get("path"):
                value = job.result["path"]
            elif job.result.get("sentence"):
                errors.append(job.result["sentence"])
        else:
            picking = job
    return render(request, "einrichtung_ordner.html", steps=steps(1, request.app), value=value, errors=errors,
                  notes=[n for n in notes if n.target != "ordner"], picking=picking,
                  now=request.app.state.jobs.clock())


@router.post("/einrichtung/ordner/dialog")
async def folder_dialog(request: Request):
    fields = await form(request)
    value = fields.get("ordner", "").strip()
    flash.put(request, "folder_draft", values={"ordner": value}, target="entwurf")
    try:
        job_id = request.app.state.jobs.start("pick_folder", *([value] if value else []))
    except jobs_module.Busy:
        flash.put(request, "dialog_busy", "vorsicht")
        return redirect(request, "/einrichtung/ordner")
    except ValueError:
        return redirect(request, "/einrichtung/ordner")
    return redirect(request, f"/einrichtung/ordner?auftrag={job_id}")


def make_folder(path: Path) -> str:
    """Create the work folder with projects/ and profiles/ and its .gitignore. "" or a German sentence."""
    from .. import __main__ as cli_main
    try:
        if path.exists() and not path.is_dir():
            return t("setup.folder_is_file")
        for sub in ("projects", "profiles"):
            (path / sub).mkdir(parents=True, exist_ok=True)
        cli_main.ensure_ignore(path)
    except OSError:
        return t("setup.folder_failed")
    return ""


@router.post("/einrichtung/ordner")
async def folder_save(request: Request):
    fields = await form(request)
    raw = fields.get("ordner", "")
    text = os.path.expandvars(raw.strip())
    keep = {"ordner": raw.strip()[:settings.MAX_PATH_TEXT]}

    def refuse(sentences):
        flash.put(request, "folder_refused", "fehler", sentences, target="ordner", values=keep)
        return redirect(request, "/einrichtung/ordner")

    runs = getattr(request.app.state, "runs", None)
    if runs is not None and runs.active():
        return refuse([t("setup.runs_active")])
    if not text:
        return refuse([t("setup.folder_empty")])
    if not settings.valid_workspace(text):
        return refuse(settings.save({"workspace": text}) or [t("setup.folder_invalid")])   # refused: nothing is written
    path = Path(text)
    problem = make_folder(path)
    if problem:
        return refuse([problem])
    problems = settings.save({"workspace": str(path)})
    if problems:
        return refuse(problems)
    problem = request.app.state.set_workspace(path)
    if problem:
        return refuse([problem])
    flash.put(request, "folder_saved", "erfolg")
    return redirect(request, "/einrichtung/ki")


@router.get("/einrichtung/ki")
def ai_page(request: Request):
    return views_ki.page(request, setup=True)


@router.get("/einrichtung/fertig")
def done_page(request: Request):
    notes = flash.take(request)
    cfg = settings.load()
    workspace = request.app.state.config.workspace
    shortcut = shortcut_module(request.app)
    there = None
    if shortcut is not None:
        try:
            there = bool(shortcut.exists())
        except Exception:      # noqa: BLE001
            there = False
    return render(request, "einrichtung_fertig.html", steps=steps(3, request.app), notes=notes,
                  folder=str(workspace) if workspace else "", provider=views_ki.provider_label(cfg),
                  shortcut=shortcut is not None, shortcut_there=there)


def shortcut_module(app):
    """The desktop shortcut module (app.state.shortcut in tests), or None when it is not there."""
    found = getattr(app.state, "shortcut", None)
    if found is not None:
        return found or None
    try:
        from .. import shortcut
    except Exception:          # noqa: BLE001 - not written yet, or broken: no button
        return None
    return shortcut


@router.post("/einrichtung/verknuepfung")
async def make_shortcut(request: Request):
    await form(request)
    shortcut = shortcut_module(request.app)
    if shortcut is None:
        return redirect(request, "/einrichtung/fertig")
    try:
        problem = shortcut.create()
    except Exception:          # noqa: BLE001
        problem = t("setup.shortcut_failed")
    if problem:
        flash.put(request, "shortcut_failed", "fehler", [problem])
    else:
        flash.put(request, "shortcut_made", "erfolg")
    return redirect(request, "/einrichtung/fertig")
