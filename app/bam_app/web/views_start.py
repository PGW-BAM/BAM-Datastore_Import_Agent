"""The start page: the projects of the work folder, the way to a new one, quiet hints about profiles and settings.

A view module defines `router` (an APIRouter) and is listed in server.ROUTERS; nothing else is needed: the security
middleware protects every route it carries. Links and redirects go through pages.url / pages.redirect."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .. import i18n, settings
from . import flash, views_projekt
from .pages import redirect, render
from .security import form

router = APIRouter()


@router.get("/")
def start(request: Request):
    ws = views_projekt.workspace_of(request)
    if ws is None:                                       # first the set-up
        return redirect(request, "/einrichtung")
    projects = views_projekt.summaries(request, ws)
    return render(request, "start.html", projects=projects, latest=projects[0] if projects else None,
                  problems=views_projekt.problems_of(ws), notes=flash.take(request))


BACK = {"start": "/", "ki": "/ki", "einrichtung": "/einrichtung"}      # the menu entry of the page the switch was on


@router.post("/sprache")
async def language(request: Request):
    """The language of the pages that belong to no project (and the first choice for a new project), kept in the settings."""
    fields = await form(request)
    value = fields.get("sprache", "")
    if value in i18n.LANGUAGES:
        problems = settings.save({"language": value})
        if problems:
            flash.put(request, "language_not_saved", "fehler", problems)
    return redirect(request, BACK.get(fields.get("zurueck", ""), "/"))
