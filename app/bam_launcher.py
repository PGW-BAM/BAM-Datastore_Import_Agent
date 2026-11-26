"""Start without a console: a small window sets the app up (.venv, packages), starts the server and closes.

Standard library only: this file runs with the machine's own Python, before anything is installed. It is started by
launcher.pyw (pythonw, no console) which start_app.bat starts. The steps are methods of Setup and take everything that
touches the outside world as an argument (run, spawn, is_alive, clock, sleep), so tests drive them without tkinter,
pip, venv or a real server. main() only builds the window and wires it.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

MIN_PYTHON = (3, 11)
FULL_EXTRAS = "standard,openbis,anthropic,openai,keys,web"
CORE_EXTRAS = "web,keys"
WAIT_SECONDS = 40
CLOSE_AFTER_MS = 1500
DETAIL_LINES = 200

_TOKENS = {"petrol": "bam-petrol", "cyan": "bam-cyan", "gray1": "gray-1", "fg": "fg"}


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


class Setup:
    """The steps of the start. run(args, on_line) -> exit code; spawn(args) -> object with poll()."""

    def __init__(self, root: Path, home: Path, *, run=None, spawn=None, say: Callable[[str], None] = lambda s: None,
                 detail: Callable[[str], None] = lambda s: None, version=None, python_exe: Path | None = None,
                 is_alive=pid_alive, clock=time.time, sleep=time.sleep, base_env=None):
        self.root, self.home = Path(root), Path(home)
        self.run = run or self._run
        self.spawn = spawn or self._spawn
        self.say, self.detail = say, detail
        self.version = tuple(version) if version else tuple(sys.version_info[:3])
        if python_exe is None:
            exe = Path(sys.executable)
            python_exe = exe.with_name("python.exe")
            if not python_exe.exists():
                python_exe = exe
        self.python_exe = Path(python_exe)
        self.is_alive, self.clock, self.sleep = is_alive, clock, sleep
        self.base_env = os.environ if base_env is None else base_env
        self.kill_tree = kill_tree
        self.cancelled = False
        self.partial = False
        self._pids: set = set()
        self._lock = threading.Lock()
        self._child = None
        self._started = 0.0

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

    # ------------------------------------------------------------ cancel
    def track(self, pid: int) -> None:
        with self._lock:
            self._pids.add(pid)

    def untrack(self, pid: int) -> None:
        with self._lock:
            self._pids.discard(pid)

    def cancel(self) -> None:
        self.cancelled = True
        with self._lock:
            pids = list(self._pids)
        for pid in pids:
            self.kill_tree(pid)

    def _check_cancelled(self) -> None:
        if self.cancelled:
            raise SetupError("Die Einrichtung wurde abgebrochen.")

    # ------------------------------------------------------------ the real process helpers
    def _run(self, args, on_line) -> int:
        proc = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, creationflags=_no_window(), text=True, encoding="utf-8",
                                errors="replace")
        self.track(proc.pid)
        try:
            for line in proc.stdout:
                on_line(line.rstrip("\r\n"))
            return proc.wait()
        finally:
            self.untrack(proc.pid)

    def _spawn(self, args):
        flags = _no_window() | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        proc = subprocess.Popen(list(args), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
        self.track(proc.pid)
        return proc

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

    def ensure_venv(self) -> None:
        if self.venv_python.exists():
            return
        self.say("Die App wird eingerichtet. Das geschieht einmalig und dauert einige Minuten.")
        code = self.run([str(self.python_exe), "-m", "venv", str(self.venv)], self.detail)
        self._check_cancelled()
        if code != 0 or not self.venv_python.exists():
            raise SetupError(f"Die Umgebung ließ sich nicht anlegen: {self.venv}")

    def _digest(self) -> str:
        return hashlib.sha256((self.root / "app" / "pyproject.toml").read_bytes()).hexdigest()

    def _pip(self, extras: str) -> int:
        spec = str(self.root / "app") + f"[{extras}]"
        return self.run([str(self.venv_python), "-m", "pip", "install", "--disable-pip-version-check", "-e", spec],
                        self.detail)

    def ensure_install(self) -> None:
        digest = self._digest()
        try:
            lines = self.marker.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        if lines and lines[0].strip() == digest:
            self.partial = len(lines) > 1 and lines[1].strip() == "teilweise"
            return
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
            try:
                self.marker.unlink()
            except OSError:
                pass
            raise SetupError(
                "Die Installation ist nicht gelungen. Häufige Ursachen: kein Zugang zum Paketverzeichnis, z. B. weil "
                "der Proxy nicht eingestellt ist; oder das Python, mit dem die Umgebung angelegt wurde, gibt es nicht "
                f"mehr: dann den Ordner {self.venv} löschen und die App erneut starten.")
        self.marker.write_text(digest + ("\nteilweise\n" if partial else "\n"), encoding="utf-8")
        self.partial = partial
        if partial:
            self.say(PARTIAL_SENTENCE)

    def start_server(self) -> None:
        self._check_cancelled()
        args = [str(self.venv / "Scripts" / "pythonw.exe"), "-m", "bam_app"]
        args.append("serve")
        workspace = str(self.base_env.get("BAM_APP_WORKSPACE", "") or "").strip()
        if workspace:  # serve has its own option, after the sub-command
            args += ["--workspace", workspace]
        self.say("Die App wird gestartet …")
        self._started = self.clock()
        try:
            self._child = self.spawn(args)
        except OSError as e:
            self.detail(str(e))
            raise SetupError(self._not_started()) from e

    def _not_started(self) -> str:
        return f"Die App ließ sich nicht starten. Näheres steht in der Protokolldatei: {self.log_file}"

    def _server_ready(self) -> bool:
        """The state file is newer than the start of step d and names a process that is alive. Only the pid is read."""
        try:
            if self.state_file.stat().st_mtime < self._started - 1:
                return False
            pid = json.loads(self.state_file.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            return False
        return bool(self.is_alive(pid))

    def wait_ready(self) -> None:
        begin = self.clock()
        while True:
            self._check_cancelled()
            if self._server_ready():
                return
            code = self._child.poll() if self._child is not None else None
            if code is not None:
                if code == 0:
                    return
                raise SetupError(self._not_started())
            if self.clock() - begin >= WAIT_SECONDS:
                raise SetupError(f"Die App hat sich nach {WAIT_SECONDS} Sekunden nicht gemeldet. "
                                 f"Näheres steht in der Protokolldatei: {self.log_file}")
            self.sleep(0.25)

    def run_all(self) -> str:
        """All steps; "" on success, else the sentence for the person."""
        try:
            self.check()
            self.ensure_venv()
            self.ensure_install()
            self.start_server()
            self.wait_ready()
        except SetupError as e:
            return str(e)
        except Exception as e:  # the window must always get a sentence
            self.detail(f"{type(e).__name__}: {e}")
            return "Bei der Einrichtung ist etwas Unerwartetes schiefgegangen. Einzelheiten stehen unten."
        text = "Die App ist in Ihrem Browser geöffnet. Dieses Fenster schließt sich gleich."
        self.say(text + (" " + PARTIAL_SENTENCE if self.partial else ""))
        return ""


PARTIAL_SENTENCE = "Einige Zusatzpakete fehlen; die App läuft trotzdem, manche Funktionen sind eingeschränkt."


# ---------------------------------------------------------------- the window

def main() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    home = Path.home()
    colours = read_colours(root_dir / "tools" / "bam_tokens.css")
    try:
        import tkinter as tk
        from tkinter import font as tkfont, messagebox, ttk
    except ImportError:
        Setup(root_dir, home).run_all()
        return

    messages: queue.Queue = queue.Queue()
    setup = Setup(root_dir, home, say=lambda s: messages.put(("say", s)), detail=lambda s: messages.put(("line", s)))
    state = {"running": True, "open": False}

    win = tk.Tk()
    win.title("BAM Data Store")
    win.resizable(False, False)
    width, height_closed, height_open = 520, 260, 470

    def place(height: int) -> None:
        win.update_idletasks()
        x = max(0, (win.winfo_screenwidth() - width) // 2)
        y = max(0, (win.winfo_screenheight() - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")

    def opts(**pairs) -> dict:
        return {k: v for k, v in pairs.items() if v}

    body_bg, head_bg, head_fg = colours["gray1"], colours["petrol"], colours["gray1"]
    base = tkfont.nametofont("TkDefaultFont")
    big = base.copy()
    big.configure(size=base.cget("size") + 5, weight="bold")
    link_font = base.copy()
    link_font.configure(underline=True)

    win.configure(**opts(bg=body_bg))
    head = tk.Frame(win, **opts(bg=head_bg))
    head.pack(fill="x")
    tk.Label(head, text="BAM Data Store", font=big, anchor="w", padx=20, pady=14,
             **opts(bg=head_bg, fg=head_fg)).pack(fill="x")
    body = tk.Frame(win, padx=20, pady=14, **opts(bg=body_bg))
    body.pack(fill="both", expand=True)
    status = tk.Label(body, text="Einen Augenblick …", wraplength=width - 40, justify="left", anchor="w",
                      **opts(bg=body_bg, fg=colours["fg"]))
    status.pack(fill="x")
    style = ttk.Style(win)
    if colours["cyan"]:
        try:
            style.theme_use("clam")
            style.configure("Bam.Horizontal.TProgressbar", background=colours["cyan"],
                            **opts(troughcolor=body_bg))
        except tk.TclError:
            pass
    bar = ttk.Progressbar(body, mode="indeterminate", length=width - 40, style="Bam.Horizontal.TProgressbar")
    bar.pack(fill="x", pady=(12, 8))
    bar.start(15)
    buttons = tk.Frame(body, **opts(bg=body_bg))
    buttons.pack(fill="x")
    box = tk.Frame(body, **opts(bg=body_bg))
    text = tk.Text(box, height=9, wrap="word", state="disabled", relief="flat", font="TkFixedFont",
                   **opts(fg=colours["fg"]))
    scroll = ttk.Scrollbar(box, command=text.yview)
    text.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)

    def toggle(force: bool | None = None) -> None:
        state["open"] = (not state["open"]) if force is None else force
        if state["open"]:
            box.pack(fill="both", expand=True, pady=(8, 0))
            more.configure(text="Einzelheiten ausblenden")
            place(height_open)
        else:
            box.pack_forget()
            more.configure(text="Einzelheiten")
            place(height_closed)

    more = tk.Button(buttons, text="Einzelheiten", command=toggle, relief="flat", borderwidth=0, cursor="hand2",
                     font=link_font, padx=0, **opts(bg=body_bg, fg=colours["cyan"], activebackground=body_bg,
                                                    activeforeground=colours["cyan"]))
    more.pack(side="left")
    close_button = tk.Button(buttons, text="Schließen", command=win.destroy, padx=14)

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
            toggle(True)
        else:
            win.after(CLOSE_AFTER_MS, win.destroy)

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
            setup.cancel()
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)

    def work() -> None:
        messages.put(("done", setup.run_all()))

    place(height_closed)
    threading.Thread(target=work, daemon=True).start()
    poll()
    win.mainloop()
