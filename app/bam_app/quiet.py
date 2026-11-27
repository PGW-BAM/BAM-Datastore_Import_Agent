"""A process without a console must never let a child open one.

The server and its worker run under pythonw: they have no console. On Windows a console program started from such a
process (git, a tool of the repository, a provider's program) gets a NEW console window. That window pops up on the
person's desktop, and with Windows Terminal as the default terminal the hand-over of the new console can leave the
child waiting for ever: seen on 2026-11-27, when `git rev-parse HEAD`, started by tools/build_catalog.py inside the
worker, hung for half an hour behind an empty terminal window and step 1 never ended.

no_console_windows() makes every child of this process windowless unless the caller asks for a console on purpose
(CREATE_NEW_CONSOLE, as the sign-in window of Claude Code does), and gives a child that names no input the null device:
the worker's own input is the pipe of its protocol, which no child may read from.
"""

from __future__ import annotations

import os
import subprocess

_WANTS_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) | getattr(subprocess, "DETACHED_PROCESS", 0x8)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def no_console_windows() -> bool:
    """Apply once per process. True when the rule is in force (always False off Windows)."""
    if os.name != "nt":
        return False
    if getattr(subprocess.Popen, "_bam_quiet", False):
        return True
    plain = subprocess.Popen.__init__

    def quiet(self, *args, **kw):
        flags = kw.get("creationflags") or 0
        if not flags & _WANTS_CONSOLE:
            kw["creationflags"] = flags | _NO_WINDOW
        if kw.get("stdin") is None and kw.get("input") is None and len(args) < 4:     # stdin is the 4th positional
            kw["stdin"] = subprocess.DEVNULL
        plain(self, *args, **kw)

    subprocess.Popen.__init__ = quiet
    subprocess.Popen._bam_quiet = True
    return True
