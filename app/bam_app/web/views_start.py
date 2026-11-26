"""The start page: the projects of the work folder, the way to a new one, quiet hints about profiles and settings.

A view module defines `router` (an APIRouter) and is listed in server.ROUTERS; nothing else is needed: the security
middleware protects every route it carries. Links and redirects go through pages.url / pages.redirect."""

from __future__ import annotations

from fastapi import APIRouter, Request

from . import flash, views_projekt
from .pages import redirect, render

router = APIRouter()


@router.get("/")
def start(request: Request):
    ws = views_projekt.workspace_of(request)
    if ws is None:                                       # first the set-up
        return redirect(request, "/einrichtung")
    projects = views_projekt.summaries(request, ws)
    return render(request, "start.html", projects=projects, latest=projects[0] if projects else None,
                  problems=views_projekt.problems_of(ws), notes=flash.take(request))
