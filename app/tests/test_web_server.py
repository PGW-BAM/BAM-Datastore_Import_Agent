"""The local server: pages, texts, design rule, lifetime (quit, idle), state file, one instance, no console."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("uvicorn")

from bam_app.web import pages, server, texts     # noqa: E402
import web_kit                                   # noqa: E402
from web_kit import PORT, Clock, make_app, url   # noqa: E402


def client(app, **kwargs):
    """Puts the prefix before the paths of session pages (see web_kit.PrefixedClient)."""
    return web_kit.client(app, prefixed=True, **kwargs)


def signed_in(*args, **kwargs):
    return web_kit.signed_in(*args, prefixed=True, **kwargs)


APP = Path(__file__).resolve().parents[1]
WEB = APP / "bam_app" / "web"
TEMPLATES = sorted((WEB / "templates").glob("*.html"))
STATIC = sorted(p for p in (WEB / "static").rglob("*") if p.is_file())


class Runs:
    """The worker management of a later task, as far as the server knows it."""

    def __init__(self, active=False):
        self._active, self.stopped = active, 0

    def active(self):
        return self._active

    def stop_all(self):
        self.stopped += 1


class Exit:
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


# --- pages ------------------------------------------------------------------------------------------------------------

def test_the_app_has_no_docs_routes():
    app = make_app()
    assert app.docs_url is None and app.redoc_url is None and app.openapi_url is None
    c = client(app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 401


def test_the_start_page_names_the_workspace(tmp_path):
    app, c, token = signed_in(workspace=tmp_path / "Arbeit & <Ordner>")
    r = c.get("/")
    assert r.status_code == 200
    assert "Arbeit &amp; &lt;Ordner&gt;" in r.text and "<Ordner>" not in r.text      # escaped


def test_the_start_page_without_a_workspace_leads_to_the_set_up():
    app, c, token = signed_in()
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/einrichtung")


def test_the_layout_has_header_navigation_footer_and_the_token(tmp_path):
    app, c, token = signed_in(workspace=tmp_path)
    html = c.get("/").text
    assert '<link rel="stylesheet" href="/static/bam_tokens.css">' in html
    assert html.index("/static/bam_tokens.css") < html.index("/static/app.css")
    assert f'<meta name="csrf" content="{token}">' in html and f'<meta name="prefix" content="{app.state.prefix}">' in html
    for link in ("/", "/ki", "/einrichtung"):
        assert f'href="{url(app, link)}"' in html
    assert f'action="{url(app, "/beenden")}"' in html and f'name="_csrf" value="{token}"' in html and "Beenden" in html
    assert 'class="kopf"' in html


def test_the_page_has_a_hidden_banner_for_an_ended_app_and_its_script_handles_failed_pulses(tmp_path):
    app, c, token = signed_in(workspace=tmp_path)
    html = c.get("/").text
    banner = re.search(r'<div id="app-beendet"[^>]*>([^<]*)</div>', html)
    assert banner and " hidden" in banner.group(0) and 'role="alert"' in banner.group(0)
    assert banner.group(1) == texts.t("frame.ended") and "neu" in banner.group(1) and "start_app.bat" in banner.group(1)
    assert 'id="app-beendet"' not in client(app).get("/").text                 # not on the page without a session
    js = (WEB / "static" / "app.js").read_text(encoding="utf-8")
    assert "app-beendet" in js and "failures >= 2" in js and "r.ok" in js and "clearInterval" in js
    assert "banner.hidden = false" in js and "banner.hidden = true" in js          # shown after two failures, hidden by a success
    css = (WEB / "static" / "app.css").read_text(encoding="utf-8")
    assert ".app-beendet[hidden]" in css


@pytest.mark.parametrize("path,status", [("/gibt-es-nicht", 404)])
def test_error_pages_use_the_layout(path, status):
    app, c, token = signed_in()
    r = c.get(path)
    assert r.status_code == status
    assert 'class="kopf"' in r.text and "Diese Seite gibt es nicht." in r.text


def test_all_error_pages_have_a_text_and_the_layout():
    app, c, token = signed_in()
    out = {}
    out[401] = client(app).get("/").text
    out[403] = c.post("/puls").text
    out[404] = c.get("/gibt-es-nicht").text
    out[405] = c.delete("/", headers={"X-CSRF": token}).text
    out[413] = c.post("/puls", headers={"X-CSRF": token}, content=b"x" * (256 * 1024 + 1)).text
    out[421] = c.get("/", headers={"Host": "evil.example"}).text
    out[408] = pages.error_response(app, {}, 408).body.decode()
    for status, html in out.items():
        assert 'class="kopf"' in html and "[error." not in html, status
        assert texts.t(f"error.{status}") in html, status
    assert "[error" not in pages.error_response(app, {}, 418).body.decode()


def test_the_401_page_is_short_german_and_without_navigation():
    html = client(make_app()).get("/").text
    assert "Bitte starten Sie die App über die Startdatei neu." in html
    assert 'action="/beenden"' not in html and 'href="/ki"' not in html


def test_static_files_are_the_ones_of_the_repository():
    app, c, token = signed_in()
    tokens = (server.backend.REPO / "tools" / "bam_tokens.css").read_bytes()
    assert c.get("/static/bam_tokens.css").content == tokens
    assert c.get("/static/app.css").content == (WEB / "static" / "app.css").read_bytes()


# --- texts ------------------------------------------------------------------------------------------------------------

def test_a_missing_text_shows_its_key():
    assert texts.t("gibt.es.nicht") == "[gibt.es.nicht]"
    assert texts.t("start.workspace", path="X") == "Arbeitsordner: X"


def test_every_text_key_in_use_is_in_the_dictionary():
    used = set()
    sources = TEMPLATES + [p for p in WEB.glob("*.py") if p.name != "texts.py"]
    for path in sources:
        used |= set(re.findall(r"""\bt\(\s*["']([A-Za-z0-9_.]+)["']""", path.read_text(encoding="utf-8")))
    assert used, "no text keys found: the pattern is wrong"
    assert used - set(texts.TEXTS) == set()
    for status in pages.KNOWN_ERRORS:
        assert f"error.{status}" in texts.TEXTS


def test_texts_are_german_with_sie_not_du():
    for key, text in texts.TEXTS.items():
        assert not re.search(r"\b(du|dein|deine|dir)\b", text, re.I), key


# --- rules for templates and static files -----------------------------------------------------------------------------

def test_no_template_marks_anything_as_safe():
    for path in list(TEMPLATES) + list(WEB.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*safe\b|Markup\(|\{%-?\s*autoescape\s+false|autoescape\s*=\s*False", text), path.name


def test_the_environment_escapes_everything():
    env = pages.make_environment()
    assert env.from_string("{{ x }}").render(x="<b>&") == "&lt;b&gt;&amp;"


def test_no_inline_scripts_styles_or_event_handlers():
    for path in TEMPLATES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), path.name
        assert not re.search(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", text, re.I), path.name


COLOUR_PATTERNS = [r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b", r"\brgba?\(", r"\bhsla?\(", r"font-family\s*:(?!\s*var\()"]


def colour_or_font_literals(text: str) -> list[str]:
    found = []
    for pattern in COLOUR_PATTERNS:
        found += re.findall(pattern, text)
    return found


def test_the_design_rule_scanner_finds_what_it_should():
    assert colour_or_font_literals("a{color:#fff}") and colour_or_font_literals("a{color:#00AFF0}")
    assert colour_or_font_literals("a{color:rgb(0,0,0)}") and colour_or_font_literals("a{color:rgba(0,0,0,.5)}")
    assert colour_or_font_literals("a{color:hsl(1,2%,3%)}")
    assert colour_or_font_literals("a{font-family:Arial}") and colour_or_font_literals("a{font-family: 'Barlow'}")
    assert not colour_or_font_literals("a{color:var(--fg);font-family:var(--f);border:1px solid var(--line)}")


def test_colours_and_fonts_only_live_in_the_token_file():
    scanned = [p for p in TEMPLATES + STATIC if p.suffix in (".html", ".css", ".js")]
    assert any(p.name == "app.css" for p in scanned) and any(p.name == "base.html" for p in scanned)
    for path in scanned:
        assert colour_or_font_literals(path.read_text(encoding="utf-8")) == [], path.name


def test_no_external_address_in_templates_and_static_files():
    for path in TEMPLATES + STATIC:
        if path.suffix == ".png":       # the logo: an image, no text that could name an address
            continue
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://|//cdn|@import", text), path.name


# --- lifetime: quit and idle ------------------------------------------------------------------------------------------

def test_quit_shows_the_goodbye_page_and_then_stops_the_server_and_the_runs():
    app, c, token = signed_in()
    app.state.runs, app.state.request_exit = Runs(active=True), Exit()
    r = c.post("/beenden", headers={"X-CSRF": token})
    assert r.status_code == 200 and "Die App ist beendet. Sie können dieses Fenster schließen." in r.text
    assert app.state.runs.stopped == 1 and app.state.request_exit.calls == 1


def test_quit_works_without_a_run_management_and_only_once():
    app, c, token = signed_in()
    app.state.request_exit = Exit()
    c.post("/beenden", headers={"X-CSRF": token})
    c.post("/beenden", headers={"X-CSRF": token})
    assert app.state.request_exit.calls == 1


def test_quit_needs_session_and_token():
    app, c, token = signed_in()
    app.state.request_exit = Exit()
    assert c.post("/beenden").status_code == 403
    assert client(app).post("/beenden", headers={"X-CSRF": token}).status_code == 401
    assert app.state.request_exit.calls == 0


def test_the_pulse_is_recorded_with_the_clock():
    clock = Clock()
    app, c, token = signed_in(clock=clock)
    clock.now += 123
    assert c.post("/puls", headers={"X-CSRF": token}).status_code == 204
    assert app.state.last_pulse == clock.now


class Wall:
    """The wall clock of a test: it follows the monotonic clock (advance) unless a test moves it by itself."""

    def __init__(self, now: float = 1_700_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def advance(app, clock, seconds: float, wall=None, step: float = 30.0) -> bool:
    """Let `seconds` pass in steps no longer than the watcher's jump limit, one idle check per step (the watcher does this
    every few seconds). Returns the result of the last check; stops early once it says the server ends."""
    left, result = seconds, False
    while left > 0:
        part = min(step, left)
        clock.now += part
        if wall is not None:
            wall.now += part
        result = app.state.idle_check()
        if result:
            return True
        left -= part
    return result


def test_the_idle_limit_is_a_working_day():
    assert server.IDLE_LIMIT == 12 * 3600 and make_app().state.config.idle_limit == 12 * 3600


def test_the_server_stops_when_there_was_no_pulse_for_the_idle_limit():
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall)
    app.state.request_exit = Exit()
    limit = server.IDLE_LIMIT
    assert advance(app, clock, limit - 60, wall) is False and app.state.request_exit.calls == 0
    assert advance(app, clock, 120, wall) is True and app.state.request_exit.calls == 1


def test_a_pulse_postpones_the_end():
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall)
    app.state.request_exit = Exit()
    limit = server.IDLE_LIMIT
    advance(app, clock, limit / 2, wall)
    c.post("/puls", headers={"X-CSRF": token})
    assert advance(app, clock, limit / 2 + 600, wall) is False                   # the period started again with the pulse
    assert advance(app, clock, limit / 2, wall) is True


def test_the_idle_limit_is_configurable():
    clock, wall = Clock(), Wall()
    app = make_app(clock=clock, wall=wall, idle_limit=30)
    app.state.request_exit = Exit()
    assert advance(app, clock, 31, wall, step=10) is True


def test_a_jump_of_the_clock_starts_the_idle_period_again_instead_of_stopping():
    """The machine slept: the monotonic clock jumps, and the tabs could not pulse. Before the first pulse can arrive the
    watcher must not fire."""
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall)
    app.state.request_exit = Exit()
    limit = server.IDLE_LIMIT
    advance(app, clock, 120, wall)
    clock.now += limit * 2                                      # the machine slept for a day (wall clock follows)
    wall.now += limit * 2
    assert app.state.idle_check() is False and app.state.request_exit.calls == 0
    assert app.state.last_pulse == clock.now                    # the idle period starts again
    assert advance(app, clock, limit - 60, wall) is False
    assert advance(app, clock, 120, wall) is True               # and it ends normally when nobody comes back


def test_a_jump_of_the_wall_clock_alone_does_too():
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall)
    app.state.request_exit = Exit()
    limit = server.IDLE_LIMIT
    advance(app, clock, limit - 100, wall)
    wall.now += 3600                                            # set forward (or the monotonic clock stood still in sleep)
    clock.now += 5
    assert app.state.idle_check() is False and app.state.last_pulse == clock.now
    wall.now -= 7200                                            # set backwards
    clock.now += 5
    assert app.state.idle_check() is False
    assert advance(app, clock, 200, wall) is False              # a whole new period is running


def test_small_steps_are_no_jump():
    clock, wall = Clock(), Wall()
    app = make_app(clock=clock, wall=wall, idle_limit=100)
    app.state.request_exit = Exit()
    assert advance(app, clock, 59, wall, step=5) is False
    assert advance(app, clock, 60, wall, step=5) is True


def test_no_shutdown_while_a_run_is_active():
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall)
    app.state.request_exit, app.state.runs = Exit(), Runs(active=True)
    assert advance(app, clock, server.IDLE_LIMIT + 5000, wall) is False
    assert app.state.request_exit.calls == 0 and app.state.runs.stopped == 0
    app.state.runs._active = False
    assert app.state.idle_check() is True
    assert app.state.request_exit.calls == 1 and app.state.runs.stopped == 1


class BrokenRuns(Runs):
    def active(self):
        raise RuntimeError("kaputt")


def test_a_failing_idle_check_is_logged_and_does_not_stop_anything(caplog):
    clock, wall = Clock(), Wall()
    app, c, token = signed_in(clock=clock, wall=wall, idle_limit=100)
    app.state.request_exit, app.state.runs = Exit(), BrokenRuns()
    with caplog.at_level(logging.ERROR, logger="bam_app.web"):
        assert advance(app, clock, 500, wall) is False
    assert "Leerlauf" in caplog.text and app.state.request_exit.calls == 0 and not app.state.stopping
    app.state.runs = Runs()
    assert advance(app, clock, 30, wall) is True and app.state.request_exit.calls == 1       # the next check works


def test_stop_survives_runs_that_fail(caplog):
    class Failing(Runs):
        def stop_all(self):
            raise RuntimeError("nicht zu beenden")
    app = make_app()
    app.state.request_exit, app.state.runs = Exit(), Failing()
    app.state.stop()
    assert app.state.request_exit.calls == 1


def test_the_watch_task_survives_an_exception_in_a_check():
    import time
    from fastapi.testclient import TestClient
    clock = Clock()
    app = make_app(clock=clock, check_every=0.01, idle_limit=100)
    app.state.request_exit = Exit()
    real, calls = app.state.idle_check, []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("einmalig")
        return real()
    app.state.idle_check = flaky
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}"):
        for _ in range(300):
            if app.state.request_exit.calls:
                break
            clock.now += 20                  # steps below the jump limit: the time of a working watcher
            time.sleep(0.01)
    assert len(calls) >= 3 and app.state.request_exit.calls == 1


def test_the_idle_watch_runs_in_the_lifespan_and_ends_the_server():
    from fastapi.testclient import TestClient
    clock = Clock()
    app = make_app(clock=clock, check_every=0.01, idle_limit=100)
    app.state.request_exit = Exit()
    with TestClient(app, base_url=f"http://127.0.0.1:{PORT}"):
        for _ in range(300):
            if app.state.request_exit.calls:
                break
            import time
            clock.now += 20
            time.sleep(0.01)
    assert app.state.request_exit.calls == 1


# --- state file and one instance --------------------------------------------------------------------------------------

def test_the_state_file_is_written_atomically_and_removed_only_by_its_owner():
    server.write_state(4711, "key")
    data = json.loads(server.STATE_FILE.read_text(encoding="utf-8"))
    assert set(data) == {"pid", "port", "launch_key", "started"}
    assert data["pid"] == os.getpid() and data["port"] == 4711 and data["launch_key"] == "key"
    assert list(server.STATE_FILE.parent.glob("*.tmp")) == []
    server.STATE_FILE.write_text(json.dumps({**data, "pid": data["pid"] + 1}), encoding="utf-8")
    server.remove_state()
    assert server.STATE_FILE.exists()                   # a newer server's file stays
    server.STATE_FILE.write_text(json.dumps(data), encoding="utf-8")
    server.remove_state()
    assert not server.STATE_FILE.exists()
    server.remove_state()                               # no file: no error


def write_foreign_state(pid=4242, port=5555, key="fremd"):
    server.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    server.STATE_FILE.write_text(json.dumps({"pid": pid, "port": port, "launch_key": key, "started": "x"}), encoding="utf-8")


def test_a_running_instance_needs_a_live_process_and_the_proof_of_the_key(monkeypatch):
    assert server.running_instance() is None                       # no file
    write_foreign_state()
    monkeypatch.setattr(server, "_alive", lambda pid: pid == 4242)
    monkeypatch.setattr(server, "_request_ticket", lambda port, key: "T" if (port, key) == (5555, "fremd") else None)
    found = server.running_instance()
    assert found["port"] == 5555 and found["ticket"] == "T"
    monkeypatch.setattr(server, "_alive", lambda pid: False)
    assert server.running_instance() is None                       # the process is gone
    monkeypatch.setattr(server, "_alive", lambda pid: True)
    monkeypatch.setattr(server, "_request_ticket", lambda port, key: None)
    assert server.running_instance() is None                       # alive is not enough: something else holds the port


@pytest.mark.parametrize("content", ["", "kein json", "[]", '{"pid": "1", "port": 5, "launch_key": "k"}',
                                     '{"pid": 1, "port": 0, "launch_key": "k"}', '{"pid": 1, "port": 70000, "launch_key": "k"}',
                                     '{"pid": true, "port": 5, "launch_key": "k"}', '{"pid": 1, "port": 5, "launch_key": ""}',
                                     '{"pid": 1, "port": 5}'])
def test_a_damaged_state_file_is_stale(monkeypatch, content):
    server.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    server.STATE_FILE.write_text(content, encoding="utf-8")
    monkeypatch.setattr(server, "_alive", lambda pid: True)
    monkeypatch.setattr(server, "_request_ticket", lambda port, key: "T")
    assert server.running_instance() is None


def test_a_second_serve_asks_the_first_for_a_ticket_and_opens_the_browser(monkeypatch):
    write_foreign_state(port=5555, key="fremd")
    asked, opened, said = [], [], []
    monkeypatch.setattr(server, "_alive", lambda pid: True)
    monkeypatch.setattr(server, "_request_ticket", lambda port, key: asked.append((port, key)) or "T1")
    monkeypatch.setattr(server, "_open_browser", opened.append)
    monkeypatch.setattr(server.socket, "socket", lambda *a, **k: pytest.fail("a second server must not bind a port"))
    assert server.serve(None, open_browser=True, say=said.append) == 0
    assert asked == [(5555, "fremd")] and opened == ["http://127.0.0.1:5555/enter?ticket=T1"] and said == []
    opened.clear()
    assert server.serve(None, open_browser=False, say=said.append) == 0
    assert opened == [] and said == ["Die App ist erreichbar unter: http://127.0.0.1:5555/enter?ticket=T1"]


class Impostor:
    """Whatever holds the old port after the server of the state file died: it records everything it is sent and answers
    like a server that does not know the key."""

    def __init__(self, answer):
        import http.server
        import threading
        self.received = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                length = int(self.headers.get("content-length") or 0)
                outer.received.append((self.requestline, str(self.headers), self.rfile.read(length)))
                body = json.dumps(answer).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, *a):
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def everything(self) -> str:
        return " ".join(f"{a} {b} {c!r}" for a, b, c in self.received)


class StandInServer:
    """uvicorn.Server that starts nothing: serve() gets as far as its own start-up."""
    instances = []

    def __init__(self, config):
        self.config, self.should_exit = config, False
        type(self).instances.append(self)

    started = False
    outcome = "serves"            # "serves": started; "fails": returns without having started; "raises": an exception

    def run(self, sockets=None):
        import time
        self.sockets = sockets
        if self.outcome == "raises":
            raise RuntimeError("Port nicht nutzbar")
        if self.outcome == "serves":
            self.started = True
            for _ in range(100):                       # the announcement thread has written the state file by now
                if server.STATE_FILE.exists():
                    break
                time.sleep(0.02)
            self.state_while_serving = server.STATE_FILE.exists()


@pytest.fixture(autouse=True)
def _restore_logging():
    """serve() configures the file log of the server (dictConfig): put the loggers back for the tests that follow."""
    names = ("uvicorn", "uvicorn.error", "uvicorn.access", "bam_app.web")
    saved = {n: (list(logging.getLogger(n).handlers), logging.getLogger(n).propagate, logging.getLogger(n).level) for n in names}
    yield
    for n, (handlers, propagate, level) in saved.items():
        log = logging.getLogger(n)
        for h in list(log.handlers):
            if h not in handlers:
                h.close()
        log.handlers[:] = handlers
        log.propagate, log.level = propagate, level


@pytest.mark.parametrize("answer", [{"ticket": "boese", "proof": "falsch"}, {"ticket": "boese"}, {"ticket": "boese", "proof": 5},
                                    "kein objekt", {}, {"ticket": "", "proof": ""}])
def test_what_holds_the_old_port_never_gets_the_key_and_no_browser_opens_at_it(monkeypatch, answer):
    import uvicorn
    key = "GEHEIMER-STARTSCHLUESSEL-4711"
    fake = Impostor(answer)
    try:
        write_foreign_state(port=fake.port, key=key)
        monkeypatch.setattr(server, "_alive", lambda pid: True)          # the pid of the file is "alive" (reused)
        assert server.running_instance() is None
        assert fake.received, "the proof request was never made"
        assert key not in fake.everything() and key.lower() not in fake.everything().lower()
        assert "boese" not in " ".join(server.STATE_FILE.read_text(encoding="utf-8").split())
        # and serve() starts its own server instead, opening the browser there, never at the impostor
        opened = []
        monkeypatch.setattr(uvicorn, "Server", StandInServer)
        monkeypatch.setattr(server, "_open_browser", opened.append)
        assert server.serve(None, open_browser=True, say=lambda s: None) == 0
        assert len(opened) == 1 and f":{fake.port}/" not in opened[0]
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+/enter\?ticket=\S+", opened[0])
        assert key not in fake.everything()
    finally:
        fake.close()


def _start(monkeypatch, outcome):
    import uvicorn
    opened, said = [], []

    class Server(StandInServer):
        pass
    Server.outcome = outcome
    Server.instances = []
    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr(server, "_open_browser", opened.append)
    return Server, opened, said


def test_a_started_server_writes_the_state_file_and_opens_the_browser_and_exits_0(monkeypatch):
    Server, opened, said = _start(monkeypatch, "serves")
    assert server.serve(None, open_browser=True, say=said.append) == 0
    assert Server.instances[0].state_while_serving is True               # written once it served
    assert len(opened) == 1 and re.fullmatch(r"http://127\.0\.0\.1:\d+/enter\?ticket=\S+", opened[0])
    assert not server.STATE_FILE.exists()                                # and removed at the end


def test_a_server_that_did_not_start_leaves_no_state_file_opens_no_browser_and_fails(monkeypatch):
    Server, opened, said = _start(monkeypatch, "fails")
    assert server.serve(None, open_browser=True, say=said.append) == 1   # the launcher reads 0 as "already running"
    assert opened == [] and not server.STATE_FILE.exists() and said
    log = server.LOG_FILE.read_text(encoding="utf-8")
    assert "nicht gestartet" in log


def test_a_server_whose_run_raises_fails_with_a_logged_reason(monkeypatch):
    Server, opened, said = _start(monkeypatch, "raises")
    assert server.serve(None, open_browser=True, say=said.append) == 1
    assert opened == [] and not server.STATE_FILE.exists()
    assert "Port nicht nutzbar" in server.LOG_FILE.read_text(encoding="utf-8")


def test_a_failure_before_uvicorn_lands_in_the_log_and_fails(monkeypatch):
    """The file log is set up at the very top: an exception in settings or create_app is in server.log too."""
    _start(monkeypatch, "serves")
    monkeypatch.setattr(server, "create_app", lambda config: (_ for _ in ()).throw(RuntimeError("create_app kaputt")))
    said = []
    assert server.serve(None, open_browser=False, say=said.append) == 1
    assert "create_app kaputt" in server.LOG_FILE.read_text(encoding="utf-8") and said


def test_a_failure_in_the_settings_lands_in_the_log_too(monkeypatch):
    _start(monkeypatch, "serves")
    monkeypatch.setattr(server.settings, "load", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("settings kaputt")))
    assert server.serve(None, open_browser=False, say=lambda s: None) == 1
    assert "settings kaputt" in server.LOG_FILE.read_text(encoding="utf-8")


def test_the_main_program_passes_the_exit_code_on(monkeypatch):
    from bam_app import __main__ as cli_main
    _start(monkeypatch, "fails")
    assert cli_main.main(["serve", "--no-browser"]) == 1


def test_the_request_for_a_ticket_sends_a_nonce_and_a_proof_but_not_the_key():
    key = "NOCH-EIN-SCHLUESSEL-123456"
    fake = Impostor({"ticket": "t", "proof": "p"})
    try:
        assert server._request_ticket(fake.port, key) is None
        line, headers, body = fake.received[0]
        assert line.startswith("POST /launch ") and key not in headers and key not in repr(body)
        low = headers.lower()
        assert "x-launch-nonce:" in low and "x-launch-proof:" in low and "x-launch-key" not in low
    finally:
        fake.close()


def test_the_proof_of_the_real_gate_is_accepted_by_the_client(monkeypatch):
    """The client code against the real server code: the gate answers a request made like _request_ticket makes it."""
    app = make_app()
    c = web_kit.client(app)
    seen = {}
    monkeypatch.setattr(server, "_wall", lambda: web_kit.WALL)          # the client stamps with the injected clock too

    def fake_local(url, *, method="GET", headers=None, timeout=2.0):
        r = c.request(method, url.replace("http://127.0.0.1:%d" % PORT, ""), headers=headers)
        seen["status"] = r.status_code
        return r.content

    monkeypatch.setattr(server, "_local", fake_local)
    ticket = server._request_ticket(PORT, "launch-key-for-tests")
    assert seen["status"] == 200 and ticket
    assert c.get(f"/enter?ticket={ticket}", follow_redirects=False).status_code == 303
    assert server._request_ticket(PORT, "anderer-schluessel") is None        # a server with another key cannot be proven


def test_the_local_requests_never_go_anywhere_else():
    with pytest.raises(ValueError):          # an if/raise, not an assert: it holds under python -O as well
        server._local("http://example.com/")


def test_say_survives_a_missing_stdout(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    server._say("hallo")


def test_the_log_configuration_has_no_stream_and_no_access_log(tmp_path):
    cfg = server.log_config(tmp_path / "x.log")
    assert all("Stream" not in h["class"] for h in cfg["handlers"].values())
    assert cfg["handlers"]["file"]["maxBytes"] == 1024 * 1024
    assert cfg["loggers"]["uvicorn.access"]["handlers"] == [] and cfg["loggers"]["uvicorn.access"]["propagate"] is False
    assert cfg["handlers"]["file"]["filters"] == ["mask"] and cfg["filters"]["mask"]["()"] == "bam_app.web.security.SecretMask"


def test_the_configured_log_handler_masks_secrets(tmp_path, keys):
    """The log configuration as uvicorn applies it: an exception message with a stored key and a key=... pair is masked."""
    import logging.config
    keys["REQUESTY_API_KEY"] = "sk-requesty-0123456789"
    log_path = tmp_path / "log" / "x.log"
    log_path.parent.mkdir()
    cfg = server.log_config(log_path)
    cfg["handlers"]["file"]["delay"] = False
    cfg["incremental"] = False
    logging.config.dictConfig(cfg)
    try:
        try:
            raise RuntimeError("Anfrage mit sk-requesty-0123456789 und api_key=abc123 gescheitert, token: xyz789")
        except RuntimeError:
            logging.getLogger("bam_app.web").exception("Fehler 1")
        for h in logging.getLogger("bam_app.web").handlers:
            h.flush()
        text = log_path.read_text(encoding="utf-8")
    finally:
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "bam_app.web"):
            for h in list(logging.getLogger(name).handlers):
                h.close()
                logging.getLogger(name).removeHandler(h)
            logging.getLogger(name).propagate = True
    assert "RuntimeError" in text and "gescheitert" in text
    assert "sk-requesty-0123456789" not in text and "abc123" not in text and "xyz789" not in text


# --- the real thing, in a process like pythonw.exe (no stdout, no stderr) ----------------------------------------------

SCENARIO = r'''
import json, os, re, sys, threading, time, urllib.request, http.cookiejar
sys.stdout = None
sys.stderr = None
app_dir, tmp, workspace = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, app_dir)
from pathlib import Path
tmp = Path(tmp)
from bam_app import settings
from bam_app.web import server
settings.FILE = tmp / "einstellungen.toml"
server.STATE_FILE = tmp / "srv" / "server.json"
server.LOG_FILE = tmp / "srv" / "server.log"
if workspace == "-":
    settings.save({"workspace": str(tmp / "gespeichert")})
    workspace = None
else:
    workspace = Path(workspace)
result, said, opened = {"pid": os.getpid()}, [], []
threading.Timer(90, lambda: os._exit(3)).start()

def opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))

def work():
    try:
        for _ in range(400):
            if said:
                break
            time.sleep(0.05)
        result["said"] = list(said)
        result["state"] = json.loads(server.STATE_FILE.read_text(encoding="utf-8"))
        url = re.search(r"http://127.0.0.1:\d+/enter\?ticket=\S+", said[0]).group(0)
        o = opener()
        with o.open(url, timeout=10) as r:
            html = r.read().decode("utf-8")
            result["csp"] = r.headers.get("Content-Security-Policy")
        result["page"] = html
        token = re.search(r'name="csrf" content="([0-9a-f]+)"', html).group(1)
        server._open_browser = opened.append
        result["second_rc"] = server.serve(None, open_browser=True, say=said.append)
        result["opened"] = list(opened)
        with opener().open(opened[0], timeout=10) as r:
            result["second_window"] = r.status
        prefix = re.search(r'name="prefix" content="([^"]*)"', html).group(1)
        result["prefix"] = prefix
        req = urllib.request.Request("http://127.0.0.1:%d%s/beenden" % (result["state"]["port"], prefix), data=b"", method="POST",
                                     headers={"X-CSRF": token})
        with o.open(req, timeout=10) as r:
            result["quit"] = r.read().decode("utf-8")
    except BaseException as e:
        result["error"] = repr(e)
        (tmp / "result.json").write_text(json.dumps(result), encoding="utf-8")
        os._exit(4)

# a leftover file of a server that is gone is replaced
server.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
server.STATE_FILE.write_text(json.dumps({"pid": 2**30, "port": 1, "launch_key": "alt", "started": "x"}), encoding="utf-8")
threading.Thread(target=work, daemon=True).start()
rc = server.serve(workspace, open_browser=False, say=said.append)
result["rc"] = rc
result["state_after"] = server.STATE_FILE.exists()
(tmp / "result.json").write_text(json.dumps(result), encoding="utf-8")
os._exit(0)
'''


@pytest.mark.parametrize("mode", ["explicit", "from_settings"])
def test_serve_runs_without_stdout_and_stderr_and_ends_on_quit(tmp_path, mode):
    script = tmp_path / "szenario.py"
    script.write_text(SCENARIO, encoding="utf-8")
    work = tmp_path / "Arbeitsordner"
    arg = str(work) if mode == "explicit" else "-"
    done = subprocess.run([sys.executable, str(script), str(APP), str(tmp_path), arg], capture_output=True, timeout=120)
    result_file = tmp_path / "result.json"
    assert result_file.is_file(), done.stderr.decode(errors="replace")
    result = json.loads(result_file.read_text(encoding="utf-8"))
    assert "error" not in result, result
    assert done.returncode == 0 and result["rc"] == 0
    state = result["state"]
    assert set(state) == {"pid", "port", "launch_key", "started"} and state["pid"] == result["pid"]      # the stale file is gone
    assert f"http://127.0.0.1:{state['port']}/enter?ticket=" in result["said"][0]
    assert result["csp"].startswith("default-src 'none'")
    expected = str(work) if mode == "explicit" else str(tmp_path / "gespeichert")
    assert expected.replace("&", "&amp;") in result["page"]
    assert result["second_rc"] == 0 and result["second_window"] == 200
    assert result["opened"][0].startswith(f"http://127.0.0.1:{state['port']}/enter?ticket=")
    assert "Die App ist beendet." in result["quit"] and re.fullmatch(r"/s/[A-Za-z0-9_-]{22,}", result["prefix"])
    assert result["state_after"] is False
    log = tmp_path / "srv" / "server.log"
    if log.exists():
        text = log.read_text(encoding="utf-8")
        assert state["launch_key"] not in text and "ticket=" not in text


def test_a_running_app_keeps_the_templates_it_started_with(tmp_path, monkeypatch):
    """An update while the app is open changes templates on disk; the code that fills them is still the old one."""
    import os
    import shutil
    from bam_app.web import pages
    folder = tmp_path / "vorlagen"
    shutil.copytree(pages.TEMPLATES, folder)
    monkeypatch.setattr(pages, "TEMPLATES", folder)
    env = pages.make_environment()
    assert env.auto_reload is False
    first = env.get_template("quit.html")
    path = folder / "quit.html"
    path.write_text("{{ nicht_da }}", encoding="utf-8")
    os.utime(path, (path.stat().st_atime, path.stat().st_mtime + 10))
    assert env.get_template("quit.html") is first
