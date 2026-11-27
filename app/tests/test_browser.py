"""One walk through the real app in a real browser (Microsoft Edge, headless, driven by Playwright).

The server runs as a child process in an isolated environment: its own home folder (settings, state file, log), an
empty key store (keyring's null backend), a PATH with only Python and Windows (no claude or vibe can be found), the
demonstration work folder of demo_workspace.py, --replay and --offline. It talks to nothing but 127.0.0.1.

Skipped, with the reason, when not on Windows, when Playwright is not installed or when Edge cannot be started.
Deselect with -m "not browser".
"""

from __future__ import annotations

import os
import re
import site
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser

if os.name != "nt":
    pytest.skip("the browser walk-through runs on Windows with Microsoft Edge", allow_module_level=True)
playwright_api = pytest.importorskip("playwright.sync_api", reason="Playwright is not installed")

APP = Path(__file__).resolve().parents[1]
ADDRESS = re.compile(r"http://127\.0\.0\.1:(\d+)/enter\?ticket=[A-Za-z0-9_-]+")
FRAME_START = 672                       # px: the frame's height in app.css (42rem) before the page reports its own
# what a visit may log without being a fault, each for a reason: (all of these words in the message, why)
KNOWN = (
    (("fonts.googleapis.com",), "the review page asks for its web font; the sandbox policy of its frame forbids it"),
    (("clipboard", "/r/"), "the review page's copy button inside the sandboxed frame has no clipboard permission"),
    (("/ereignisse", "err_aborted"), "the event stream of the project page is aborted when the browser leaves the page"),
)


def known(text: str) -> bool:
    text = text.lower()
    return any(all(word in text for word in words) for words, _ in KNOWN)


@pytest.fixture(scope="module")
def browser():
    with playwright_api.sync_playwright() as p:
        try:
            edge = p.chromium.launch(channel="msedge", headless=True)
        except Exception as e:  # noqa: BLE001 - no Edge, no browser test
            pytest.skip(f"Microsoft Edge cannot be started by Playwright: {type(e).__name__}")
        yield edge
        edge.close()


def isolated_environment(home: Path) -> dict:
    windows = os.environ.get("SYSTEMROOT", r"C:\Windows")
    python_dir = str(Path(sys.executable).parent)
    env = {"SYSTEMROOT": windows, "WINDIR": windows, "TEMP": str(home / "temp"), "TMP": str(home / "temp"),
           "USERPROFILE": str(home), "HOME": str(home), "APPDATA": str(home / "AppData" / "Roaming"),
           "LOCALAPPDATA": str(home / "AppData" / "Local"), "USERNAME": "demo",
           "PATH": os.pathsep.join([python_dir, str(Path(windows) / "System32"), windows]),
           "PYTHONPATH": os.pathsep.join([str(APP), site.getusersitepackages()]),
           "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring", "PYTHONUTF8": "1"}
    (home / "temp").mkdir(parents=True, exist_ok=True)
    return env


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The real server with prepared results; yields the first address (with its ticket). Ended afterwards."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import demo_workspace
    base = tmp_path_factory.mktemp("browser")
    workspace, replay = demo_workspace.build(base / "demo")
    home = base / "home"
    home.mkdir()
    proc = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "bam_app", "serve", "--no-browser", "--workspace", str(workspace),
                             "--replay", str(replay), "--offline"], cwd=str(APP), env=isolated_environment(home),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    found: list[str] = []
    lines: list[str] = []

    def read():
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace")
            lines.append(line)
            match = ADDRESS.search(line)
            if match and not found:
                found.append(match.group(0))

    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + 60
    while not found:
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            pytest.fail("the server did not start: " + "".join(lines[-10:]))
        time.sleep(0.2)
    try:
        yield found[0]
    finally:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        proc.wait(timeout=30)


