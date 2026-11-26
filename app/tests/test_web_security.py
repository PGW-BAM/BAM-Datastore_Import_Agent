"""The protection of the local server: each rule has a test that performs the attack."""

from __future__ import annotations

import asyncio
import logging
import re

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi import Request                      # noqa: E402
from starlette.responses import Response         # noqa: E402

from bam_app.web import security                 # noqa: E402
from bam_app.web.security import form, sandboxed_document   # noqa: E402
import web_kit                                   # noqa: E402
from web_kit import BASE, PORT, Clock, launch_headers, make_app, sign_in, url   # noqa: E402

LAUNCH_KEY = "launch-key-for-tests"
OPEN_ROUTES = {"/enter", "/launch", "/static/{name:path}", "/r/{token}"}       # /r/: review pages, sandboxed (see below)
FORM = {"content-type": "application/x-www-form-urlencoded"}


def client(app, **kwargs):
    """A client that puts the prefix before the paths of session pages (see web_kit); tests about the prefix itself use
    web_kit.client(app) with explicit paths."""
    return web_kit.client(app, prefixed=True, **kwargs)


def signed_in(*args, **kwargs):
    return web_kit.signed_in(*args, prefixed=True, **kwargs)


def add_test_routes(app):
    """Routes that exist only in tests: a form echo, an error, a sandboxed document, a route with a weak policy."""
    async def echo(request: Request):
        return Response(repr(sorted((await form(request)).items())))

    async def boom():
        raise RuntimeError("geheimer Inhalt sk-12345")

    async def doc():
        return sandboxed_document("<p>erzeugte Seite</p><script>1</script>")

    async def weak():
        return Response("x", headers={"Content-Security-Policy": "default-src *", "X-Frame-Options": "ALLOWALL",
                                      "Cache-Control": "public"})

    app.add_api_route(url(app, "/t/form"), echo, methods=["POST"])
    app.add_api_route(url(app, "/t/boom"), boom, methods=["GET"])
    app.add_api_route(url(app, "/t/doc"), doc, methods=["GET"])
    app.add_api_route(url(app, "/t/weak"), weak, methods=["GET"])


@pytest.fixture
def ctx():
    app, c, token = signed_in()
    add_test_routes(app)
    return app, c, token


# --- Host (DNS rebinding) -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["evil.example", f"evil.example:{PORT}", "127.0.0.1", "127.0.0.1:9999",
                                  f"127.0.0.1:{PORT}.evil.example", f"localhost.evil.example:{PORT}", "[::1]:%d" % PORT, ""])
@pytest.mark.parametrize("path", ["/", "/static/app.css", "/enter?ticket=x", "/gibt-es-nicht"])
def test_foreign_host_is_refused_before_anything_else(ctx, host, path):
    app, c, token = ctx
    r = c.get(path, headers={"Host": host})            # even with a valid session cookie
    assert r.status_code == 421
    assert "set-cookie" not in r.headers


def test_only_the_numeric_address_is_the_own_host(ctx):
    """localhost may resolve to [::1] in a browser, where another process can hold the same port."""
    app, c, token = ctx
    assert c.get("/static/app.css", headers={"Host": f"127.0.0.1:{PORT}"}).status_code == 200
    assert c.get("/static/app.css", headers={"Host": f"localhost:{PORT}"}).status_code == 421
    assert c.post("/puls", headers={"X-CSRF": token, "Origin": f"http://localhost:{PORT}"}).status_code == 403


def test_foreign_host_is_refused_for_posts_too(ctx):
    app, c, token = ctx
    r = c.post("/launch", headers={"Host": "evil.example", **launch_headers()})
    assert r.status_code == 421


# --- the session --------------------------------------------------------------------------------------------------

def routes_outside_the_allowlist(app):
    found = []

    def walk(routes, prefix=""):
        for route in routes:
            nested = getattr(route, "original_router", None)       # FastAPI wraps an included router
            if nested is not None:
                walk(nested.routes, prefix + route.include_context.prefix)
                continue
            path = getattr(route, "path", None)
            assert path is not None, f"a route this test cannot read: {route!r}"
            if path in OPEN_ROUTES:
                continue
            for method in sorted(getattr(route, "methods", None) or {"GET"}):
                found.append((method, re.sub(r"\{[^}]*\}", "x", prefix + path)))

    walk(app.routes)
    return found


def test_every_route_outside_the_allowlist_refuses_a_request_without_cookie():
    app = make_app()
    add_test_routes(app)
    c = web_kit.client(app)
    todo = routes_outside_the_allowlist(app)
    p = app.state.prefix
    assert ("GET", p + "/") in todo and ("POST", p + "/beenden") in todo and ("POST", p + "/puls") in todo     # not empty
    assert all(path.startswith(p + "/") for _, path in todo), "a session route outside the prefix"
    for method, path in todo:
        r = c.request(method, path)
        assert r.status_code == 401, (method, path)
        assert "Bitte starten Sie die App über die Startdatei neu." in r.text or method == "HEAD"
        assert "set-cookie" not in r.headers


def test_unknown_paths_without_cookie_are_401_not_404():
    c = client(make_app())
    assert c.get("/gibt-es-nicht").status_code == 401
    assert c.get("/docs").status_code == 401
    assert c.get("/openapi.json").status_code == 401


def test_a_wrong_or_forged_cookie_is_no_session(ctx):
    app, c, token = ctx
    other = client(app)
    for value in ("", "x", "a" * 43, c.cookies.get("bam_session") + "x"):
        other.cookies.set("bam_session", value)
        assert other.get("/").status_code == 401


def test_a_session_of_another_server_is_no_session(ctx):
    app, c, token = ctx
    app2 = make_app()
    other = client(app2)
    other.cookies.set("bam_session", c.cookies.get("bam_session"))
    assert other.get("/").status_code == 401


