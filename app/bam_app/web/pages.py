"""Rendering: the template environment, render() for views, and the error pages (all in the layout of base.html)."""

from __future__ import annotations

import logging
import traceback
import uuid
from pathlib import Path

import jinja2
from starlette.responses import HTMLResponse

from .texts import t

TEMPLATES = Path(__file__).parent / "templates"
LOG = logging.getLogger("bam_app.web")
KNOWN_ERRORS = (400, 401, 403, 404, 405, 413, 421, 500)


def make_environment() -> jinja2.Environment:
    """Autoescape for everything. A template never marks anything as safe (a test looks for that)."""
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True, undefined=jinja2.StrictUndefined)
    env.globals["t"] = t
    return env


def _state(scope: dict) -> dict:
    return scope.get("state") or {}


def render(request, template: str, status: int = 200, **context) -> HTMLResponse:
    """A page of the app. The form token of the session is `csrf` in every template (a hidden field _csrf, or the meta tag)."""
    state = request.scope.get("state") or {}
    cfg = request.app.state.config
    values = {"csrf": state.get("csrf", ""), "workspace": cfg.workspace, "project": None, "division": None}
    values.update(context)
    html = request.app.state.jinja.get_template(template).render(**values)
    return HTMLResponse(html, status_code=status)


def error_response(app, scope: dict, status: int, error_id: str | None = None) -> HTMLResponse:
    code = status if status in KNOWN_ERRORS else None
    message = t(f"error.{status}") if code else t("error.other")
    html = app.state.jinja.get_template("error.html").render(
        csrf=_state(scope).get("csrf", ""), workspace=app.state.config.workspace, project=None, division=None,
        status=status, message=message, error_id=error_id)
    return HTMLResponse(html, status_code=status)


def log_unexpected(app, exc: BaseException) -> str:
    """A short id for the person; the traceback goes to the log under that id and never to the browser."""
    error_id = uuid.uuid4().hex[:8]
    LOG.error("Fehler %s\n%s", error_id, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    return error_id


def unexpected_error(app, scope: dict, exc: BaseException) -> HTMLResponse:
    return error_response(app, scope, 500, error_id=log_unexpected(app, exc))
