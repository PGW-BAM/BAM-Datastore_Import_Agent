"""Start without a console: a small window sets the app up (.venv, packages), starts the server and closes.

Standard library only: this file runs with the machine's own Python, before anything is installed. It is started by
launcher.pyw (pythonw, no console) which start_app.bat starts. The steps are methods of Setup and take everything that
touches the outside world as an argument (run, spawn, is_alive, clock, sleep, lock, descendants), so tests drive them
without tkinter, pip, venv or a real server. main() only builds the window and wires it.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

MIN_PYTHON = (3, 11)
FULL_EXTRAS = "standard,openbis,anthropic,openai,keys,web"
CORE_EXTRAS = "web,keys"
WAIT_SECONDS = 90
SLOW_AFTER = 20
PROBE_TIMEOUT = 30
CLOSE_AFTER_MS = 1500
DETAIL_LINES = 200
START_LOG_LINES = 40
MAX_LOG_BYTES = 2 * 1024 * 1024
IMPORT_PROBE = "import bam_app, fastapi, uvicorn; print(bam_app.__file__)"
ENV_PROBE = "import sys, pip; print(sys.prefix)"

_TOKENS = {"petrol": "bam-petrol", "cyan": "bam-cyan", "gray1": "gray-1", "fg": "fg"}

PARTIAL_SENTENCE = "Einige Zusatzpakete fehlen; die App läuft trotzdem, manche Funktionen sind eingeschränkt."
RUNNING_SENTENCE = ("Die App läuft noch. Bitte beenden Sie sie zuerst über „Beenden“ unten auf jeder Seite und "
                    "starten Sie dann erneut; es steht eine Aktualisierung an.")


class SetupError(Exception):
    """The message is the sentence shown to the person."""


def read_colours(css: Path) -> dict:
    """The four colours of the window from the design tokens; None for each one that cannot be read."""
    try:
        text = Path(css).read_text(encoding="utf-8")
    except Exception:
        text = ""
    out = {}
    for key, token in _TOKENS.items():
        m = re.search(r"(?<![\w-])--" + re.escape(token) + r"\s*:\s*(#[0-9a-fA-F]{3,8})\b", text)
        out[key] = m.group(1) if m else None
    return out


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def child_env(extra: dict | None = None) -> dict:
    """The environment of every child: pip and Python write UTF-8 (not the ANSI code page)."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    if extra:
        env.update(extra)
    return env


def kill_tree(pid: int) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_no_window(),
                           timeout=20)
        else:
            os.kill(int(pid), 15)
    except Exception:
        pass


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        if os.name == "nt":
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.restype = ctypes.c_void_p
            handle = k32.OpenProcess(0x1000, False, pid)  # query limited information
            if not handle:
                return False
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            k32.CloseHandle(ctypes.c_void_p(handle))
            return bool(ok) and code.value == 259  # still active
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def process_tree(pid) -> set:
    """The pids of all descendants of pid (not pid itself). Empty when they cannot be listed."""
    try:
        pid = int(pid)
        if os.name != "nt":
            return set()
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snap = k32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        parents: dict = {}
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = k32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(entry))
        while ok:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = k32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(entry))
        k32.CloseHandle(ctypes.c_void_p(snap))
        found: set = set()
        grew = True
        while grew:
            grew = False
            for child, parent in parents.items():
                if child not in found and child != pid and (parent == pid or parent in found):
                    found.add(child)
                    grew = True
        return found
    except Exception:
        return set()