def test_the_session_cookie_has_its_attributes():
    app = make_app()
    c = client(app)
    r = c.get(f"/enter?ticket={app.state.gate.new_ticket()}", follow_redirects=False)
    p = app.state.prefix
    assert r.status_code == 303 and r.headers["location"] == p + "/"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("bam_session=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and f"Path={p}/" in cookie    # not Path=/
    assert len(cookie.split("=", 1)[1].split(";")[0]) >= 43            # 32 random bytes, urlsafe
    assert c.get("/", follow_redirects=False).status_code in (200, 303)


# --- the random prefix: a cookie of 127.0.0.1 is sent to every local port, so it must be of no use elsewhere ------------

def test_the_prefix_is_random_per_start_and_long():
    a, b = make_app(), make_app()
    assert re.fullmatch(r"/s/[A-Za-z0-9_-]{22,}", a.state.prefix) and a.state.prefix != b.state.prefix


def test_a_valid_cookie_on_a_root_path_or_a_wrong_prefix_is_refused(ctx):
    app, c, token = ctx
    plain = web_kit.client(app)
    plain.cookies.set("bam_session", c.cookies.get("bam_session"))          # the cookie, presented everywhere
    p = app.state.prefix
    for path in ("/", "/puls", "/einrichtung", "/ki", "/muster", "/beenden", "/s/falsch/", "/s/falsch/puls", p, p[:-1] + "x/",
                 "/s/" + p.split("/")[2], "//" + p[1:] + "/"):
        r = plain.request("GET", path, follow_redirects=False)
        assert r.status_code == 401, path
        assert "Bitte starten Sie die App" in r.text and 'name="csrf" content=""' in r.text
        r = plain.request("POST", path, headers={"X-CSRF": token}, follow_redirects=False)
        assert r.status_code == 401, path
    assert plain.get(p + "/puls").status_code == 405                       # under the prefix the same cookie works
    assert plain.post(p + "/puls", headers={"X-CSRF": token}).status_code == 204


def test_the_cookie_is_only_sent_below_the_prefix(ctx):
    app, c, token = ctx
    plain = web_kit.client(app)
    sign_in(app, plain)
    path = [ck.path for ck in plain.cookies.jar if ck.name == "bam_session"]
    assert path == [app.state.prefix + "/"]
    # a browser (here: the cookie jar) does not send it to the root
    assert "cookie" not in plain.build_request("GET", "/static/app.css").headers
    assert "cookie" in plain.build_request("GET", app.state.prefix + "/").headers


def test_open_paths_never_show_the_prefix(ctx):
    app, c, token = ctx
    p = app.state.prefix
    token_part = p.split("/")[2]
    plain = web_kit.client(app)
    seen = [plain.get("/static/app.css"), plain.get("/static/app.js"), plain.get("/static/gibt-es-nicht"),
            plain.get("/enter?ticket=falsch"), plain.get("/"), plain.get("/gibt-es-nicht"), plain.get("/ping"),
            plain.post("/launch", headers=launch_headers()), plain.post("/launch"), plain.get("/launch")]
    for r in seen:
        blob = r.text + "".join(f"{k}: {v}" for k, v in r.headers.items())
        assert token_part not in blob, r.request.url
    assert seen[4].status_code == 401 and seen[6].status_code == 401           # /ping is gone
    # the page under the prefix is of course allowed to know it, and it is the only place besides /enter's redirect
    assert token_part in c.get("/").text


# --- /r/<token>: the review pages, outside the prefix and always sandboxed ---------------------------------------------

def _with_cookie(c) -> dict:
    """The session cookie sent by hand (the browser would not send it to /r/: it is scoped to the prefix)."""
    return {"Cookie": f"{security.SESSION_COOKIE}={c.cookies.get(security.SESSION_COOKIE)}"}


def _assert_sandboxed(r):
    assert r.headers["content-security-policy"] == security.SANDBOX_CSP, r.request.url
    assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["cache-control"] == "no-store"
    for name, value in security.COMMON_HEADERS.items():
        assert r.headers[name] == value


@pytest.mark.parametrize("path", ["/r/" + "x" * 43, "/r/kurz", "/r/", "/r/a/b", "/r/" + "x" * 200, "/r/%2e%2e"])
def test_an_unknown_review_token_is_a_bare_404_in_the_sandbox_policy(ctx, path):
    app, c, token = ctx
    r = web_kit.client(app).get(path)
    assert r.status_code == 404 and 'class="kopf"' not in r.text and r.text == ""
    _assert_sandboxed(r)


def test_no_answer_under_r_names_the_prefix_and_a_session_cookie_changes_nothing(ctx, monkeypatch):
    from bam_app.web import views_projekt
    app, c, token = ctx
    stored = app.state.review_docs.put("neu", 1, "<p>Prüfseite</p>")
    monkeypatch.setattr(views_projekt, "_open_freigabe", lambda view: {"seq": 1})
    part = app.state.prefix.split("/")[2]
    plain = web_kit.client(app)
    answers = [plain.get(f"/r/{stored}"), plain.get(f"/r/{stored}", headers=_with_cookie(c)), plain.get("/r/" + "y" * 43),
               plain.get("/r/" + "y" * 43, headers=_with_cookie(c)), plain.head(f"/r/{stored}")]
    assert answers[0].status_code == answers[1].status_code == 200 and answers[0].text == answers[1].text
    assert "Prüfseite" in answers[0].text and answers[4].status_code == 200 and answers[4].text == ""
    for r in answers:
        _assert_sandboxed(r)
        assert part not in r.text + "".join(f"{k}: {v}" for k, v in r.headers.items())
        assert "set-cookie" not in r.headers


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "OPTIONS"])
def test_only_get_and_head_reach_a_review_page(ctx, method):
    app, c, token = ctx
    stored = app.state.review_docs.put("neu", 1, "<p>x</p>")
    r = web_kit.client(app).request(method, f"/r/{stored}", headers={"X-CSRF": token, **_with_cookie(c)}, content=b"a=1")
    assert r.status_code in (403, 405) and "Prüfseite" not in r.text and 'class="kopf"' not in r.text
    _assert_sandboxed(r)


