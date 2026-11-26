"""The launcher steps (app/bam_launcher.py) driven with a fake run(): no tkinter, pip, venv, server or browser."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

import bam_launcher as bl

APP = Path(bl.__file__).resolve().parent
REPO = APP.parent
SECRET = "GEHEIMER-STARTSCHLUESSEL-4711"
OLD = (3, 10, 4)
NEW = (3, 12, 1)


class FakeChild:
    def __init__(self, code=None):
        self.code = code
        self.killed = False

    def poll(self):
        return self.code


class Env:
    """A throwaway repository root and home with the fakes wired in."""

    def __init__(self, tmp_path, *, full_ok=True, core_ok=True, venv_ok=True, version=NEW, child_code=None,
                 server_writes=True, alive=True):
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
        self.child = FakeChild(child_code)
        self.server_writes = server_writes
        self.now = 1_000_000.0
        self.alive = alive
        self.setup = bl.Setup(
            self.root, self.home, run=self.run, spawn=self.spawn, say=self.status.append, detail=self.details.append,
            version=version, python_exe=Path("C:/Python312/python.exe"), is_alive=lambda pid: self.alive,
            clock=lambda: self.now, sleep=self.sleep, base_env={"BAM_APP_WORKSPACE": ""})

    @property
    def venv_python(self):
        return self.root / ".venv" / "Scripts" / "python.exe"

    @property
    def marker(self):
        return self.root / ".venv" / "bam_app.ok"

    def sleep(self, seconds):
        self.now += seconds

    def run(self, args, on_line):
        self.calls.append(list(args))
        on_line("Zeile aus " + args[1] if len(args) > 1 else "Zeile")
        if "venv" in args:
            if self.venv_ok:
                self.venv_python.parent.mkdir(parents=True)
                self.venv_python.write_text("", encoding="utf-8")
            return 0 if self.venv_ok else 1
        if "pip" in args:
            spec = args[-1]
            ok = self.full_ok if "standard" in spec else self.core_ok
            return 0 if ok else 1
        return 0

    def spawn(self, args):
        self.spawned.append(list(args))
        if self.server_writes:
            state = self.home / ".bam_app"
            state.mkdir(exist_ok=True)
            (state / "server.json").write_text(
                json.dumps({"pid": 4242, "port": 8765, "launch_key": SECRET, "started": "x"}), encoding="utf-8")
            import os
            os.utime(state / "server.json", (self.now + 1, self.now + 1))
        return self.child

    def everything(self) -> str:
        return "\n".join(self.status + self.details)

    def digest(self) -> str:
        return hashlib.sha256((self.root / "app" / "pyproject.toml").read_bytes()).hexdigest()


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_fresh_machine_creates_venv_installs_everything_and_writes_marker(env):
    assert env.setup.run_all() == ""
    assert env.calls[0][-3:] == ["-m", "venv", str(env.root / ".venv")] or env.calls[0][1:3] == ["-m", "venv"]
    assert env.calls[0][0].endswith("python.exe")
    pip = env.calls[1]
    assert pip[0] == str(env.venv_python)
    assert pip[1:4] == ["-m", "pip", "install"]
    assert "--disable-pip-version-check" in pip
    assert pip[-1] == f"{env.root}\\app[standard,openbis,anthropic,openai,keys,web]" or \
        pip[-1] == str(env.root / "app") + "[standard,openbis,anthropic,openai,keys,web]"
    assert env.marker.read_text(encoding="utf-8").strip() == env.digest()
    assert any("einmalig" in s for s in env.status)
    assert env.spawned and env.spawned[0][:4] == [str(env.root / ".venv" / "Scripts" / "pythonw.exe"), "-m", "bam_app",
                                                   "serve"]
    assert any("geöffnet" in s for s in env.status[-2:])


def test_second_start_installs_nothing(env):
    assert env.setup.run_all() == ""
    env.calls.clear()
    env.status.clear()
    assert env.setup.run_all() == ""
    assert env.calls == []
    assert not any("einmalig" in s for s in env.status)


def test_changed_pyproject_installs_again(env):
    env.setup.run_all()
    env.calls.clear()
    (env.root / "app" / "pyproject.toml").write_text("[project]\nname='y'\n", encoding="utf-8")
    assert env.setup.run_all() == ""
    assert len(env.calls) == 1 and "pip" in env.calls[0]
    assert env.marker.read_text(encoding="utf-8").strip() == env.digest()


def test_full_install_fails_minimum_works_marks_partial(env):
    env.full_ok = False
    assert env.setup.run_all() == ""
    assert env.calls[-1][-1].endswith("[web,keys]")
    lines = env.marker.read_text(encoding="utf-8").splitlines()
    assert lines == [env.digest(), "teilweise"]
    assert any("Zusatzpakete" in s for s in env.status)
    assert env.spawned


def test_both_installs_fail_gives_error_and_no_marker(env):
    env.full_ok = env.core_ok = False
    result = env.setup.run_all()
    assert "Die Installation ist nicht gelungen" in result
    assert "Proxy" in result and ".venv" in result
    assert not env.marker.exists()
    assert env.spawned == []


def test_failed_install_removes_a_stale_marker(env):
    env.setup.run_all()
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
    result = env.setup.run_all()
    assert "pyproject.toml" in result or "Ordner" in result
    assert env.calls == []


def test_venv_creation_fails(tmp_path):
    e = Env(tmp_path, venv_ok=False)
    result = e.setup.run_all()
    assert ".venv" in result
    assert e.spawned == []


def test_server_already_running_child_exits_zero_at_once(tmp_path):
    e = Env(tmp_path, child_code=0, server_writes=False)
    assert e.setup.run_all() == ""
    assert any("geöffnet" in s for s in e.status)


def test_server_fails_names_the_log(tmp_path):
    e = Env(tmp_path, child_code=1, server_writes=False)
    result = e.setup.run_all()
    assert "Die App ließ sich nicht starten." in result
    assert str(e.home / ".bam_app" / "server.log") in result


def test_server_never_writes_its_file_times_out(tmp_path):
    e = Env(tmp_path, server_writes=False)
    result = e.setup.run_all()
    assert "40" in result or "Sekunden" in result
    assert str(e.home / ".bam_app" / "server.log") in result
    assert e.now - 1_000_000.0 >= 40


def test_state_file_from_before_step_d_does_not_count(tmp_path):
    e = Env(tmp_path, server_writes=False)
    state = e.home / ".bam_app"
    state.mkdir()
    old = state / "server.json"
    old.write_text(json.dumps({"pid": 1, "port": 1, "launch_key": SECRET, "started": "x"}), encoding="utf-8")
    import os
    os.utime(old, (e.now - 500, e.now - 500))
    result = e.setup.run_all()
    assert result != ""


def test_state_file_naming_a_dead_process_does_not_count(tmp_path):
    e = Env(tmp_path, alive=False)
    assert e.setup.run_all() != ""


def test_launch_key_never_shown(tmp_path):
    for i, kwargs in enumerate(({}, {"child_code": 1}, {"alive": False})):
        e = Env(tmp_path / str(i), **kwargs)
        result = e.setup.run_all()
        assert SECRET not in result + e.everything()


def test_workspace_variable_is_passed_to_the_server(tmp_path):
    e = Env(tmp_path)
    e.setup.base_env = {"BAM_APP_WORKSPACE": str(tmp_path / "arbeit")}
    assert e.setup.run_all() == ""
    args = e.spawned[0]
    assert args[args.index("--workspace") + 1] == str(tmp_path / "arbeit")
    assert args.index("--workspace") > args.index("serve")  # serve has its own option, after the sub-command
    assert args[-2:] == ["--workspace", str(tmp_path / "arbeit")]


def test_no_workspace_argument_without_the_variable(env):
    env.setup.run_all()
    assert "--workspace" not in env.spawned[0]


def test_cancel_kills_children(env):
    killed = []
    env.setup.kill_tree = killed.append
    env.setup.track(111)
    env.setup.cancel()
    assert killed == [111]
    assert env.setup.cancelled


# ---------------------------------------------------------------- colours and sources

def test_colours_come_from_the_real_token_file():
    colours = bl.read_colours(REPO / "tools" / "bam_tokens.css")
    assert set(colours) == {"petrol", "cyan", "gray1", "fg"}
    for value in colours.values():
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", value)


def test_missing_token_file_gives_none_values(tmp_path):
    colours = bl.read_colours(tmp_path / "gibt-es-nicht.css")
    assert colours == {"petrol": None, "cyan": None, "gray1": None, "fg": None}


def test_launcher_source_has_no_colour_literal():
    for name in ("bam_launcher.py", "launcher.pyw"):
        text = (APP / name).read_text(encoding="utf-8")
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", text), name


# ---------------------------------------------------------------- the batch files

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
    assert "launcher.pyw" in text
    assert "chcp 65001" in text


def test_start_konsole_has_the_web_extra():
    text = (REPO / "start_konsole.bat").read_text(encoding="utf-8")
    assert "keys,web" in text


def test_start_konsole_writes_the_launchers_marker_format():
    text = (REPO / "start_konsole.bat").read_text(encoding="utf-8")
    assert "certutil" in text and "SHA256" in text and "pyproject.toml" in text
    assert "teilweise" in text
    # the old words stay as the fallback when no hash can be made
    assert "call :write_marker voll" in text and "call :write_marker kern" in text
    assert ":marker_plain" in text and "echo %~1" in text
    assert "[web,keys]" in text  # the minimum install must carry what the interface needs
    # the hint fires for a first line kern or a second line teilweise
    assert re.search(r'"!LEVEL!"=="kern"', text) and re.search(r'"!LEVEL2!"=="teilweise"', text)