class FileLock:
    """An exclusive, non-blocking lock on a file; held until release() or the end of the process."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._fh = None

    def acquire(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fh = open(self.path, "a+b")
        except OSError:
            return True  # no lock possible: better to start than to refuse
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            fh.close()
        except Exception:
            pass


class Setup:
    """The steps of the start. run(args, on_line[, timeout=]) -> exit code; spawn(args) -> object with poll(), pid."""

    def __init__(self, root: Path, home: Path, *, run=None, spawn=None, say: Callable[[str], None] = lambda s: None,
                 detail: Callable[[str], None] = lambda s: None, version=None, python_exe: Path | None = None,
                 is_alive=pid_alive, clock=time.time, sleep=time.sleep, base_env=None, lock=None,
                 descendants=process_tree):
        self.root, self.home = Path(root), Path(home)
        self.run = run or self._run
        self.spawn = spawn or self._spawn
        self.say, self._detail_out = say, detail
        self.version = tuple(version) if version else tuple(sys.version_info[:3])
        if python_exe is None:
            exe = Path(sys.executable)
            python_exe = exe.with_name("python.exe")
            if not python_exe.exists():
                python_exe = exe
        self.python_exe = Path(python_exe)
        self.is_alive, self.clock, self.sleep = is_alive, clock, sleep
        self.descendants = descendants
        self.base_env = os.environ if base_env is None else base_env
        self.lock = lock if lock is not None else FileLock(self.home / ".bam_app" / "launcher.lock")
        self.kill_tree = kill_tree
        self.cleanup = self._cleanup_async
        self.max_log = MAX_LOG_BYTES
        self.cancelled = False
        self.partial = False
        self.installed_now = False
        self.offer_open = False
        self._pids: set = set()
        self._guard = threading.Lock()
        self._child = None
        self._log_size = 0

    # ------------------------------------------------------------ paths
    @property
    def venv(self) -> Path:
        return self.root / ".venv"

    @property
    def venv_python(self) -> Path:
        return self.venv / "Scripts" / "python.exe"

    @property
    def marker(self) -> Path:
        return self.venv / "bam_app.ok"

    @property
    def state_file(self) -> Path:
        return self.home / ".bam_app" / "server.json"

    @property
    def log_file(self) -> Path:
        return self.home / ".bam_app" / "server.log"

    @property
    def start_log(self) -> Path:
        return self.home / ".bam_app" / "start.log"

    @property
    def setup_log(self) -> Path:
        return self.home / ".bam_app" / "setup.log"

    # ------------------------------------------------------------ detail lines and setup.log
    def detail(self, line: str) -> None:
        try:
            self._detail_out(line)
        except Exception:
            pass
        try:
            if self._log_size > self.max_log:
                return
            self.setup_log.parent.mkdir(parents=True, exist_ok=True)
            data = (line + "\n").encode("utf-8", "replace")
            with open(self.setup_log, "ab") as f:
                f.write(data)
            self._log_size += len(data)
        except OSError:
            pass

    def _reset_log(self) -> None:
        self._log_size = 0
        try:
            self.setup_log.parent.mkdir(parents=True, exist_ok=True)
            self.setup_log.write_bytes(b"")
        except OSError:
            pass

    # ------------------------------------------------------------ cancel
    def track(self, pid: int) -> None:
        with self._guard:
            self._pids.add(pid)

    def untrack(self, pid) -> None:
        with self._guard:
            self._pids.discard(pid)

    def cancel(self) -> None:
        self.cancelled = True
        with self._guard:
            pids = list(self._pids)
        for pid in pids:
            self.kill_tree(pid)

    def _check_cancelled(self) -> None:
        if self.cancelled:
            raise SetupError("Die Einrichtung wurde abgebrochen.")

    # ------------------------------------------------------------ the real process helpers
    def _run(self, args, on_line, timeout=None) -> int:
        proc = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=_no_window(), text=True, encoding="utf-8",
                                errors="replace", env=child_env())
        self.track(proc.pid)
        timed_out = []
        timer = None
        if timeout:
            def fire():
                timed_out.append(1)
                self.kill_tree(proc.pid)
            timer = threading.Timer(timeout, fire)
            timer.daemon = True
            timer.start()
        try:
            for line in proc.stdout:
                on_line(line.rstrip("\r\n"))
            code = proc.wait()
            return 124 if timed_out else code
        finally:
            if timer:
                timer.cancel()
            self.untrack(proc.pid)

    def _spawn(self, args):
        """The server: no console, stdin from nul, stdout and stderr into start.log (so that an early failure of
        the child leaves a trace), working directory the person's home."""
        flags = _no_window() | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        self.start_log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.start_log, "wb") as out:
            proc = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=flags, close_fds=True, cwd=str(self.home), env=child_env())
        self.track(proc.pid)
        return proc

    def _cleanup_async(self, path: Path) -> None:
        threading.Thread(target=shutil.rmtree, args=(str(path), True), daemon=True).start()

    # ------------------------------------------------------------ steps
    def check(self) -> None:
        if self.version < MIN_PYTHON:
            found = ".".join(str(n) for n in self.version[:3])
            raise SetupError(f"Gefunden wurde Python {found}, benötigt wird mindestens Python "
                             f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}. Bitte über das Softwareportal oder python.org ein "
                             "neueres Python installieren.")
        if not (self.root / "app" / "pyproject.toml").is_file():
            raise SetupError("Diese Datei muss im Ordner der App liegen, neben dem Ordner app. Gesucht wurde: "
                             f"{self.root / 'app' / 'pyproject.toml'}")

    def _where_to_look(self) -> str:
        return f" Einzelheiten stehen in {self.setup_log}"

    def _probe_env(self) -> bool:
        """The environment can run Python and has pip (a cancelled creation leaves python.exe without pip)."""
        code = self.run([str(self.venv_python), "-c", ENV_PROBE], self.detail, timeout=PROBE_TIMEOUT)
        return code == 0

    def _build_venv(self) -> None:
        self.say("Die App wird eingerichtet. Das geschieht einmalig und dauert einige Minuten.")
        code = self.run([str(self.python_exe), "-m", "venv", str(self.venv)], self.detail)
        self._check_cancelled()
        if code != 0 or not self.venv_python.exists() or not self._probe_env():
            raise SetupError(f"Die Umgebung ließ sich nicht anlegen: {self.venv}.{self._where_to_look()}")

    def _move_aside(self) -> None:
        stamp = int(self.clock())
        target = self.root / f".venv.alt-{stamp}"
        n = 0
        while target.exists():
            n += 1
            target = self.root / f".venv.alt-{stamp}-{n}"
        try:
            self.venv.rename(target)
        except OSError as e:
            self.detail(f"{type(e).__name__}: {e}")
            raise SetupError("Die alte Umgebung ließ sich nicht zur Seite legen. Läuft die App noch? Dann bitte "
                             f"zuerst beenden. Sonst den Ordner {self.venv} von Hand löschen.") from e
        self.cleanup(target)

    def ensure_venv(self) -> None:
        if not self.venv_python.exists():
            self._build_venv()
            return
        if self._probe_env():
            return
        self.detail("Die vorhandene Umgebung ist unbrauchbar (Python fehlt oder unvollständig); sie wird neu angelegt.")
        self._check_cancelled()
        self._move_aside()
        self._build_venv()

    def _digest(self) -> str:
        return hashlib.sha256((self.root / "app" / "pyproject.toml").read_bytes()).hexdigest()

    @staticmethod
    def _same_path(a, b) -> bool:
        return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))

    def _marker_valid(self, digest: str) -> bool:
        try:
            lines = [ln.strip() for ln in self.marker.read_text(encoding="utf-8").splitlines()]
        except OSError:
            return False
        if not lines or lines[0] != digest:
            return False
        for ln in lines[1:]:
            if ln.startswith("root=") and not self._same_path(ln[5:], self.root):
                return False
        self.partial = "teilweise" in lines[1:]
        return True

    def _drop_marker(self) -> None:
        try:
            self.marker.unlink()
        except OSError:
            pass

    def _pip(self, extras: str) -> int:
        spec = str(self.root / "app") + f"[{extras}]"
        return self.run([str(self.venv_python), "-m", "pip", "install", "--disable-pip-version-check", "-e", spec],
                        self.detail)

    def live_server(self) -> bool:
        """The state file names a process that is alive. Only the pid is read, never the launch key."""
        try:
            pid = json.loads(self.state_file.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            return False
        return bool(self.is_alive(pid))

    def _install_failed(self) -> SetupError:
        return SetupError(
            "Die Installation ist nicht gelungen. Häufige Ursachen: kein Zugang zum Paketverzeichnis, z. B. weil "
            "der Proxy nicht eingestellt ist; oder das Python, mit dem die Umgebung angelegt wurde, gibt es nicht "
            f"mehr: dann den Ordner {self.venv} löschen und die App erneut starten.{self._where_to_look()}")

    def ensure_install(self) -> None:
        digest = self._digest()
        if self._marker_valid(digest):
            return
        if self.live_server():
            self.offer_open = True
            raise SetupError(RUNNING_SENTENCE)
        self.say("Die App wird eingerichtet. Das geschieht einmalig und dauert einige Minuten.")
        code = self._pip(FULL_EXTRAS)
        self._check_cancelled()
        partial = False
        if code != 0:
            self.detail("Nicht alle Zusatzpakete ließen sich installieren. Es wird nur das Nötigste installiert.")
            code = self._pip(CORE_EXTRAS)
            self._check_cancelled()
            partial = True
        if code != 0:
            self._drop_marker()
            raise self._install_failed()
        text = digest + "\n" + ("teilweise\n" if partial else "") + f"root={self.root}\n"
        self.marker.write_text(text, encoding="utf-8")
        self.installed_now = True
        self.partial = partial
        if partial:
            self.say(PARTIAL_SENTENCE)

    def _under_app(self, printed: str) -> bool:
        try:
            base = os.path.normcase(os.path.abspath(str(self.root / "app")))
            got = os.path.normcase(os.path.abspath(printed.strip()))
            return os.path.commonpath([base, got]) == base
        except (ValueError, OSError):
            return False

    def verify_install(self) -> bool:
        """The packages import and bam_app comes from this folder (a copied .venv would run the old copy)."""
        lines: list = []

        def keep(line):
            lines.append(line)
            self.detail(line)

        code = self.run([str(self.venv_python), "-c", IMPORT_PROBE], keep, timeout=PROBE_TIMEOUT)
        return code == 0 and bool(lines) and self._under_app(lines[-1])

    def prepare(self) -> None:
        self.ensure_venv()
        self.installed_now = False
        self.ensure_install()
        if self.verify_install():
            return
        if self.installed_now:
            raise self._install_failed()
        self.detail("Die Pakete passen nicht zu diesem Ordner; sie werden neu installiert.")
        self._drop_marker()
        self.ensure_install()
        if not self.verify_install():
            raise self._install_failed()

    def _server_args(self) -> list:
        args = [str(self.venv / "Scripts" / "pythonw.exe"), "-m", "bam_app", "serve"]
        workspace = str(self.base_env.get("BAM_APP_WORKSPACE", "") or "").strip()
        if workspace:  # serve has its own option, after the sub-command
            args += ["--workspace", workspace]
        return args

    def start_server(self) -> None:
        self._check_cancelled()
        self.say("Die App wird gestartet …")
        try:
            self._child = self.spawn(self._server_args())
        except OSError as e:
            self.detail(str(e))
            raise SetupError(self._not_started()) from e

    def _tail(self, path: Path, count: int) -> list:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return []
        secret = ("launch_key", "ticket=")  # the start address of the server carries a one-time ticket
        return [ln for ln in lines if not any(w in ln.lower() for w in secret)][-count:]

    def _not_started(self) -> str:
        """The sentence for a server that did not come up; the last lines of start.log go to the details."""
        shown = self._tail(self.start_log, START_LOG_LINES)
        for line in shown:
            self.detail(line)
        if not shown and self.log_file.exists():
            where = self.log_file
        else:
            where = self.start_log
        return f"Die App ließ sich nicht starten. Näheres steht in der Datei {where}"

    def _ready_pid(self, child_pid) -> bool:
        """The state file names a live process that is the spawned child or one of its descendants."""
        try:
            pid = int(json.loads(self.state_file.read_text(encoding="utf-8")).get("pid"))
        except (OSError, ValueError, AttributeError, TypeError):
            return False
        if child_pid is None or not self.is_alive(pid):
            return False
        return pid == child_pid or pid in self.descendants(child_pid)

    def wait_ready(self) -> None:
        begin = self.clock()
        slow = False
        child = self._child
        child_pid = getattr(child, "pid", None)
        while True:
            self._check_cancelled()
            code = child.poll() if child is not None else None
            if self._ready_pid(child_pid):
                return
            if code is not None:
                self.untrack(child_pid)
                if code == 0:
                    return  # a server of this person was running: the browser was opened there
                raise SetupError(self._not_started())
            elapsed = self.clock() - begin
            if elapsed >= WAIT_SECONDS:
                if child_pid is not None:
                    self.kill_tree(child_pid)
                    self.untrack(child_pid)
                for line in self._tail(self.start_log, START_LOG_LINES):
                    self.detail(line)
                raise SetupError(f"Die App hat sich nach {WAIT_SECONDS} Sekunden nicht gemeldet. "
                                 f"Näheres steht in der Datei {self.start_log}")
            if elapsed >= SLOW_AFTER and not slow:
                slow = True
                self.say("Das dauert länger als üblich …")
            self.sleep(0.25)

    def _wait_other(self) -> str:
        """Another launcher is at work: wait until a server of this person is up, do nothing else."""
        self.say("Die App wird bereits gestartet …")
        begin = self.clock()
        while self.clock() - begin < WAIT_SECONDS:
            if self.cancelled:
                return "Die Einrichtung wurde abgebrochen."
            if self.live_server():
                self.say("Die App ist in Ihrem Browser geöffnet. Dieses Fenster schließt sich gleich.")
                return ""
            self.sleep(0.5)
        return (f"Die App hat sich nach {WAIT_SECONDS} Sekunden nicht gemeldet. Näheres steht in der Datei "
                f"{self.start_log}")

    def _finish(self) -> str:
        child_pid = getattr(self._child, "pid", None)
        self.untrack(child_pid)
        text = "Die App ist in Ihrem Browser geöffnet. Dieses Fenster schließt sich gleich."
        self.say(text + (" " + PARTIAL_SENTENCE if self.partial else ""))
        return ""

    def run_all(self) -> str:
        """All steps; "" on success, else the sentence for the person."""
        self._reset_log()
        self.offer_open = False
        try:
            self.check()
            try:
                got = self.lock.acquire()
            except Exception:
                got = True
            if not got:
                return self._wait_other()
            try:
                self.prepare()
                self.start_server()
                self.wait_ready()
            finally:
                try:
                    self.lock.release()
                except Exception:
                    pass
        except SetupError as e:
            return str(e)
        except Exception as e:  # the window must always get a sentence
            self.detail(f"{type(e).__name__}: {e}")
            return ("Bei der Einrichtung ist etwas Unerwartetes schiefgegangen. "
                    f"Einzelheiten stehen in {self.setup_log}")
        return self._finish()

    def open_only(self) -> str:
        """"Trotzdem nur öffnen": start (or open) the server without installing anything."""
        self.offer_open = False
        try:
            self.start_server()
            self.wait_ready()
        except SetupError as e:
            return str(e)
        except Exception as e:
            self.detail(f"{type(e).__name__}: {e}")
            return f"Die App ließ sich nicht öffnen. Einzelheiten stehen in {self.setup_log}"
        return self._finish()


# ---------------------------------------------------------------- the last-resort boxes

def message_box(text: str, wait: bool = True) -> None:
    """A Windows message box (ctypes). With wait=False the box lives in its own thread."""
    def show():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, "BAM Data Store", 0x40)
        except Exception:
            pass
    if wait:
        show()
    else:
        threading.Thread(target=show, daemon=True).start()


