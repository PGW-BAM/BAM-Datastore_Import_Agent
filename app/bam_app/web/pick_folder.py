"""The folder dialog of the operating system, in a child process of the server (see jobs.py):

    python -X utf8 -m bam_app.web.pick_folder [<folder to start in>]

prints one JSON object: {"ok": true, "path": "<chosen folder>"} or {"ok": false, "path": ""} when the person cancelled.
The dialog window stays on top of the browser.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def is_local_folder(text: str) -> bool:
    """An existing folder on this machine. A UNC path (\\\\host\\share, //host/share) or a network drive is never asked
    about: looking at it would make the machine contact that host, and the text comes from a form."""
    if not text or "\x00" in text or text.startswith(("\\\\", "//")):
        return False
    if os.name == "nt":
        drive = os.path.splitdrive(text)[0]
        if drive.startswith(("\\\\", "//")):
            return False
        if len(drive) == 2 and drive[1] == ":":
            import ctypes
            if ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") in (4, 0, 1):      # remote, unknown, no root
                return False
    try:
        return Path(text).is_dir()
    except (OSError, ValueError):
        return False


def start_folder(start: str | None) -> str:
    """Where the dialog opens: the given folder, else its parent, if that is an existing local folder; else the home folder."""
    if start and "\x00" not in start and not start.startswith(("\\\\", "//")):
        if is_local_folder(start):
            return start
        parent = str(Path(start).parent)
        if parent not in (start, ".") and is_local_folder(parent):
            return parent
    return str(Path.home())


def ask(start: str | None) -> str:
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        root.update()
        initial = start_folder(start)
        chosen = filedialog.askdirectory(parent=root, initialdir=initial, mustexist=False,
                                         title="Arbeitsordner auswählen")
    finally:
        root.destroy()
    return str(Path(chosen)) if chosen else ""


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    real = sys.stdout
    sys.stdout = sys.stderr
    try:
        path = ask(args[0] if args else None)
        result = {"ok": bool(path), "path": path}
    except Exception as e:                # noqa: BLE001
        result = {"ok": False, "path": "", "sentence": f"Der Ordnerdialog ließ sich nicht öffnen ({type(e).__name__}). "
                                                       "Bitte tragen Sie den Pfad von Hand ein."}
    finally:
        sys.stdout = real
    real.write(json.dumps(result, ensure_ascii=False) + "\n")
    real.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
