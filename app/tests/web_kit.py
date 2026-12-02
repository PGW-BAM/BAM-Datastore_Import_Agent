"""Helpers for the tests of the local web server: an app with a controllable clock, and a signed-in client."""

from __future__ import annotations

import warnings

PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"
WALL = 1_700_000_000.0          # the wall clock of the gate in tests (make_app); launch proofs are stamped with it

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
    app = server.create_app(config)
    app.state.gate.wall = lambda: WALL          # no real time in the launch-proof comparison
    return app


def _prefixing_client_class():
    from fastapi.testclient import TestClient

    class PrefixedClient(TestClient):
        """A test client that puts the app's prefix before every path of a session page (not /enter, /launch, /static,
        not a path that already starts with the prefix). For tests about what a page does; a test about the prefix itself
        uses the plain client."""

        def request(self, method, url, *args, **kwargs):
            prefix = self.app.state.prefix
            if isinstance(url, str) and url.startswith("/") and not url.startswith(("/enter", "/launch", "/static/", "/r/", prefix + "/")):
                url = prefix + url
            return super().request(method, url, *args, **kwargs)

    return PrefixedClient


def client(app, prefixed: bool = False, **kwargs):
    from fastapi.testclient import TestClient
    return (_prefixing_client_class() if prefixed else TestClient)(app, base_url=BASE, **kwargs)


def launch_headers(nonce: str = "n" * 22, key: str = "launch-key-for-tests", stamp: int | None = None) -> dict:
    """The headers of a second start asking for a ticket: a nonce, the time and the proof of the key bound to both (the key
    itself is never sent). stamp: seconds since 1970, default the injected wall clock of make_app (WALL)."""
    from bam_app.web import security
    stamp = int(WALL) if stamp is None else stamp
    return {"X-Launch-Nonce": nonce, "X-Launch-Time": str(stamp), "X-Launch-Proof": security.launch_client_proof(key, nonce, stamp)}


def browser_form_headers(app) -> dict:
    """What a real Chromium sends with a form POST that navigates, measured against an echo server. The app answers every
    page with Referrer-Policy: no-referrer, and then the Origin of a non-GET navigation is serialised as the string "null";
    Sec-Fetch-Site says where the request really comes from."""
    return {"Origin": "null", "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document",
            "Sec-Fetch-User": "?1", "Content-Type": "application/x-www-form-urlencoded"}


def browser_script_headers(app) -> dict:
    """What fetch() from a script of the app sends (the pulse): the own Origin and Sec-Fetch-Site: same-origin."""
    return {"Origin": BASE, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}


def sign_in(app, c) -> str:
    """Enter with a fresh ticket (the cookie then belongs to the app's prefix); returns the form token of the new session."""
    r = c.get(f"/enter?ticket={app.state.gate.new_ticket()}", follow_redirects=False)
    assert r.status_code == 303, r.text
    assert r.headers["location"] == url(app, "/")
    return app.state.gate.csrf_for(c.cookies.get("bam_session"))


def signed_in(workspace=None, clock=None, prefixed: bool = False, **options):
    app = make_app(workspace, clock, **options)
    c = client(app, prefixed=prefixed)
    return app, c, sign_in(app, c)
