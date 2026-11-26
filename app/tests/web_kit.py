"""Helpers for the tests of the local web server: an app with a controllable clock, and a signed-in client."""

from __future__ import annotations

import warnings

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"

warnings.filterwarnings("ignore", message=".*httpx.*")


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def url(app, path: str) -> str:
    """The address of a session page of this app (the same rule as pages.url: the server's prefix plus path)."""
    return str(getattr(app.state, "prefix", "") or "") + path


def make_app(workspace=None, clock=None, **options):
    from bam_app.web import server
    config = server.Config(port=PORT, launch_key="launch-key-for-tests", server_secret=b"secret-for-tests",
                           workspace=workspace, clock=clock or Clock(), **options)
    return server.create_app(config)


def client(app, **kwargs):
    from fastapi.testclient import TestClient
    return TestClient(app, base_url=BASE, **kwargs)


def sign_in(app, c) -> str:
    """Enter with a fresh ticket; returns the form token of the new session."""
    r = c.get(f"/enter?ticket={app.state.gate.new_ticket()}", follow_redirects=False)
    assert r.status_code == 303, r.text
    return app.state.gate.csrf_for(c.cookies.get("bam_session"))


def signed_in(workspace=None, clock=None, **options):
    app = make_app(workspace, clock, **options)
    c = client(app)
    return app, c, sign_in(app, c)
