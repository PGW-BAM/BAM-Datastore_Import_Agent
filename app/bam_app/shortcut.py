"""A shortcut "BAM Data Store" on the desktop that starts start_app.bat minimised.

One PowerShell call does the work. The paths travel in environment variables of that child only, never in the
command text, so no character of a path can change the command. The desktop folder is asked of Windows (it may be
redirected, e.g. to OneDrive). The icon is the globe of Windows itself (shell32.dll, number 13): neutral, and it says
"opens in the browser". Neither function raises.

exists() is true only when a shortcut of that name is there AND its target is this folder's start_app.bat, so a moved
folder shows "anlegen" again and create() repairs it. The answer is cached for a minute (the page asks on every view)
and the question has a short time limit.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Callable

NAME = "BAM Data Store.lnk"
TIMEOUT = 20
EXISTS_TIMEOUT = 5
CACHE_SECONDS = 60
ICON = "shell32.dll,13"
_TARGET_VAR = "BAM_APP_LNK_TARGET"
_WORKDIR_VAR = "BAM_APP_LNK_WORKDIR"
_ICON_VAR = "BAM_APP_LNK_ICON"

_DESKTOP = "[Environment]::GetFolderPath('Desktop')"
_CREATE = (
    "$ErrorActionPreference='Stop'; "
    f"$d={_DESKTOP}; "
    f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d '{NAME}')); "
    f"$s.TargetPath=$env:{_TARGET_VAR}; "
    f"$s.WorkingDirectory=$env:{_WORKDIR_VAR}; "
    "$s.WindowStyle=7; "
    f"$s.IconLocation=$env:{_ICON_VAR}; "
    "$s.Description='BAM Data Store'; "
    "$s.Save()"
)
_TARGET = (
    "$ErrorActionPreference='Stop'; "
    f"$p=Join-Path ({_DESKTOP}) '{NAME}'; "
    "if (Test-Path -LiteralPath $p) { (New-Object -ComObject WScript.Shell).CreateShortcut($p).TargetPath }"
)
_FAILED = "Die Verknüpfung auf dem Desktop ließ sich nicht anlegen."

Runner = Callable[[list, dict, int], tuple]
_cache: dict = {}  # str(root) -> (time, bool)


def _run(args: list, env: dict, timeout: int) -> tuple:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags)
    return done.returncode, done.stdout or ""


def _command(text: str) -> list:
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", text]


def _root(root) -> Path:
    return Path(root) if root is not None else Path(__file__).resolve().parents[2]


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def create(root: Path | None = None, *, run: Runner | None = None) -> str:
    """"" when the shortcut is made (or repaired), else one German sentence."""
    root = _root(root)
    _cache.pop(str(root), None)
    try:
        env = dict(os.environ)
        env[_TARGET_VAR] = str(root / "start_app.bat")
        env[_WORKDIR_VAR] = str(root)
        env[_ICON_VAR] = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / ICON)
        code, _ = (run or _run)(_command(_CREATE), env, TIMEOUT)
        if code != 0:
            return _FAILED + " Sie können start_app.bat auch selbst mit der rechten Maustaste auf den Desktop senden."
        _cache[str(root)] = (time.monotonic(), True)
        return ""
    except subprocess.TimeoutExpired:
        return _FAILED + " Windows hat nicht rechtzeitig geantwortet."
    except Exception:
        return _FAILED + " Windows PowerShell ist nicht erreichbar."


def exists(root: Path | None = None, *, run: Runner | None = None, clock: Callable[[], float] = time.monotonic) -> bool:
    """True when the shortcut is on the desktop and points at this folder's start_app.bat."""
    root = _root(root)
    key = str(root)
    if run is None:
        hit = _cache.get(key)
        if hit and clock() - hit[0] < CACHE_SECONDS:
            return hit[1]
    try:
        code, out = (run or _run)(_command(_TARGET), dict(os.environ), EXISTS_TIMEOUT)
    except Exception:
        return False
    answer = code == 0 and bool(out.strip()) and _same(out.strip().splitlines()[0].strip(), str(root / "start_app.bat"))
    if run is None and code == 0:
        _cache[key] = (clock(), answer)
    return answer
