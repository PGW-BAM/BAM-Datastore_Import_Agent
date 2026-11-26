"""/muster: every building block of the pages with realistic content, for the next implementer and for visual review."""

from __future__ import annotations

from fastapi import APIRouter, Request

from .pages import render
from .texts import t

router = APIRouter()


def workflow_steps() -> list[dict]:
    """The 8 steps of a project with its 5 checkpoints, in the states a project in step 4 has."""
    items = [
        {"mark": "1", "label": t("muster.wf1"), "state": "fertig"},
        {"mark": "2", "label": t("muster.wf2"), "state": "fertig"},
        {"mark": "A", "label": t("muster.cpA"), "state": "frei", "checkpoint": True},
        {"mark": "3", "label": t("muster.wf3"), "state": "fertig"},
        {"mark": "4", "label": t("muster.wf4"), "state": "aktuell"},
        {"mark": "B", "label": t("muster.cpB"), "state": "offen", "checkpoint": True},
        {"mark": "5", "label": t("muster.wf5")},
        {"mark": "C", "label": t("muster.cpC"), "checkpoint": True},
        {"mark": "6", "label": t("muster.wf6")},
        {"mark": "D", "label": t("muster.cpD"), "checkpoint": True},
        {"mark": "7", "label": t("muster.wf7")},
        {"mark": "E", "label": t("muster.cpE"), "checkpoint": True},
        {"mark": "8", "label": t("muster.wf8")},
    ]
    return items


@router.get("/muster")
def patterns(request: Request):
    from . import views_ki, views_setup
    return render(request, "muster.html", setup_steps=views_setup.steps(2, request.app), workflow_steps=workflow_steps(),
                  cli_notice=views_ki.cli_notice())
