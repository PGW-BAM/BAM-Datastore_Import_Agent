"""The launcher steps (app/bam_launcher.py) driven with a fake run(): no tkinter window, pip, venv or real server.

The batch files are tested as text, and start_app.bat is also run for real (Windows only) against a fake launcher.pyw.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import bam_launcher as bl

APP = Path(bl.__file__).resolve().parent
REPO = APP.parent
SECRET = "GEHEIMER-STARTSCHLUESSEL-4711"
OLD = (3, 10, 4)
NEW = (3, 12, 1)


class FakeChild:
    def __init__(self, code=None, pid=7000):
        self.code = code
        self.pid = pid

    def poll(self):
        return self.code


class FakeLock:
    def __init__(self, got=True):
        self.got, self.released = got, False

    def acquire(self):
        return self.got

    def release(self):
        self.released = True


class Env:
    """A throwaway repository root and home with the fakes wired in."""

    def __init__(self, tmp_path, *, full_ok=True, core_ok=True, venv_ok=True, version=NEW, child_code=None,
                 server_writes=True, alive=True, start_text="", lock=None, tree=None):
        self.root = tmp_path / "Ordner (mit) & Leerzeichen %x%"
        (self.root / "app").mkdir(parents=True)
        (self.root / "app" / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.calls: list[list[str]] = []
        self.spawned: list[list[str]] = []
        self.status: list[str] = []
        self.details: list[str] = []
        self.full_ok, self.core_ok, self.venv_ok = full_ok, core_ok, venv_ok
        self.env_results: list = []      # answers of the environment probe, then True
        self.import_results: list = []   # True / False / a printed path, then the right path
        self.child = FakeChild(child_code)
        self.server_writes = server_writes
        self.start_text = start_text
        self.now = 1_000_000.0
        self.alive = alive
        self.cleaned: list[Path] = []
        self.killed: list[int] = []
        self.lock = lock or FakeLock()
        self.tree = {4242} if tree is None else tree
        self.setup = bl.Setup(
            self.root, self.home, run=self.run, spawn=self.spawn, say=self.status.append, detail=self.details.append,
            version=version, python_exe=Path("C:/Python312/python.exe"), is_alive=lambda pid: self.alive,
            clock=lambda: self.now, sleep=self.sleep, base_env={"BAM_APP_WORKSPACE": ""}, lock=self.lock,
            descendants=lambda pid: set(self.tree))
        self.setup.cleanup = self.cleaned.append
        self.setup.kill_tree = self.killed.append

    @property
    def venv_python(self):
        return self.root / ".venv" / "Scripts" / "python.exe"

    @property
    def marker(self):
        return self.root / ".venv" / "bam_app.ok"

    def sleep(self, seconds):
        self.now += seconds

    def make_venv(self):
        self.venv_python.parent.mkdir(parents=True, exist_ok=True)
        self.venv_python.write_text("", encoding="utf-8")

    def right_path(self):
        return str(self.root / "app" / "bam_app" / "__init__.py")

    def run(self, args, on_line, timeout=None):
        self.calls.append(list(args))
        on_line("Zeile aus " + (args[1] if len(args) > 1 else "x"))
        if "venv" in args:
            if self.venv_ok:
                self.make_venv()
            return 0 if self.venv_ok else 1
        if "pip" in args:
            ok = self.full_ok if "standard" in args[-1] else self.core_ok
            return 0 if ok else 1
        if args[-1] == bl.ENV_PROBE:
            return 0 if (self.env_results.pop(0) if self.env_results else True) else 1
        if args[-1] == bl.IMPORT_PROBE:
            got = self.import_results.pop(0) if self.import_results else True
            if got is False:
                return 1
            on_line(self.right_path() if got is True else got)
            return 0
        return 0

    def spawn(self, args):
        self.spawned.append(list(args))
        state = self.home / ".bam_app"
        state.mkdir(exist_ok=True)
        if self.start_text:
            (state / "start.log").write_text(self.start_text, encoding="utf-8")
        if self.server_writes:
            (state / "server.json").write_text(
                json.dumps({"pid": 4242, "port": 8765, "launch_key": SECRET, "started": "x"}), encoding="utf-8")
        self.setup.track(self.child.pid)
        return self.child

    def forget_server(self):
        (self.home / ".bam_app" / "server.json").unlink(missing_ok=True)

    def pip_calls(self):
        return [c for c in self.calls if "pip" in c]

    def venv_calls(self):
        return [c for c in self.calls if "venv" in c]

    def everything(self) -> str:
        return "\n".join(self.status + self.details)

    def digest(self) -> str:
        return hashlib.sha256((self.root / "app" / "pyproject.toml").read_bytes()).hexdigest()

    def marker_lines(self):
        return self.marker.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# ---------------------------------------------------------------- the ordinary flow

def test_fresh_machine_creates_venv_installs_everything_and_writes_marker(env):
    assert env.setup.run_all() == ""
    assert env.calls[0][1:3] == ["-m", "venv"] and env.calls[0][0].endswith("python.exe")
    pip = env.pip_calls()[0]
    assert pip[0] == str(env.venv_python)
    assert pip[1:4] == ["-m", "pip", "install"] and "--disable-pip-version-check" in pip
    assert pip[-1] == str(env.root / "app") + "[standard,openbis,anthropic,openai,keys,web]"
    assert env.marker_lines() == [env.digest(), f"root={env.root}"]
    assert any("einmalig" in s for s in env.status)
    assert env.spawned[0][:4] == [str(env.root / ".venv" / "Scripts" / "pythonw.exe"), "-m", "bam_app", "serve"]
    assert any("geöffnet" in s for s in env.status[-2:])
    assert env.lock.released


def test_second_start_installs_nothing(env):
    assert env.setup.run_all() == ""
    env.calls.clear()
    env.status.clear()
    assert env.setup.run_all() == ""
    assert env.pip_calls() == [] and env.venv_calls() == []
    assert not any("einmalig" in s for s in env.status)


def test_changed_pyproject_installs_again(env):
    env.setup.run_all()
    env.forget_server()
    env.calls.clear()
    (env.root / "app" / "pyproject.toml").write_text("[project]\nname='y'\n", encoding="utf-8")
    assert env.setup.run_all() == ""
    assert len(env.pip_calls()) == 1
    assert env.marker_lines()[0] == env.digest()


def test_full_install_fails_minimum_works_marks_partial(env):
    env.full_ok = False
    assert env.setup.run_all() == ""
    assert env.pip_calls()[-1][-1].endswith("[web,keys]")
    assert env.marker_lines() == [env.digest(), "teilweise", f"root={env.root}"]
    assert any("Zusatzpakete" in s for s in env.status)
    assert env.spawned


def test_console_files_marker_without_root_line_is_accepted(env):
    env.setup.run_all()
    env.marker.write_text(env.digest() + "\n", encoding="utf-8")
    env.calls.clear()
    assert env.setup.run_all() == ""
    assert env.pip_calls() == []


def test_both_installs_fail_gives_error_and_no_marker(env):
    env.full_ok = env.core_ok = False
    result = env.setup.run_all()
    assert "Die Installation ist nicht gelungen" in result
    assert "Proxy" in result and ".venv" in result
    assert str(env.setup.setup_log) in result
    assert not env.marker.exists()
    assert env.spawned == []


def test_failed_install_removes_a_stale_marker(env):
    env.setup.run_all()
    env.forget_server()
    (env.root / "app" / "pyproject.toml").write_text("neu", encoding="utf-8")
    env.full_ok = env.core_ok = False
    assert "Installation" in env.setup.run_all()
    assert not env.marker.exists()


def test_python_too_old(tmp_path):
    e = Env(tmp_path, version=OLD)
    result = e.setup.run_all()
    assert "3.10" in result and "3.11" in result
    assert e.calls == [] and e.spawned == []


def test_wrong_place_without_pyproject(env):
    (env.root / "app" / "pyproject.toml").unlink()
    assert "pyproject.toml" in env.setup.run_all()
    assert env.calls == []


def test_venv_creation_fails(tmp_path):
    e = Env(tmp_path, venv_ok=False)
    result = e.setup.run_all()
    assert ".venv" in result and str(e.setup.setup_log) in result
    assert e.spawned == []


# ---------------------------------------------------------------- I1: the environment and the install are checked

def test_marker_present_but_packages_gone_installs_again(env):
    env.setup.run_all()
    env.forget_server()
    env.calls.clear()
    env.import_results = [False]
    assert env.setup.run_all() == ""
    assert len(env.pip_calls()) == 1
    assert env.marker.exists()


def test_a_folder_copied_with_its_venv_runs_its_own_code(env):
    env.setup.run_all()
    env.forget_server()
    env.calls.clear()
    env.import_results = [str(Path("D:/Altkopie/app/bam_app/__init__.py"))]
    assert env.setup.run_all() == ""
    assert len(env.pip_calls()) == 1


def test_marker_naming_another_root_installs_again(env):
    env.setup.run_all()
    env.forget_server()
    env.marker.write_text(env.digest() + "\nroot=D:\\Anderswo\n", encoding="utf-8")
    env.calls.clear()
    assert env.setup.run_all() == ""
    assert len(env.pip_calls()) == 1
    assert env.marker_lines()[-1] == f"root={env.root}"


def test_imports_fail_even_after_install_is_an_error(env):
    env.import_results = [False, False]
    result = env.setup.run_all()
    assert "Installation" in result and str(env.setup.setup_log) in result
    assert env.spawned == []


def test_dead_environment_is_moved_aside_and_built_again(env):
    env.setup.run_all()
    env.forget_server()
    env.calls.clear()
    env.env_results = [False]  # the base Python is gone: the stub cannot run
    env.status.clear()
    assert env.setup.run_all() == ""
    assert len(env.venv_calls()) == 1 and len(env.pip_calls()) == 1
    aside = [p for p in env.root.iterdir() if p.name.startswith(".venv.alt-")]
    assert len(aside) == 1 and env.cleaned == aside
    assert env.venv_python.exists()


def test_half_built_environment_without_pip_is_rebuilt(env):
    env.make_venv()  # python.exe without pip: the creation was cancelled
    env.env_results = [False]
    assert env.setup.run_all() == ""
    assert len(env.venv_calls()) == 1
    assert env.marker.exists()


def test_probes_have_a_time_limit(env):
    seen = []
    inner = env.run

    def run(args, on_line, timeout=None):
        if args[-1] in (bl.ENV_PROBE, bl.IMPORT_PROBE):
            seen.append(timeout)
        return inner(args, on_line, timeout)

    env.setup.run = run
    env.setup.run_all()
    assert seen and all(t == 30 for t in seen)


# ---------------------------------------------------------------- the server

def test_server_already_running_child_exits_zero_at_once(tmp_path):
    e = Env(tmp_path, child_code=0, server_writes=False)
    assert e.setup.run_all() == ""
    assert any("geöffnet" in s for s in e.status)


def test_server_fails_names_start_log_and_shows_its_tail(tmp_path):
    trace = "\n".join(f"zeile {i}" for i in range(60)) + "\nImportError: No module named 'fastapi'\n"
    e = Env(tmp_path, child_code=2, server_writes=False, start_text=trace + f"launch_key={SECRET}\n")
    result = e.setup.run_all()
    assert "Die App ließ sich nicht starten." in result
    assert str(e.home / ".bam_app" / "start.log") in result
    shown = [d for d in e.details if "zeile" in d or "ImportError" in d]
    assert "ImportError: No module named 'fastapi'" in shown
    assert len(shown) <= 40
    assert SECRET not in e.everything() + result


def test_the_start_address_with_its_ticket_is_never_shown(tmp_path):
    e = Env(tmp_path, child_code=1, server_writes=False,
            start_text="Die App ist erreichbar unter: http://127.0.0.1:1/enter?ticket=ABCDEF\nFehler: x\n")
    e.setup.run_all()
    assert "ABCDEF" not in e.everything()
    assert "Fehler: x" in e.details


def test_empty_start_log_names_server_log_when_that_exists(tmp_path):
    e = Env(tmp_path, child_code=1, server_writes=False)
    (e.home / ".bam_app").mkdir()
    (e.home / ".bam_app" / "server.log").write_text("x", encoding="utf-8")
    assert str(e.home / ".bam_app" / "server.log") in e.setup.run_all()


def test_server_never_writes_its_file_times_out_and_the_child_is_ended(tmp_path):
    e = Env(tmp_path, server_writes=False)
    result = e.setup.run_all()
    assert "90 Sekunden" in result and str(e.home / ".bam_app" / "start.log") in result
    assert e.now - 1_000_000.0 >= 90
    assert e.killed == [7000]
    assert any("länger als üblich" in s for s in e.status)


def test_state_file_of_another_server_does_not_count(tmp_path):
    e = Env(tmp_path, tree=set())  # the pid in the file is not the child or a descendant of it
    assert e.setup.run_all() != ""


def test_child_itself_counts_as_the_server(tmp_path):
    e = Env(tmp_path, tree=set())
    e.child = FakeChild(pid=4242)
    assert e.setup.run_all() == ""


def test_state_file_naming_a_dead_process_does_not_count(tmp_path):
    assert Env(tmp_path, alive=False).setup.run_all() != ""


def test_launch_key_never_shown(tmp_path):
    for i, kwargs in enumerate(({}, {"child_code": 1}, {"alive": False})):
        e = Env(tmp_path / str(i), **kwargs)
        result = e.setup.run_all()
        assert SECRET not in result + e.everything()
        assert SECRET not in e.setup.setup_log.read_text(encoding="utf-8")


def test_workspace_variable_is_passed_after_serve(tmp_path):
    e = Env(tmp_path)
    e.setup.base_env = {"BAM_APP_WORKSPACE": str(tmp_path / "arbeit")}
    assert e.setup.run_all() == ""
    args = e.spawned[0]
    assert args.index("--workspace") > args.index("serve")
    assert args[-2:] == ["--workspace", str(tmp_path / "arbeit")]


def test_no_workspace_argument_without_the_variable(env):
    env.setup.run_all()
    assert "--workspace" not in env.spawned[0]


def test_tracking_ends_with_the_child(tmp_path):
    for kwargs in ({}, {"child_code": 0, "server_writes": False}, {"child_code": 1, "server_writes": False}):
        e = Env(tmp_path / str(len(kwargs)) / str(kwargs.get("child_code")), **kwargs)
        e.setup.run_all()
        assert e.setup._pids == set()


def test_cancel_kills_children(env):
    env.setup.track(111)
    env.setup.cancel()
    assert env.killed == [111]
    assert env.setup.cancelled


def test_real_spawn_writes_start_log_in_the_home_folder(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    setup = bl.Setup(tmp_path, home)
    child = setup._spawn([sys.executable, "-c", "import os,sys; print(os.getcwd()); print('fehler', file=sys.stderr)"])
    child.wait(timeout=30)
    text = (home / ".bam_app" / "start.log").read_text(encoding="utf-8")
    assert str(home) in text and "fehler" in text


def test_children_get_utf8_environment():
    env = bl.child_env()
    assert env["PYTHONIOENCODING"] == "utf-8" and env["PYTHONUTF8"] == "1"


# ---------------------------------------------------------------- I2: one launcher at a time

def test_second_launcher_waits_and_does_nothing_else(tmp_path):
    e = Env(tmp_path, lock=FakeLock(got=False))
    state = e.home / ".bam_app"
    state.mkdir()
    (state / "server.json").write_text(json.dumps({"pid": 1, "port": 2, "launch_key": SECRET}), encoding="utf-8")
    assert e.setup.run_all() == ""
    assert e.calls == [] and e.spawned == []
    assert any("bereits gestartet" in s for s in e.status)
    assert SECRET not in e.everything()


def test_second_launcher_gives_up_after_the_limit(tmp_path):
    e = Env(tmp_path, lock=FakeLock(got=False), alive=False)
    result = e.setup.run_all()
    assert "90 Sekunden" in result and e.calls == [] and e.spawned == []


def test_lock_is_released_after_a_failure(tmp_path):
    e = Env(tmp_path, venv_ok=False)
    e.setup.run_all()
    assert e.lock.released


def test_real_lock_is_exclusive_between_two_processes(tmp_path):
    code = textwrap.dedent("""
        import sys, time
        sys.path.insert(0, sys.argv[1])
        import bam_launcher as bl
        lock = bl.FileLock(sys.argv[2])
        print("got" if lock.acquire() else "busy", flush=True)
        time.sleep(float(sys.argv[3]))
    """)
    path = str(tmp_path / "x" / "launcher.lock")
    first = subprocess.Popen([sys.executable, "-c", code, str(APP), path, "6"], stdout=subprocess.PIPE, text=True)
    try:
        assert first.stdout.readline().strip() == "got"
        second = subprocess.run([sys.executable, "-c", code, str(APP), path, "0"], capture_output=True, text=True,
                                timeout=60)
        assert second.stdout.strip() == "busy"
    finally:
        first.kill()
        first.wait()
    third = subprocess.run([sys.executable, "-c", code, str(APP), path, "0"], capture_output=True, text=True,
                           timeout=60)
    assert third.stdout.strip() == "got"


# ---------------------------------------------------------------- I3: no window possible

def test_headless_mode_shows_a_box_at_the_start_and_one_at_the_end(env):
    boxes = []
    bl.run_headless(env.setup, lambda text, wait=True: boxes.append((text, wait)))
    assert len(boxes) == 2
    assert "Einrichtung" in boxes[0][0] or "eingerichtet" in boxes[0][0]
    assert boxes[0][1] is False and boxes[1][1] is True
    assert "geöffnet" in boxes[1][0]


def test_headless_mode_shows_the_error_sentence(tmp_path):
    e = Env(tmp_path, version=OLD)
    boxes = []
    bl.run_headless(e.setup, lambda text, wait=True: boxes.append(text))
    assert "3.10" in boxes[-1]


def test_main_without_tkinter_goes_headless(env):
    boxes = []
    bl.main(box=lambda text, wait=True: boxes.append(text), tk_loader=lambda: None, setup=env.setup)
    assert len(boxes) == 2 and env.spawned


def test_foreign_tcl_library_is_dropped_but_ours_is_kept(monkeypatch, tmp_path):
    monkeypatch.setenv("TCL_LIBRARY", str(tmp_path / "ArcGIS" / "tcl8.6"))
    monkeypatch.setenv("TK_LIBRARY", str(Path(sys.base_prefix) / "tcl" / "tk8.6"))
    bl.fix_tcl_environment()
    assert "TCL_LIBRARY" not in os.environ
    assert os.environ["TK_LIBRARY"].startswith(str(Path(sys.base_prefix)))


def test_launcher_pyw_has_a_last_resort_handler():
    text = (APP / "launcher.pyw").read_text(encoding="utf-8")
    assert "except" in text and "launcher.log" in text and "MessageBoxW" in text and "bam_launcher.main()" in text


# ---------------------------------------------------------------- I5: an app that is running is not updated

def test_running_server_blocks_the_install_and_offers_to_open(env):
    env.setup.run_all()
    (env.root / "app" / "pyproject.toml").write_text("[project]\nname='neu'\n", encoding="utf-8")
    env.calls.clear()
    env.spawned.clear()
    result = env.setup.run_all()  # the state file still names a live process
    assert "Die App läuft noch" in result and "Beenden" in result
    assert env.setup.offer_open is True
    assert env.pip_calls() == [] and env.spawned == []
    assert env.setup.open_only() == ""
    assert env.spawned and env.pip_calls() == []


def test_running_server_does_not_matter_when_nothing_is_to_install(env):
    env.setup.run_all()
    assert env.setup.run_all() == ""
    assert env.setup.offer_open is False


# ---------------------------------------------------------------- I7: setup.log

def test_every_detail_line_goes_to_setup_log_which_starts_afresh(env):
    env.setup.run_all()
    text = env.setup.setup_log.read_text(encoding="utf-8")
    assert "Zeile aus" in text
    env.setup.run_all()
    assert env.setup.setup_log.read_text(encoding="utf-8").count("Zeile aus") < text.count("Zeile aus")


def test_setup_log_is_capped(env):
    env.setup.max_log = 200
    for i in range(100):
        env.setup.detail("x" * 50)
    assert env.setup.setup_log.stat().st_size < 400


# ---------------------------------------------------------------- colours and sources

def test_colours_come_from_the_real_token_file():
    colours = bl.read_colours(REPO / "tools" / "bam_tokens.css")
    assert set(colours) == {"petrol", "cyan", "gray1", "fg"}
    for value in colours.values():
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value)


def test_missing_token_file_gives_none_values(tmp_path):
    assert bl.read_colours(tmp_path / "gibt-es-nicht.css") == {"petrol": None, "cyan": None, "gray1": None, "fg": None}


def test_launcher_source_has_no_colour_literal():
    for name in ("bam_launcher.py", "launcher.pyw"):
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", (APP / name).read_text(encoding="utf-8")), name


# ---------------------------------------------------------------- the batch files as text

@pytest.mark.parametrize("name", ["start_app.bat", "start_konsole.bat"])
def test_batch_files_are_crlf_without_bom(name):
    raw = (REPO / name).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw
    assert re.search(rb"(?<!\r)\n", raw) is None
    assert b"\r\r" not in raw
    raw.decode("utf-8")


def test_start_app_does_not_set_up_anything_itself():
    text = (REPO / "start_app.bat").read_text(encoding="utf-8")
    assert "pip" not in text.lower()
    assert "launcher.pyw" in text and "chcp 65001" in text and "PYTHONIOENCODING=utf-8" in text
    assert "start \"\" pyw -3" in text


def test_start_konsole_has_the_web_extra():
    assert "keys,web" in (REPO / "start_konsole.bat").read_text(encoding="utf-8")


def test_start_konsole_writes_the_launchers_marker_format():
    text = (REPO / "start_konsole.bat").read_text(encoding="utf-8")
    assert "certutil" in text and "SHA256" in text and "pyproject.toml" in text
    assert "teilweise" in text and "root=" in text
    assert "call :write_marker voll" in text and "call :write_marker kern" in text
    assert ":marker_plain" in text and "echo %~1" in text
    assert "[web,keys]" in text
    assert re.search(r'"!LEVEL!"=="kern"', text) and re.search(r'"!LEVEL2!"=="teilweise"', text)


def test_start_konsole_compares_the_hash_and_reads_the_workspace_from_the_settings():
    text = (REPO / "start_konsole.bat").read_text(encoding="utf-8")
    assert 'if not "!LEVEL!"=="!HASH!"' in text
    assert "settings.load()" in text and "PYTHONIOENCODING=utf-8" in text
    assert "if defined BAM_APP_WORKSPACE goto :ws_known" in text


# ---------------------------------------------------------------- start_app.bat run for real (windowless)

windows_only = pytest.mark.skipif(os.name != "nt", reason="runs a batch file")


def _bat_tree(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    (root / "app").mkdir(parents=True)
    shutil.copy(REPO / "start_app.bat", root / "start_app.bat")
    (root / "app" / "launcher.pyw").write_text(
        "import sys, pathlib\npathlib.Path(__file__).with_name('ran.txt').write_text(sys.executable, encoding='utf-8')\n",
        encoding="utf-8")
    return root


def _run_bat(root: Path, path_dirs: list, extra: dict | None = None, wait_for_ran: bool = True):
    env = dict(os.environ)
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    env["PATH"] = os.pathsep.join([str(p) for p in path_dirs] + [str(system32)])
    env["BAM_APP_BAT_TEST"] = "1"
    env.update(extra or {})
    done = subprocess.run([str(root / "start_app.bat")], env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    ran = root / "app" / "ran.txt"
    if wait_for_ran:
        deadline = time.time() + 20
        while time.time() < deadline and not ran.exists():
            time.sleep(0.2)
    return done, ran


@pytest.fixture(scope="module")
def umlaut_python(tmp_path_factory):
    """A real (pip-less) venv in a folder with umlauts and a space: sys.executable has non-ASCII letters."""
    if os.name != "nt":
        pytest.skip("Windows only")
    base = tmp_path_factory.mktemp("py") / "Jörg Müller"
    base.mkdir()
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(base / "py")], check=True, timeout=120,
                   stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return base / "py" / "Scripts"


@windows_only
def test_bat_finds_a_python_whose_path_has_umlauts(tmp_path, umlaut_python):
    root = _bat_tree(tmp_path, "Wurzel (Ä) mit Leerzeichen")
    done, ran = _run_bat(root, [umlaut_python])
    assert ran.exists(), done.stdout.decode("cp850", "replace") + done.stderr.decode("cp850", "replace")
    assert "Jörg Müller" in ran.read_text(encoding="utf-8")
    assert "BOX:" not in done.stdout.decode("utf-8", "replace")


@windows_only
def test_bat_without_pythonw_starts_python_itself(tmp_path, umlaut_python, tmp_path_factory):
    copy = tmp_path_factory.mktemp("kopie") / "Jörg Müller" / "py"
    shutil.copytree(umlaut_python.parent, copy)
    (copy / "Scripts" / "pythonw.exe").unlink()
    root = _bat_tree(tmp_path, "Wurzel")
    done, ran = _run_bat(root, [copy / "Scripts"])
    assert ran.exists(), done.stdout.decode("cp850", "replace")
    assert ran.read_text(encoding="utf-8").endswith("python.exe")


@windows_only
def test_bat_says_so_when_no_python_is_there(tmp_path):
    root = _bat_tree(tmp_path, "Wurzel")
    done, ran = _run_bat(root, [], wait_for_ran=False)
    assert not ran.exists()
    assert "BOX:" in done.stdout.decode("utf-8", "replace") and "3.11" in done.stdout.decode("utf-8", "replace")


@windows_only
def test_bat_in_a_folder_with_a_caret_shows_a_message(tmp_path, umlaut_python):
    root = _bat_tree(tmp_path, "a ^ b")
    done, ran = _run_bat(root, [umlaut_python], wait_for_ran=False)
    assert not ran.exists()
    assert "BOX:" in done.stdout.decode("utf-8", "replace") and "Sonderzeichen" in done.stdout.decode("utf-8", "replace")


@windows_only
def test_bat_with_ampersand_and_parentheses_in_the_folder(tmp_path, umlaut_python):
    root = _bat_tree(tmp_path, "Ordner (1) & mehr")
    done, ran = _run_bat(root, [umlaut_python])
    assert ran.exists(), done.stdout.decode("cp850", "replace")