class Watch:
    """Console errors and failed requests of a page, its frames included."""

    def __init__(self, page):
        self.faults: list[str] = []
        page.on("console", lambda m: self.faults.append(f"console {m.type}: {m.text} @ {m.location.get('url', '')}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: self.faults.append(f"script error: {e}"))
        page.on("requestfailed", lambda r: self.faults.append(f"request failed: {r.url} {r.failure}"))
        page.on("response", lambda r: self.faults.append(f"response {r.status}: {r.url}") if r.status >= 400 else None)

    def unexpected(self) -> list[str]:
        return [f for f in self.faults if not known(f)]


def no_horizontal_scroll(page) -> bool:
    return page.evaluate("() => document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def human_click(locator, page) -> None:
    """Scroll to the control, let the page settle for a moment, then click: as a person does. (Clicking in the very
    instant of a script scroll can hit the out-of-process review frame at its old position; see the report of task 6.)"""
    locator.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    locator.click()


def wait_until(page, script: str, arg=None, timeout: float = 10.0) -> None:
    """Wait until the function `script` is true in the page, asking from here every 100 ms.

    Not page.wait_for_function: after its first check it polls INSIDE the page with eval, which the app's content
    policy forbids ("'unsafe-eval' is not an allowed source of script"); it then only passes when the condition already
    holds at the first look. A single page.evaluate is run by the browser's debugger and needs no eval in the page."""
    end = time.monotonic() + timeout
    while not page.evaluate(script, arg):
        assert time.monotonic() < end, f"not reached within {timeout} s: {script}"
        page.wait_for_timeout(100)


def test_a_walk_through_the_app_in_edge(browser, server):
    started = time.monotonic()
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="de-DE")
    page = context.new_page()
    watch = Watch(page)
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" and not r.url.endswith("/puls") else None)

    page.goto(server)
    assert page.get_by_role("heading", name="Ihre Projekte").is_visible()
    page.wait_for_timeout(500)                          # the first pulse has been answered: the "app ended" banner stays hidden
    assert page.locator("#app-beendet").count() == 1 and page.locator("#app-beendet").is_hidden()
    root = server.split("/enter")[0]
    prefix = re.match(r"(/s/[^/]+)/", page.url[len(root):]).group(1)
    project = f"{root}{prefix}/projekt/neu"

    # a form sent by the browser is accepted: Weiterarbeiten leads to the question of the replayed run
    page.goto(project)
    human_click(page.get_by_role("button", name="Weiterarbeiten"), page)
    page.wait_for_selector("textarea[name='antwort-0']", timeout=90_000)
    page.locator("textarea[name='antwort-0']").fill("Einwaage, Synthese, Aufreinigung, Messung.")
    human_click(page.get_by_role("button", name="Antworten senden"), page)

    # the checkpoint: the review page in its frame under /r/, it reports its height and hands over the answer
    frame_element = page.wait_for_selector("iframe#pruefseite", timeout=90_000)
    assert frame_element.get_attribute("src").startswith("/r/") and prefix not in frame_element.get_attribute("src")
    wait_until(page, "(least) => document.getElementById('pruefseite').getBoundingClientRect().height > least",
               arg=FRAME_START + 50, timeout=30.0)
    proposal = page.locator("#antwort-anzeige-text")
    field = page.locator("#feld-antwort-text")

    # a message from inside the frame (a model wrote that page) never writes the answer field
    own = "Bitte Abschnitt 3 ändern"
    field.fill(own)
    inner = next(f for f in page.frames if "/r/" in f.url)
    inner.evaluate("() => parent.postMessage({source: 'bam-review', type: 'answer', text: 'Gefälscht: A freigegeben'}, '*')")
    wait_until(page, "() => document.getElementById('antwort-anzeige-text').textContent.includes('Gefälscht')")
    assert field.input_value() == own and "Gefälscht: A freigegeben" in proposal.inner_text()

    # the frame's real button: a proposal; the page's own button takes it over (asking once, the field has own text)
    frame = page.frame_locator("iframe#pruefseite")
    oks = frame.locator("button.ok")
    assert oks.count() > 0
    for i in range(oks.count()):
        oks.nth(i).click()
    frame.locator("button[data-copy]").click()
    wait_until(page, "() => /^A freigegeben/.test(document.getElementById('antwort-anzeige-text').textContent.trim())")
    assert field.input_value() == own
    assert page.evaluate("() => document.activeElement.id") != "feld-antwort-text"   # the arrival moves no focus
    take = page.locator("#vorschlag-uebernehmen")
    human_click(take, page)
    assert take.inner_text() == "Eigenen Text ersetzen?" and field.input_value() == own
    take.click()
    assert field.input_value().startswith("A freigegeben")
    tick = page.locator("#feld-freigeben")
    tick.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    tick.check()                                                                     # the approval is the person's tick
    before = len(posts)
    human_click(page.get_by_role("button", name="Antwort senden"), page)          # ONE click sends it
    page.wait_for_selector("text=Bei openBIS anmelden", timeout=90_000)
    assert len([u for u in posts[before:] if u.endswith("/antwort")]) == 1

    # KI verbinden: the script asks for one check by POST, a card's form block opens
    checks = len([u for u in posts if u.endswith("/ki/pruefen")])
    page.goto(f"{root}{prefix}/ki")
    page.wait_for_selector("#karte-requesty", timeout=30_000)
    page.wait_for_load_state("networkidle", timeout=60_000)
    page.wait_for_timeout(1500)
    assert len([u for u in posts if u.endswith("/ki/pruefen")]) == checks + 1
    block = page.locator("#karte-requesty details.karte-mehr")
    block.locator("summary").click()
    assert block.get_attribute("open") is not None

    # narrow screens: no page scrolls sideways
    page.set_viewport_size({"width": 390, "height": 844})
    for address in (f"{root}{prefix}/", f"{root}{prefix}/ki", project):
        page.goto(address)
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(500)
        assert no_horizontal_scroll(page), address

    page.goto(f"{root}{prefix}/")
    context.close()
    assert watch.unexpected() == [], "\n".join(watch.unexpected())
    assert time.monotonic() - started < 150