def test_the_pages_of_the_app_and_its_links_live_below_the_prefix(ctx):
    app, c, token = ctx
    p = app.state.prefix
    html = c.get("/muster").text
    assert f'content="{p}"' in html
    for link in re.findall(r"""(?:href|action)=["']([^"']+)["']""", html):
        assert link.startswith((p + "/", "/static/", "#", "http")) or link in (p, "data:,"), link     # data:, the empty icon


def test_a_second_server_has_another_prefix_and_its_cookie_does_not_fit(ctx):
    app, c, token = ctx
    other = make_app()
    assert other.state.prefix != app.state.prefix
    plain = web_kit.client(other)
    plain.cookies.set("bam_session", c.cookies.get("bam_session"))
    assert plain.get(app.state.prefix + "/muster").status_code == 401


# --- the ticket ---------------------------------------------------------------------------------------------------

def test_a_ticket_works_once():
    app = make_app()
    ticket = app.state.gate.new_ticket()
    first = client(app).get(f"/enter?ticket={ticket}", follow_redirects=False)
    second = client(app)
    r = second.get(f"/enter?ticket={ticket}", follow_redirects=False)
    assert first.status_code == 303
    assert r.status_code == 401 and "set-cookie" not in r.headers
    assert "Bitte starten Sie die App" in r.text
    assert second.get("/").status_code == 401