def fix_tcl_environment() -> None:
    """TCL_LIBRARY/TK_LIBRARY of another program (ArcGIS, QGIS, Conda) would break tkinter: drop them unless they
    point into the running Python's own folder."""
    own = [os.path.normcase(os.path.abspath(p)) for p in {sys.base_prefix, sys.prefix, sys.exec_prefix}]
    for name in ("TCL_LIBRARY", "TK_LIBRARY"):
        value = os.environ.get(name)
        if not value:
            continue
        here = os.path.normcase(os.path.abspath(value))
        if not any(here == o or here.startswith(o + os.sep) for o in own):
            os.environ.pop(name, None)


def load_tk():
    """(tk, font, messagebox, ttk, window) or None when tkinter cannot be used."""
    try:
        fix_tcl_environment()
        import tkinter as tk
        from tkinter import font as tkfont, messagebox, ttk
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        return tk, tkfont, messagebox, ttk, tk.Tk()
    except Exception:
        return None


def run_headless(setup: Setup, box=message_box) -> None:
    """No window possible: one box at the start, the steps, one box at the end."""
    box("Die App wird eingerichtet. Das dauert einige Minuten; es erscheint ein Hinweis, wenn sie bereit ist.",
        wait=False)
    result = setup.run_all()
    box(result or "Die App ist bereit und in Ihrem Browser geöffnet.", wait=True)


