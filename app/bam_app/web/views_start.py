"""The start page. A view module defines `router` (an APIRouter) and is listed in server.ROUTERS; nothing else is needed:
the security middleware protects every route it carries. Links and redirects go through pages.url / pages.redirect."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .pages import redirect, render

router = APIRouter()


@router.get("/")
def start(request: Request):
    if request.app.state.config.workspace is None:       # first the set-up
        return redirect(request, "/einrichtung")
    return render(request, "start.html")
