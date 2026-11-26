"""A shortcut "BAM Data Store" on the desktop that starts start_app.bat minimised.

One PowerShell call does the work. The two paths travel in environment variables of that child only, never in the
command text, so no character of a path can change the command. The desktop folder is asked of Windows (it may be
redirected, e.g. to OneDrive). Neither function raises.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Callable

NAME = "BAM Data Store.lnk"
TIMEOUT = 20
_TARGET_VAR = "BAM_APP_LNK_TARGET"
_WORKDIR_VAR = "BAM_APP_LNK_WORKDIR"

_DESKTOP = "[Environment]::GetFolderPath('Desktop')"
_CREATE = (
    "$ErrorActionPreference='Stop'; "
    f"$d={_DESKTOP}; "
    f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d '{NAME}')); "
    f"$s.TargetPath=$env:{_TARGET_VAR}; "
    f"$s.WorkingDirectory=$env:{_WORKDIR_VAR}; "
    "$s.WindowStyle=7; "
    "$s.Description='BAM Data Store'; "
    "$s.Save()"
)
_EXISTS = (
    "$ErrorActionPreference='Stop'; "
    f"if (Test-Path -LiteralPath (Join-Path ({_DESKTOP}) '{NAME}')) {{ 'ja' }} else {{ 'nein' }}"
)
_FAILED = "Die Verknüpfung auf dem Desktop ließ sich nicht anlegen."

Runner = Callable[[list, dict, int], tuple]


def _run(args: list, env: dict, timeout: int) -> tuple:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, creationflags=flags)
    return done.returncode, done.stdout or ""


def _command(text: str) -> list:
    return ["powershell", "-NoProfile", "-NonInteractive", "-Command", text]


def create(root: Path | None = None, *, run: Runner | None = None) -> str:
    """"" when the shortcut is made, else one German sentence."""
    try:
        root = Path(root) if root is not None else Path(__file__).resolve().parents[2]
        env = dict(os.environ)
        env[_TARGET_VAR] = str(root / "start_app.bat")
        env[_WORKDIR_VAR] = str(root)
        code, _ = (run or _run)(_command(_CREATE), env, TIMEOUT)
        if code != 0:
            return _FAILED + " Sie können start_app.bat auch selbst mit der rechten Maustaste auf den Desktop senden."
        return ""
    except subprocess.TimeoutExpired:
        return _FAILED + " Windows hat nicht rechtzeitig geantwortet."
    except Exception:
        return _FAILED + " Windows PowerShell ist nicht erreichbar."


def exists(*, run: Runner | None = None) -> bool:
    """True when the shortcut is already on the desktop."""
    try:
        code, out = (run or _run)(_command(_EXISTS), dict(os.environ), TIMEOUT)
        return code == 0 and out.strip() == "ja"
    except Exception:
        return False