def test_an_expired_ticket_is_refused():
    clock = Clock()
    app = make_app(clock=clock)
    ticket = app.state.gate.new_ticket()
    clock.now += 61
    r = client(app).get(f"/enter?ticket={ticket}", follow_redirects=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_a_ticket_just_before_its_end_is_valid():
    clock = Clock()
    app = make_app(clock=clock)
    ticket = app.state.gate.new_ticket()
    clock.now += 59
    assert client(app).get(f"/enter?ticket={ticket}", follow_redirects=False).status_code == 303


@pytest.mark.parametrize("query", ["", "?ticket=", "?ticket=falsch", "?ticket=a&ticket=b", "?x=1"])
def test_wrong_or_missing_tickets_are_refused(query):
    app = make_app()
    app.state.gate.new_ticket()
    r = client(app).get("/enter" + query, follow_redirects=False)
    assert r.status_code == 401 and "set-cookie" not in r.headers


def test_a_failed_attempt_does_not_use_up_other_tickets():
    app = make_app()
    ticket = app.state.gate.new_ticket()
    assert client(app).get("/enter?ticket=falsch").status_code == 401
    assert client(app).get(f"/enter?ticket={ticket}", follow_redirects=False).status_code == 303


def test_secrets_are_compared_in_constant_time(monkeypatch):
    calls = []
    real = security.hmac.compare_digest
    monkeypatch.setattr(security.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    app, c, token = signed_in()
    c.post("/launch", headers=launch_headers())
    c.post("/puls", headers={"X-CSRF": token})
    assert len(calls) >= 4          # ticket, session (twice: both requests), launch proof, form token


# --- /launch: mutual proof, the key itself is never sent ------------------------------------------------------------------

def test_launch_with_the_proof_gives_a_ticket_that_enters_and_proves_the_server():
    app = make_app()
    c = client(app)
    r = c.post("/launch", headers=launch_headers("a" * 22))
    assert r.status_code == 200
    ticket, proof = r.json()["ticket"], r.json()["proof"]
    assert proof == security.launch_server_proof(LAUNCH_KEY, "a" * 22, ticket)        # only the key's holder can say this
    assert proof != security.launch_server_proof(LAUNCH_KEY, "b" * 22, ticket)
    assert LAUNCH_KEY not in r.text
    assert c.get(f"/enter?ticket={ticket}", follow_redirects=False).status_code == 303


def test_the_client_and_the_server_proofs_differ_in_kind():
    assert security.launch_client_proof("k", "n" * 22, 5) != security.launch_server_proof("k", "n" * 22, "")


def _now():
    """The injected wall clock of the gate (web_kit.make_app): no real time takes part in a comparison."""
    return int(web_kit.WALL)


WRONG_PROOFS = {
    "nothing": lambda: {},
    "the key itself": lambda: {"X-Launch-Key": LAUNCH_KEY},
    "nonce only": lambda: {"X-Launch-Nonce": "n" * 22},
    "no time": lambda: {k: v for k, v in launch_headers().items() if k != "X-Launch-Time"},
    "no proof": lambda: {k: v for k, v in launch_headers().items() if k != "X-Launch-Proof"},
    "bad proof": lambda: {**launch_headers(), "X-Launch-Proof": "falsch"},
    "proof of another nonce": lambda: {**launch_headers(), "X-Launch-Proof": security.launch_client_proof(LAUNCH_KEY, "m" * 22, _now())},
    "proof of another time": lambda: {**launch_headers(), "X-Launch-Proof": security.launch_client_proof(LAUNCH_KEY, "n" * 22, _now() - 1)},
    "short nonce": lambda: launch_headers("kurz"),
    "other key": lambda: launch_headers(key="anderer"),
    "time not a number": lambda: {**launch_headers(), "X-Launch-Time": "heute"},
    "time too long": lambda: {**launch_headers(), "X-Launch-Time": "9" * 40},
    "time 61 s ago": lambda: launch_headers(stamp=_now() - 61),
    "time 61 s ahead": lambda: launch_headers(stamp=_now() + 61),
}


@pytest.mark.parametrize("name", list(WRONG_PROOFS))
def test_launch_with_a_wrong_proof_is_refused(name):
    app = make_app()
    r = client(app).post("/launch", headers=WRONG_PROOFS[name]())
    assert r.status_code == 403
    assert "ticket" not in r.text
    assert app.state.gate._tickets == []


def test_a_time_within_a_minute_is_accepted():
    app = make_app()
    c = client(app)
    assert c.post("/launch", headers=launch_headers("p" * 22, stamp=_now() - 50)).status_code == 200
    assert c.post("/launch", headers=launch_headers("q" * 22, stamp=_now() + 50)).status_code == 200


def test_a_nonce_works_once():
    app = make_app()
    c = client(app)
    assert c.post("/launch", headers=launch_headers("r" * 22)).status_code == 200
    assert c.post("/launch", headers=launch_headers("r" * 22)).status_code == 403      # a replayed request gets nothing
    assert c.post("/launch", headers=launch_headers("s" * 22)).status_code == 200


def test_a_recorded_launch_cannot_be_replayed_after_many_more_launches():
    """The nonce memory is bound to time, not to a count: flooding it with launches does not make an old one valid again."""
    app = make_app()
    gate = app.state.gate
    now = [1_000_000.0]
    gate.wall = lambda: now[0]
    c = client(app)
    recorded = launch_headers("old" * 8, stamp=int(now[0]))
    assert c.post("/launch", headers=recorded).status_code == 200
    accepted = 0
    for i in range(1100):
        accepted += c.post("/launch", headers=launch_headers(f"n{i:05d}" * 3, stamp=int(now[0]))).status_code == 200
    assert accepted == 999                                          # the memory is capped: when it is full, launches are refused
    assert c.post("/launch", headers=recorded).status_code == 403    # and the old one is never pushed out to be valid again
    assert len(gate._nonces) == 1000
    now[0] += 61                                                                    # later the old stamp is too old by itself
    assert c.post("/launch", headers=recorded).status_code == 403


def test_nonces_are_forgotten_by_time_not_by_count():
    app = make_app()
    gate = app.state.gate
    now = [1_000_000.0]
    gate.wall = lambda: now[0]
    c = client(app)
    c.post("/launch", headers=launch_headers("a" * 22, stamp=int(now[0])))
    assert len(gate._nonces) == 1
    now[0] += 121
    c.post("/launch", headers=launch_headers("b" * 22, stamp=int(now[0])))
    assert len(gate._nonces) == 1                                                   # the first one expired after 120 s


def test_launch_with_a_foreign_origin_is_refused_even_with_the_proof():
    app = make_app()
    for i, origin in enumerate(("https://evil.example", "http://127.0.0.1:1", "null", "http://localhost")):
        r = client(app).post("/launch", headers={**launch_headers(f"o{i}" * 11), "Origin": origin})
        assert r.status_code == 403, origin
    assert app.state.gate._tickets == []


def test_launch_with_a_cross_site_fetch_is_refused():
    app = make_app()
    r = client(app).post("/launch", headers={**launch_headers(), "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_launch_does_not_work_as_a_get():
    assert client(make_app()).get("/launch", headers=launch_headers()).status_code == 405


# --- Origin, Sec-Fetch-Site, form token --------------------------------------------------------------------------

@pytest.mark.parametrize("origin", ["https://evil.example", "http://evil.example", f"http://127.0.0.1:{PORT + 1}", "null",
                                    f"https://127.0.0.1:{PORT}", f"http://127.0.0.1:{PORT}.evil.example", "http://localhost"])
def test_a_post_with_a_foreign_origin_is_refused(ctx, origin):
    app, c, token = ctx
    before = app.state.last_pulse
    app.state.config.clock = lambda: before + 5
    r = c.post("/puls", headers={"X-CSRF": token, "Origin": origin})
    assert r.status_code == 403
    assert app.state.last_pulse == before            # nothing happened


@pytest.mark.parametrize("origin", [BASE])
def test_a_post_with_the_own_origin_passes(ctx, origin):
    app, c, token = ctx
    assert c.post("/puls", headers={"X-CSRF": token, "Origin": origin}).status_code == 204


@pytest.mark.parametrize("site", ["cross-site", "same-site", "", "bogus"])
def test_a_post_with_another_fetch_site_is_refused(ctx, site):
    app, c, token = ctx
    assert c.post("/puls", headers={"X-CSRF": token, "Sec-Fetch-Site": site}).status_code == 403


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_a_post_with_a_same_origin_fetch_site_passes(ctx, site):
    app, c, token = ctx
    assert c.post("/puls", headers={"X-CSRF": token, "Sec-Fetch-Site": site}).status_code == 204


def test_a_post_without_a_form_token_is_refused(ctx):
    app, c, token = ctx
    assert c.post("/puls").status_code == 403
    assert c.post("/t/form", content=b"a=1", headers=FORM).status_code == 403
    assert c.post("/beenden").status_code == 403


def test_a_post_with_a_wrong_form_token_is_refused(ctx):
    app, c, token = ctx
    for wrong in ("", "x", token[:-1], token + "0", token.upper() if token != token.upper() else "0" * 64):
        assert c.post("/puls", headers={"X-CSRF": wrong}).status_code == 403, wrong
        assert c.post("/t/form", content=f"_csrf={wrong}&a=1".encode(), headers=FORM).status_code == 403, wrong


def test_the_token_of_another_session_is_wrong(ctx):
    app, c, token = ctx
    c2 = client(app)
    token2 = sign_in(app, c2)
    assert token != token2
    assert c.post("/puls", headers={"X-CSRF": token2}).status_code == 403
    assert c2.post("/puls", headers={"X-CSRF": token2}).status_code == 204


def test_the_token_works_as_header_and_as_form_field(ctx):
    app, c, token = ctx
    assert c.post("/puls", headers={"X-CSRF": token}).status_code == 204
    r = c.post("/t/form", content=f"_csrf={token}&a=1".encode(), headers=FORM)
    assert r.status_code == 200 and r.text == "[('a', '1')]"          # the token is not part of the fields


def test_a_post_without_session_is_401_before_the_token_matters():
    c = client(make_app())
    assert c.post("/puls", headers={"X-CSRF": "x"}).status_code == 401


def test_get_never_needs_a_token_and_changes_nothing(ctx):
    app, c, token = ctx
    before = app.state.last_pulse
    assert c.get("/").status_code == 200
    assert c.get("/puls").status_code == 405
    assert app.state.last_pulse == before and not app.state.stopping


def test_a_cross_site_form_post_from_another_page_fails_in_every_layer(ctx):
    """What a page on another site can do: an auto-submitted form. The browser adds Origin and Sec-Fetch-Site, and (SameSite
    Strict) no cookie. Each of these alone ends it."""
    app, c, token = ctx
    attacker = client(app)                                     # no cookie
    r = attacker.post("/beenden", content=b"_csrf=x", headers={**FORM, "Origin": "https://evil.example",
                                                                 "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403 and not app.state.stopping
    r = c.post("/beenden", content=b"", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and not app.state.stopping


# --- headers --------------------------------------------------------------------------------------------------------

EXPECTED = {
    "content-security-policy": ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
                                "connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "x-frame-options": "DENY",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


def assert_headers(r, cache="no-store"):
    for name, value in EXPECTED.items():
        assert r.headers.get(name) == value, name
    if cache:
        assert r.headers.get("cache-control") == cache
    assert "x-bam-sandboxed" not in r.headers


def test_headers_on_normal_pages(ctx):
    app, c, token = ctx
    for r in (c.get("/", follow_redirects=False), c.get("/muster"), c.post("/puls", headers={"X-CSRF": token}),
              c.post("/launch", headers=launch_headers())):
        assert_headers(r)


def test_headers_on_error_pages(ctx):
    app, c, token = ctx
    assert_headers(c.get("/gibt-es-nicht"))                                             # 404
    assert_headers(c.post("/puls"))                                                     # 403
    assert_headers(c.delete("/", headers={"X-CSRF": token}))                            # 405
    assert_headers(client(app).get("/"))                                                # 401
    assert_headers(c.get("/", headers={"Host": "evil.example"}))                        # 421
    assert_headers(c.post("/puls", headers={"X-CSRF": token}, content=b"x" * (security.MAX_BODY + 1)))   # 413
    assert_headers(c.get("/t/boom"))                                                    # 500
    assert_headers(client(app).get("/enter?ticket=falsch"))                            # 401 from /enter


def test_static_files_have_the_headers_and_may_be_cached(ctx):
    app, c, token = ctx
    for name, kind in (("app.css", "text/css"), ("app.js", "text/javascript"), ("bam_tokens.css", "text/css")):
        r = c.get(f"/static/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith(kind), name
        assert_headers(r, cache=None)
        assert "no-store" not in r.headers["cache-control"]
    # also without a session: the 401 page needs its stylesheet
    assert client(app).get("/static/app.css").status_code == 200
    assert_headers(c.get("/static/gibt-es-nicht.css"), cache=None)


def test_static_cannot_leave_its_folder(ctx):
    app, c, token = ctx
    for path in ("/static/../server.py", "/static/..%2fserver.py", "/static/%2e%2e/server.py", "/static/..\\server.py",
                 "/static/templates/base.html", "/static/"):
        assert c.get(path).status_code in (401, 404, 405), path          # 401: the client resolved ".." to a path outside the prefix


def test_a_route_cannot_weaken_the_headers(ctx):
    app, c, token = ctx
    r = c.get("/t/weak")
    assert r.status_code == 200
    assert_headers(r)                    # the weak policy, the frame option and the cache setting of the route are replaced


# --- the sandboxed document -------------------------------------------------------------------------------------------

def test_the_sandboxed_document_cannot_act_with_the_origin_of_the_app(ctx):
    app, c, token = ctx
    r = c.get("/t/doc")
    assert r.status_code == 200 and "erzeugte Seite" in r.text
    assert r.headers["content-security-policy"] == (
        "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
    assert "allow-same-origin" not in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "SAMEORIGIN"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-type"].startswith("text/html")
    assert "x-bam-sandboxed" not in r.headers
    # a normal page has the other policy: the two cannot be mixed up
    page = c.get("/")
    assert "sandbox" not in page.headers["content-security-policy"] and page.headers["x-frame-options"] == "DENY"


def test_the_sandboxed_document_needs_a_session(ctx):
    app, c, token = ctx
    assert client(app).get("/t/doc").status_code == 401


# --- body ----------------------------------------------------------------------------------------------------------

def test_a_body_over_the_cap_is_refused_with_413(ctx):
    app, c, token = ctx
    cap = security.MAX_BODY
    assert cap == 256 * 1024
    assert c.post("/t/form", content=b"a=" + b"x" * (cap + 1), headers={**FORM, "X-CSRF": token}).status_code == 413
    ok = c.post("/t/form", content=b"a=" + b"x" * (cap - 2), headers={**FORM, "X-CSRF": token})
    assert ok.status_code == 200


def test_a_body_over_the_cap_without_a_length_is_refused_too(ctx):
    app, c, token = ctx

    def chunks():
        for _ in range(40):
            yield b"a=" + b"x" * 10000 + b"&"

    r = c.post("/t/form", content=chunks(), headers={**FORM, "X-CSRF": token})
    assert r.status_code == 413


def raw_call(app, method, path, headers, receive):
    """One request straight into the ASGI app with our own receive(); returns (status, sent messages)."""
    sent = []

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "scheme": "http", "server": ("127.0.0.1", PORT), "client": ("127.0.0.1", 5000), "root_path": "",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]}
    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], sent


class Hang:
    """A receive() that never gets a byte, and counts how often it was asked."""

    def __init__(self):
        self.asked = 0

    async def __call__(self):
        self.asked += 1
        await asyncio.sleep(3600)


def test_no_body_is_read_without_a_session():
    app = make_app()
    hang = Hang()
    status, _ = raw_call(app, "POST", url(app, "/puls"), {"host": f"127.0.0.1:{PORT}", "content-length": "5"}, hang)
    assert status == 401 and hang.asked == 0
    status, _ = raw_call(app, "POST", "/puls", {"host": f"127.0.0.1:{PORT}", "content-length": "5"}, hang)       # outside the prefix
    assert status == 401 and hang.asked == 0


def test_an_oversized_body_with_a_session_is_413_without_reading_it():
    app, c, token = signed_in()
    hang = Hang()
    cookie = f"bam_session={c.cookies.get('bam_session')}"
    status, _ = raw_call(app, "POST", url(app, "/puls"), {"host": f"127.0.0.1:{PORT}", "cookie": cookie, "x-csrf": token,
                                               "content-length": str(security.MAX_BODY + 1)}, hang)
    assert status == 413 and hang.asked == 0


def test_a_body_that_never_arrives_ends_with_408(monkeypatch):
    monkeypatch.setattr(security, "BODY_TIMEOUT", 0.2)
    app, c, token = signed_in()
    cookie = f"bam_session={c.cookies.get('bam_session')}"
    hang = Hang()
    status, _ = raw_call(app, "POST", url(app, "/puls"), {"host": f"127.0.0.1:{PORT}", "cookie": cookie, "x-csrf": token}, hang)
    assert status == 408 and hang.asked == 1
    # the open path /launch caps and times out its body as well
    hang = Hang()
    status, _ = raw_call(app, "POST", "/launch", {"host": f"127.0.0.1:{PORT}", **launch_headers()}, hang)
    assert status == 408
    assert app.state.gate._tickets == []


def test_the_open_launch_path_caps_its_body():
    app = make_app()
    r = client(app).post("/launch", headers=launch_headers(), content=b"x" * (security.MAX_BODY + 1))
    assert r.status_code == 413


# --- the sandbox marker cannot loosen a page ------------------------------------------------------------------------

def test_a_route_that_smuggles_the_marker_only_makes_its_page_stricter(ctx):
    app, c, token = ctx

    async def smuggle():
        return Response("<p>normal</p>", media_type="text/html", headers={security.SANDBOX_MARK: "1"})

    async def smuggle_weak():
        return Response("<p>x</p>", media_type="text/html", headers={security.SANDBOX_MARK: "1", "Content-Security-Policy": "default-src *",
                                                                     "X-Frame-Options": "ALLOWALL", "Cache-Control": "public"})

    app.add_api_route(url(app, "/t/smuggle"), smuggle, methods=["GET"])
    app.add_api_route(url(app, "/t/smuggle-weak"), smuggle_weak, methods=["GET"])
    for path in ("/t/smuggle", "/t/smuggle-weak"):
        r = c.get(path)
        assert r.headers["content-security-policy"] == security.SANDBOX_CSP, path
        assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["cache-control"] == "no-store"
        assert r.headers["x-content-type-options"] == "nosniff" and "x-bam-sandboxed" not in r.headers


def test_the_sandbox_policy_also_forbids_forms_and_base():
    assert "base-uri 'none'" in security.SANDBOX_CSP and "form-action 'none'" in security.SANDBOX_CSP
    assert security.SANDBOX_CSP.startswith("sandbox allow-scripts;")


# --- cookies of other local apps cannot sign the person out ------------------------------------------------------------

PASSED = 405          # GET /puls: past the session check, then "method not allowed" (401 would mean: no session)


def cookie_get(app, header):
    return raw_get(app, url(app, "/puls"), {"host": f"127.0.0.1:{PORT}", "cookie": header})


def raw_get(app, path, headers):
    async def receive():
        return {"type": "http.disconnect"}
    return raw_call(app, "GET", path, headers, receive)[0]


@pytest.mark.parametrize("odd", ['pref={"a":1}', 'a="x', "a=b\\c", "=", "novalue", 'x="y;z"', "a=\x7f", ""])
def test_one_odd_foreign_cookie_does_not_hide_the_session(ctx, odd):
    app, c, token = ctx
    good = c.cookies.get("bam_session")
    assert cookie_get(app, f"{odd}; bam_session={good}") == PASSED
    assert cookie_get(app, f"bam_session={good}; {odd}") == PASSED


def test_two_session_cookies_any_valid_one_counts(ctx):
    app, c, token = ctx
    good = c.cookies.get("bam_session")
    assert cookie_get(app, f"bam_session=fake; bam_session={good}") == PASSED
    assert cookie_get(app, f"bam_session={good}; bam_session=fake") == PASSED
    assert cookie_get(app, "bam_session=fake; bam_session=other") == 401
    assert cookie_get(app, "bam_session=; a=b") == 401


def test_the_form_token_belongs_to_the_valid_session_among_several(ctx):
    app, c, token = ctx
    good = c.cookies.get("bam_session")
    r = c.post("/puls", headers={"X-CSRF": token, "Cookie": f"bam_session=fake; bam_session={good}"})
    assert r.status_code == 204
    r = c.post("/puls", headers={"X-CSRF": token, "Cookie": f"bam_session={good}; bam_session=fake"})
    assert r.status_code == 204


def test_several_cookie_headers_are_all_considered(ctx):
    app, c, token = ctx
    good = c.cookies.get("bam_session")
    async def receive():
        return {"type": "http.disconnect"}
    sent = []

    async def send(m):
        sent.append(m)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "path": url(app, "/puls"), "raw_path": url(app, "/puls").encode(),
             "query_string": b"", "scheme": "http", "server": ("127.0.0.1", PORT), "client": ("127.0.0.1", 5), "root_path": "",
             "headers": [(b"host", f"127.0.0.1:{PORT}".encode()), (b"cookie", b"bam_session=fake"), (b"cookie", f"bam_session={good}".encode())]}
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == PASSED


# --- structure ------------------------------------------------------------------------------------------------------

def test_the_security_middleware_is_the_outermost_one():
    app = make_app()
    assert app.user_middleware[0].cls is security.SecurityMiddleware


# --- form() ------------------------------------------------------------------------------------------------------

def test_form_takes_the_last_value_and_keeps_blanks_and_umlauts(ctx):
    app, c, token = ctx
    r = c.post("/t/form", content="a=1&a=2&b=&c=%C3%BCber+alles&d=x%26y".encode(), headers={**FORM, "X-CSRF": token})
    assert r.text == "[('a', '2'), ('b', ''), ('c', 'über alles'), ('d', 'x&y')]"


def test_form_refuses_bad_utf8_with_400(ctx):
    app, c, token = ctx
    r = c.post("/t/form", content=b"a=%FF%FE", headers={**FORM, "X-CSRF": token})
    assert r.status_code == 400
    r = c.post("/t/form", content=b"a=\xff", headers={**FORM, "X-CSRF": token})
    assert r.status_code == 400


def test_form_refuses_a_flood_of_fields(ctx):
    app, c, token = ctx
    body = "&".join(f"f{i}=1" for i in range(security.MAX_FIELDS + 5)).encode()
    assert c.post("/t/form", content=body, headers={**FORM, "X-CSRF": token}).status_code == 400


# --- unexpected errors ---------------------------------------------------------------------------------------------

def test_an_unexpected_error_shows_an_id_and_logs_the_traceback(ctx, caplog):
    app, c, token = ctx
    with caplog.at_level(logging.ERROR, logger="bam_app.web"):
        r = c.get("/t/boom")
    assert r.status_code == 500
    found = re.search(r"Fehler ([0-9a-f]{8})", r.text)
    assert found
    assert "Traceback" not in r.text and "RuntimeError" not in r.text and "sk-12345" not in r.text and "boom" not in r.text
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    assert found.group(1) in logged and "RuntimeError" in logged and "Traceback" in logged


def test_the_session_survives_an_error(ctx):
    app, c, token = ctx
    c.get("/t/boom")
    assert c.get("/", follow_redirects=False).status_code in (200, 303)


# --- HEAD ------------------------------------------------------------------------------------------------------------

def test_head_answers_like_get_without_a_body(ctx):
    app, c, token = ctx
    got, head = c.get("/muster"), c.head("/muster")
    assert head.status_code == got.status_code == 200 and head.content == b"" and len(got.content) > 100
    assert head.headers["content-type"] == got.headers["content-type"]
    assert_headers(head)
    assert c.head("/puls").status_code == 405                    # a POST-only route: no HEAD
    assert web_kit.client(app).head(url(app, "/muster")).status_code == 401
    assert c.head("/static/app.css").content == b""


# --- masking secrets in the log --------------------------------------------------------------------------------------

def record(message, *args, exc_info=None):
    return logging.LogRecord("bam_app.web", logging.ERROR, __file__, 1, message, args or None, exc_info)


def test_the_log_mask_hides_stored_keys_and_key_value_pairs(keys):
    keys["REQUESTY_API_KEY"] = "sk-requesty-0123456789"
    keys["MISTRAL_API_KEY"] = "kurz"                                  # under 8 characters: not a secret worth masking
    keys["VIBE_MISTRAL_API_KEY"] = "vibe-key-abcdefgh"
    mask = security.SecretMask()
    cases = ["sk-requesty-0123456789", "vibe-key-abcdefgh", "api_key=abc123", "API-KEY: abc123", "token=abc123", "password='ein Wort'",
             'password="zwei Wörter"', "OPENBIS_TOKEN=abc123", "secret = abc123", "key=abc123&x=1"]
    for text in cases:
        rec = record("Fehler %s beim Lesen", text)
        assert mask.filter(rec)
        out = rec.getMessage()
        assert "abc123" not in out and "0123456789" not in out and "abcdefgh" not in out and "ein Wort" not in out \
            and "zwei" not in out, (text, out)
        assert "beim Lesen" in out
    plain = record("Fehler 7f3a im Schritt 4: %s", "kurz")
    mask.filter(plain)
    assert plain.getMessage() == "Fehler 7f3a im Schritt 4: kurz"       # nothing to hide


def test_the_log_mask_hides_secrets_in_the_traceback(keys):
    keys["ANTHROPIC_API_KEY"] = "sk-ant-secret-987654321"
    mask = security.SecretMask()
    try:
        raise ValueError("Antwort von sk-ant-secret-987654321: password=hunter22")
    except ValueError:
        import sys
        rec = record("Fehler %s", "ab12cd34", exc_info=sys.exc_info())
    mask.filter(rec)
    text = logging.Formatter("%(message)s").format(rec)
    assert "ValueError" in text and "Traceback" in text and "ab12cd34" in text
    assert "sk-ant-secret-987654321" not in text and "hunter22" not in text


def test_the_log_mask_knows_the_key_env_of_the_settings(keys):
    from bam_app import settings
    assert settings.save({"api_openai": {"key_env": "MEIN_EIGENER_API_KEY"}}) == []
    keys["MEIN_EIGENER_API_KEY"] = "mein-eigener-wert-1234"
    rec = record("Fehler: %s", "mein-eigener-wert-1234")
    security.SecretMask().filter(rec)
    assert "mein-eigener-wert-1234" not in rec.getMessage()


@pytest.mark.parametrize("text", [
    "{'api_key': 'sk-geheim-123456'}", '{"api_key": "sk-geheim-123456"}', '{"apiKey":"sk-geheim-123456"}',
    "Authorization: Bearer sk-geheim-123456", "authorization=Basic c2stZ2VoZWlt", "Bearer sk-geheim-1234567890abc",
    "OPENAI_API_KEY=sk-geheim-123456", "x-api-key: sk-geheim-123456", "password: sk-geheim-123456",
    "client_secret='sk-geheim-123456'", "access-token=sk-geheim-123456", "url?token=sk-geheim-123456&x=1",
    "headers={'Authorization': 'Bearer sk-geheim-123456'}", "PASSWORD = sk-geheim-123456",
])
def test_the_log_mask_knows_the_usual_shapes(text, keys):
    rec = record("Fehler: %s", text)
    security.SecretMask().filter(rec)
    out = rec.getMessage()
    assert "geheim" not in out and "c2stZ2VoZWlt" not in out, out
    assert out.startswith("Fehler: ")


@pytest.mark.parametrize("text", [
    "KeyError: 'workspace'", "monkey: x", "keyboard=us", "Der Schlüssel fehlt", "tokenizer: fast", "token_count=5", "key_error: 3",
    "ValueError: bad value", "IndexError: 4", "hockey=1", "turkey: 2", "SecretError: nicht gefunden", "TokenException: x",
    "line 12, in <module>", "File \"a.py\", line 3", "a = b", "http://127.0.0.1:5000/x?y=1", "Fehler 7f3a im Schritt 4",
])
def test_the_log_mask_leaves_harmless_text_alone(text, keys):
    rec = record("%s", text)
    security.SecretMask().filter(rec)
    assert rec.getMessage() == text


HOSTILE = {"keykey": "keykey" * 20000, "key=": "key=" * 30000, "key:": "key: " * 30000, "a=": "a=" * 60000, "quotes": "'" * 100000,
           "json": '"key": "' * 15000, "x": "x" * 100000, "long names": ("k" * 70 + "=") * 2000, "bearer": "Bearer " * 20000,
           "equals": "token " + "=" * 100000, "late": " " * 100000 + "key=1"}


@pytest.mark.parametrize("name", list(HOSTILE))
def test_the_log_mask_is_fast_on_hostile_text(name, keys):
    import time
    text = HOSTILE[name]
    mask = security.SecretMask()
    mask.mask("warm")
    started = time.perf_counter()
    out = mask.mask(text)
    assert time.perf_counter() - started < 0.2
    assert len(out) <= 2 * security.SecretMask.LIMIT                         # cut before any search (masks may add a few characters)


def test_the_log_mask_never_breaks_logging(monkeypatch):
    import bam_app.settings as settings
    monkeypatch.setattr(settings, "load", lambda *a, **k: 1 / 0)
    rec = record("Fehler %s", "etwas")
    assert security.SecretMask().filter(rec) and rec.getMessage() == "Fehler etwas"


# --- what a real browser sends (measured with Chromium; the test client sends none of it by itself) -------------------

def test_a_form_post_as_a_browser_navigates_is_accepted(ctx):
    """Under Referrer-Policy: no-referrer the Origin of a form POST is the string "null"; Sec-Fetch-Site says same-origin."""
    app, c, token = ctx
    headers = web_kit.browser_form_headers(app)
    r = c.post("/t/form", content=f"_csrf={token}&a=1".encode(), headers=headers)
    assert r.status_code == 200 and r.text == "[('a', '1')]"
    assert c.post("/t/form", content=b"a=1", headers=headers).status_code == 403                     # no token
    assert client(app).post("/t/form", content=f"_csrf={token}&a=1".encode(), headers=headers).status_code == 401   # no cookie


def test_a_script_request_as_a_browser_sends_it_is_accepted(ctx):
    app, c, token = ctx
    assert c.post("/puls", headers={**web_kit.browser_script_headers(app), "X-CSRF": token}).status_code == 204
    assert c.post("/puls", headers=web_kit.browser_script_headers(app)).status_code == 403            # no token


@pytest.mark.parametrize("name,extra", [
    ("sandboxed frame or file: page", {"Origin": "null", "Sec-Fetch-Site": "cross-site"}),
    ("another local port", {"Origin": "null", "Sec-Fetch-Site": "same-site"}),
    ("null without Sec-Fetch-Site", {"Origin": "null", "Sec-Fetch-Site": None}),
    ("null from a typed address", {"Origin": "null", "Sec-Fetch-Site": "none"}),
    ("foreign origin, cross-site", {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}),
    ("foreign origin claiming same-origin", {"Origin": "https://evil.example", "Sec-Fetch-Site": "same-origin"}),
    ("own origin but cross-site", {"Origin": BASE, "Sec-Fetch-Site": "cross-site"}),
    ("not exactly null", {"Origin": "Null", "Sec-Fetch-Site": "same-origin"}),
])
def test_what_other_origins_send_is_still_refused(ctx, name, extra):
    app, c, token = ctx
    headers = {**web_kit.browser_form_headers(app), **extra}
    headers = {k: v for k, v in headers.items() if v is not None}
    r = c.post("/t/form", content=f"_csrf={token}&a=1".encode(), headers=headers)
    assert r.status_code == 403, name


def test_no_origin_at_all_is_decided_by_cookie_and_token(ctx):
    app, c, token = ctx
    assert c.post("/puls", headers={"X-CSRF": token}).status_code == 204
    assert c.post("/puls", headers={"X-CSRF": token, "Sec-Fetch-Site": "none"}).status_code == 204
    assert c.post("/puls", headers={"X-CSRF": token, "Sec-Fetch-Site": "cross-site"}).status_code == 403
