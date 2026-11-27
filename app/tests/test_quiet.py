"""A process without a console never lets a child open one (bam_app/quiet.py).

Found by the first real start on 2026-11-27: git, started by tools/build_catalog.py inside the windowless worker, got
a new terminal window and hung behind it for half an hour."""
import os
import subprocess
import sys

import pytest

from bam_app import quiet

pytestmark = pytest.mark.skipif(os.name != "nt", reason="console windows are a Windows matter")
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


@pytest.fixture
def seen(monkeypatch):
    """What Popen is really started with, with the rule freshly applied and taken away again afterwards."""
    calls = []
    plain = subprocess.Popen.__init__

    def record(self, *args, **kw):
        calls.append(kw)
        plain(self, *args, **kw)

    monkeypatch.setattr(subprocess.Popen, "__init__", record)
    monkeypatch.setattr(subprocess.Popen, "_bam_quiet", False, raising=False)
    assert quiet.no_console_windows() is True
    yield calls
    # monkeypatch puts the recorded __init__ and the flag back


def test_a_child_gets_no_window_and_no_input_by_default(seen):
    r = subprocess.run([sys.executable, "-c", "import sys; print(sys.stdin.read() == '')"], capture_output=True, text=True, timeout=60)
    assert r.stdout.strip() == "True"                                   # the null device: nothing to read, no waiting
    assert seen[-1]["creationflags"] & NO_WINDOW and seen[-1]["stdin"] == subprocess.DEVNULL


def test_what_the_caller_asked_for_stays(seen):
    subprocess.run([sys.executable, "-c", "pass"], input="x", text=True, timeout=60)
    assert seen[-1]["stdin"] == subprocess.PIPE and seen[-1]["creationflags"] & NO_WINDOW
    with open(os.devnull, "rb") as f:
        subprocess.run([sys.executable, "-c", "pass"], stdin=f, timeout=60)
    assert seen[-1]["stdin"] is f
    subprocess.run([sys.executable, "-c", "pass"], creationflags=subprocess.CREATE_NEW_PROCESS_GROUP, timeout=60)
    assert seen[-1]["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP and seen[-1]["creationflags"] & NO_WINDOW


def test_a_console_asked_for_on_purpose_is_not_taken_away(seen, monkeypatch):
    """The sign-in window of Claude Code is the one console the app opens; here only the flags are looked at."""
    started = {}
    monkeypatch.setattr(subprocess.Popen, "_execute_child", lambda self, *a, **k: started.setdefault("ran", True))
    for flag in (subprocess.CREATE_NEW_CONSOLE, subprocess.DETACHED_PROCESS):
        try:
            subprocess.Popen(["x"], creationflags=flag)
        except Exception:      # noqa: BLE001 - nothing is really started
            pass
        assert not seen[-1]["creationflags"] & NO_WINDOW and seen[-1]["creationflags"] & flag


def test_applying_twice_wraps_once(seen):
    first = subprocess.Popen.__init__
    assert quiet.no_console_windows() is True
    assert subprocess.Popen.__init__ is first


def test_the_windowless_programs_of_the_app_apply_the_rule():
    """The worker, the probe child and the server each call it before they start anything."""
    from pathlib import Path
    web = Path(quiet.__file__).parent / "web"
    for name in ("worker.py", "probe.py", "server.py"):
        assert "no_console_windows()" in (web / name).read_text(encoding="utf-8"), name


def test_the_catalogue_builder_gives_git_no_input_and_a_time_limit():
    from bam_app import backend
    text = (backend.TOOLS / "build_catalog.py").read_text(encoding="utf-8")
    assert text.count("stdin=subprocess.DEVNULL") >= 2 and text.count("timeout=60") >= 2
