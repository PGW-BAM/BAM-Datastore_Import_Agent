"""The start page. A view module defines `router` (an APIRouter) and is listed in server.ROUTERS; nothing else is needed:
the security middleware protects every route it carries."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .pages import render

router = APIRouter()


@router.get("/")
def start(request: Request):
    return render(request, "start.html")