# ---------------------------------------------------------------- the window

def main(box=message_box, tk_loader=load_tk, setup: Setup | None = None) -> None:
    root_dir = Path(__file__).resolve().parent.parent
    home = Path.home()
    colours = read_colours(root_dir / "tools" / "bam_tokens.css")
    messages: queue.Queue = queue.Queue()
    if setup is None:
        setup = Setup(root_dir, home, say=lambda s: messages.put(("say", s)),
                      detail=lambda s: messages.put(("line", s)))
    loaded = tk_loader()
    if loaded is None:
        run_headless(setup, box)
        return
    tk, tkfont, messagebox, ttk, win = loaded
    state = {"running": True, "open": False}

    win.title("BAM Data Store")
    win.resizable(False, False)

    def opts(**pairs) -> dict:
        return {k: v for k, v in pairs.items() if v}

    def centre() -> None:
        win.update_idletasks()
        x = max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)
        y = max(0, (win.winfo_screenheight() - win.winfo_reqheight()) // 2)
        win.geometry(f"+{x}+{y}")

    body_bg, head_bg, head_fg = colours["gray1"], colours["petrol"], colours["gray1"]
    base = tkfont.nametofont("TkDefaultFont")
    big = base.copy()
    big.configure(size=base.cget("size") + 5, weight="bold")
    link_font = base.copy()
    link_font.configure(underline=True)
    column = base.measure("0") * 62  # the width follows the font, so any screen scaling fits

    win.configure(**opts(bg=body_bg))
    head = tk.Frame(win, **opts(bg=head_bg))
    head.pack(fill="x")
    tk.Label(head, text="BAM Data Store", font=big, anchor="w", padx=20, pady=14,
             **opts(bg=head_bg, fg=head_fg)).pack(fill="x")
    body = tk.Frame(win, padx=20, pady=14, **opts(bg=body_bg))
    body.pack(fill="both", expand=True)
    status = tk.Label(body, text="Einen Augenblick …", wraplength=column, justify="left", anchor="w",
                      **opts(bg=body_bg, fg=colours["fg"]))
    status.pack(fill="x")
    style = ttk.Style(win)
    if colours["cyan"]:
        try:
            style.theme_use("clam")
            style.configure("Bam.Horizontal.TProgressbar", background=colours["cyan"], **opts(troughcolor=body_bg))
        except tk.TclError:
            pass
    bar = ttk.Progressbar(body, mode="indeterminate", length=column, style="Bam.Horizontal.TProgressbar")
    bar.pack(fill="x", pady=(12, 8))
    bar.start(15)
    buttons = tk.Frame(body, **opts(bg=body_bg))
    buttons.pack(fill="x")
    box_frame = tk.Frame(body, **opts(bg=body_bg))
    text = tk.Text(box_frame, height=9, width=62, wrap="word", state="disabled", relief="flat", font="TkFixedFont",
                   **opts(fg=colours["fg"]))
    scroll = ttk.Scrollbar(box_frame, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)

    def toggle(force: bool | None = None) -> None:
        state["open"] = (not state["open"]) if force is None else force
        if state["open"]:
            box_frame.pack(fill="both", expand=True, pady=(8, 0))
            more.configure(text="Einzelheiten ausblenden")
        else:
            box_frame.pack_forget()
            more.configure(text="Einzelheiten")
        centre()

    more = tk.Button(buttons, text="Einzelheiten", command=toggle, relief="flat", borderwidth=0, cursor="hand2",
                     font=link_font, padx=0, **opts(bg=body_bg, fg=colours["cyan"], activebackground=body_bg,
                                                    activeforeground=colours["cyan"]))
    more.pack(side="left")
    close_button = tk.Button(buttons, text="Schließen", command=win.destroy, padx=14)
    open_button = tk.Button(buttons, text="Trotzdem nur öffnen", padx=14)

    def add_line(line: str) -> None:
        text.configure(state="normal")
        text.insert("end", line + "\n")
        extra = int(text.index("end-1c").split(".")[0]) - 1 - DETAIL_LINES
        if extra > 0:
            text.delete("1.0", f"{extra + 1}.0")
        text.see("end")
        text.configure(state="disabled")

    def finish(result: str) -> None:
        state["running"] = False
        bar.stop()
        if result:
            status.configure(text=result)
            bar.pack_forget()
            close_button.pack(side="right")
            if setup.offer_open:
                open_button.pack(side="right", padx=(0, 8))
            toggle(True)
        else:
            win.after(CLOSE_AFTER_MS, win.destroy)

    def open_only() -> None:
        open_button.pack_forget()
        close_button.pack_forget()
        state["running"] = True
        bar.pack(fill="x", pady=(12, 8), before=buttons)
        bar.start(15)
        threading.Thread(target=lambda: messages.put(("done", setup.open_only())), daemon=True).start()

    open_button.configure(command=open_only)

    def poll() -> None:
        try:
            while True:
                kind, value = messages.get_nowait()
                if kind == "say":
                    status.configure(text=value)
                elif kind == "line":
                    add_line(value)
                elif kind == "done":
                    finish(value)
        except queue.Empty:
            pass
        win.after(100, poll)

    def on_close() -> None:
        if state["running"]:
            if not messagebox.askyesno("BAM Data Store", "Die Einrichtung läuft noch. Wirklich abbrechen?",
                                       parent=win):
                return
            threading.Thread(target=setup.cancel, daemon=True).start()  # taskkill may take seconds
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)

    def front() -> None:
        try:
            win.lift()
            win.attributes("-topmost", True)
            win.after(700, lambda: win.attributes("-topmost", False))
            win.focus_force()
        except Exception:
            pass

    def work() -> None:
        messages.put(("done", setup.run_all()))

    centre()
    front()
    threading.Thread(target=work, daemon=True).start()
    poll()
    win.mainloop()
