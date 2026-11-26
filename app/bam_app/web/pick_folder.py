"""The folder dialog of the operating system, in a child process of the server (see jobs.py):

    python -X utf8 -m bam_app.web.pick_folder [<folder to start in>]

prints one JSON object: {"ok": true, "path": "<chosen folder>"} or {"ok": false, "path": ""} when the person cancelled.
The dialog window stays on top of the browser.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def ask(start: str | None) -> str:
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        root.update()
        initial = start if start and Path(start).is_dir() else (str(Path(start).parent) if start and Path(start).parent.is_dir()
                                                               else str(Path.home()))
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
