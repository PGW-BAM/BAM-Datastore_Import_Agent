"""Rendering: the template environment, render() for views, and the error pages (all in the layout of base.html)."""

from __future__ import annotations

import logging
import traceback
import uuid
from pathlib import Path

import jinja2
from starlette.responses import HTMLResponse, RedirectResponse

from .. import i18n
from .texts import t

TEMPLATES = Path(__file__).parent / "templates"
LOG = logging.getLogger("bam_app.web")
KNOWN_ERRORS = (400, 401, 403, 404, 405, 408, 413, 421, 429, 500)


def url(app_or_request, path: str) -> str:
    """The address of a session page: the prefix of this server (app.state.prefix, "" for now) plus path, which starts
    with "/" ("" gives the prefix alone). Every link, form action and redirect to a session page goes through this;
    /static/... does not (static files stay at the root)."""
    app = getattr(app_or_request, "app", app_or_request)
    path = str(path)
    if path and not path.startswith("/"):
        raise ValueError("path must start with /")
    return str(getattr(app.state, "prefix", "") or "") + path


def redirect(request, path: str, status: int = 303) -> RedirectResponse:
    """A redirect to a session page (after a POST always 303 to a GET)."""
    return RedirectResponse(url(request, path), status_code=status)


def make_environment(app=None) -> jinja2.Environment:
    """Autoescape for everything. A template never marks anything as safe (a test looks for that). With app, the global
    url(path) gives the address of a session page of that server."""
    # auto_reload off: a running app keeps the templates it started with. Its code is loaded once; a template changed
    # on disk meanwhile (an update while the app is open) would ask that old code for values it does not have
    # (first real start, 2026-11-27: "'model_choices' is undefined").
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(TEMPLATES), autoescape=True, undefined=jinja2.StrictUndefined,
                             auto_reload=False)
    env.globals["t"] = t
    env.globals["url"] = (lambda path: url(app, path)) if app is not None else (lambda path: str(path))
    # demonstration mode (serve --replay): every page says so (base.html)
    env.globals["demo"] = (lambda: getattr(app.state.config, "replay", None) is not None) if app is not None else (lambda: False)
    return env


def _state(scope: dict) -> dict:
    return scope.get("state") or {}


def render(request, template: str, status: int = 200, **context) -> HTMLResponse:
    """A page of the app. The form token of the session is `csrf` in every template (a hidden field _csrf, or the meta tag)."""
    state = request.scope.get("state") or {}
    cfg = request.app.state.config
    values = {"csrf": state.get("csrf", ""), "workspace": cfg.workspace, "project": None, "division": None,
              "lang": i18n.current()}
    values.update(context)
    html = request.app.state.jinja.get_template(template).render(**values)
    return HTMLResponse(html, status_code=status)


def error_response(app, scope: dict, status: int, error_id: str | None = None) -> HTMLResponse:
    code = status if status in KNOWN_ERRORS else None
    message = t(f"error.{status}") if code else t("error.other")
    html = app.state.jinja.get_template("error.html").render(
        csrf=_state(scope).get("csrf", ""), workspace=app.state.config.workspace, project=None, division=None, lang=i18n.current(),
        status=status, message=message, error_id=error_id)
    return HTMLResponse(html, status_code=status)


def log_unexpected(app, exc: BaseException) -> str:
    """A short id for the person; the traceback goes to the log under that id and never to the browser."""
    error_id = uuid.uuid4().hex[:8]
    LOG.error("Fehler %s\n%s", error_id, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    return error_id


def unexpected_error(app, scope: dict, exc: BaseException) -> HTMLResponse:
    return error_response(app, scope, 500, error_id=log_unexpected(app, exc))
