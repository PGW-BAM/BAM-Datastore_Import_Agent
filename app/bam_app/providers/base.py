"""What every AI provider looks like to the app. The result of a run is always files under out/."""

from __future__ import annotations

import os
import shutil
import signal
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Callable, Protocol


class ProviderError(StrEnum):
    NOT_INSTALLED = "nicht_installiert"
    NOT_LOGGED_IN = "nicht_angemeldet"
    LIMIT = "limit"
    TIMEOUT = "zeit"
    ABORTED = "abbruch"
    OTHER = "sonstiges"


@dataclass(frozen=True)
class Task:
    id: str                    # task name, e.g. "struktur"
    part: str                  # label of the partial run, "" for a single run
    workdir: Path              # contains in/, out/ and AUFGABE.md
    instructions: Path         # AUFGABE.md
    writable: tuple[str, ...]  # file names allowed under out/
    tier: str                  # leicht | mittel | schwer; the adapter picks the model
    max_turns: int
    max_cost: float | None     # USD
    time_limit: int            # seconds

    def __post_init__(self):
        for w in self.writable:
            p = PurePosixPath(w)
            if not w or "\\" in w or ":" in w or p.is_absolute() or ".." in p.parts:
                raise ValueError(f"writable entry not allowed: {w!r}")

    @property
    def out(self) -> Path:
        return self.workdir / "out"

    @property
    def inp(self) -> Path:
        return self.workdir / "in"


@dataclass
class RunResult:
    ok: bool
    error: ProviderError | None = None
    message: str = ""
    cost: float | None = None  # USD; None = unknown (e.g. a subscription login)
    log: Path | None = None


@dataclass
class Probe:
    ready: bool
    state: str          # bereit | nicht installiert | nicht angemeldet | Version zu alt
    detail: str = ""
    version: str = ""


class Provider(Protocol):
    id: str

    def probe(self) -> Probe: ...

    def run(self, task: Task, on_event: Callable[[str], None] | None = None) -> RunResult: ...


def scrub_env(env: dict, personal_account: bool, key_vars: tuple[str, ...] = ()) -> dict:
    """Environment for a CLI subprocess: nothing that belongs to openBIS or pybis (token, personal access token, ...);
    no API key when the personal login is meant. Names are compared without regard to case, as Windows does."""
    drop = {k.upper() for k in key_vars} if personal_account else set()
    return {k: v for k, v in env.items()
            if k.upper() not in drop and "OPENBIS" not in k.upper() and "PYBIS" not in k.upper()}


def is_link(path) -> bool:
    """A symbolic link, a Windows junction or any other reparse point."""
    try:
        st = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False                   # nothing there (yet): a declared output that is not written is no link
    except OSError:
        return True                    # cannot be examined: refuse rather than follow
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


@dataclass
class CliRun:
    code: int | None        # exit code; None when the program could not be started or was stopped
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    missing: bool = False   # the program was not found


MAX_CLI_OUTPUT = 10 * 1024 * 1024      # bytes kept of each of stdout and stderr


def _stop_tree(proc: subprocess.Popen) -> None:
    """Stop the program and everything it started. Never raises."""
    try:
        if os.name == "nt":
            try:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        try:
            proc.kill()                # fallback; harmless when it is gone
        except OSError:
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.SubprocessError:
            pass
    except Exception:                  # noqa: BLE001 - stopping must never raise
        pass


def _read_capped(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            return f.read(MAX_CLI_OUTPUT).decode("utf-8", errors="replace")
    except OSError:
        return ""


def run_cli(args: list[str], cwd: Path | None = None, env: dict | None = None, stdin_text: str | None = None,
            timeout: float = 60) -> CliRun:
    """Run a command-line program to its end or to the time limit. Never raises.

    Output goes to temporary files, not pipes: with pipes a child of the program that survives and holds the pipe
    keeps a timeout from returning on Windows. On the time limit the whole process tree is stopped.
    """
    if cwd is not None and not Path(cwd).is_dir():
        return CliRun(None, stderr=f"Der Arbeitsordner {cwd} fehlt.")
    try:
        tmp = Path(tempfile.mkdtemp(prefix="bam_cli_"))
    except OSError as e:
        return CliRun(None, stderr=str(e))
    try:
        out_p, err_p, in_p = tmp / "stdout.txt", tmp / "stderr.txt", tmp / "stdin.txt"
        if stdin_text is not None:
            in_p.write_text(stdin_text, encoding="utf-8")
        popen_extra = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
                       else {"start_new_session": True})
        with open(out_p, "wb") as fout, open(err_p, "wb") as ferr:
            fin = open(in_p, "rb") if stdin_text is not None else None
            try:
                try:
                    proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=fin if fin else subprocess.DEVNULL,
                                            stdout=fout, stderr=ferr, **popen_extra)
                except FileNotFoundError:      # the work folder was checked above: the program is what is missing
                    return CliRun(None, missing=True)
                except (OSError, ValueError) as e:
                    return CliRun(None, stderr=str(e))
                timed_out = False
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _stop_tree(proc)
            finally:
                if fin:
                    fin.close()
        return CliRun(None if timed_out else proc.returncode, _read_capped(out_p), _read_capped(err_p), timed_out)
    except Exception as e:             # noqa: BLE001 - run_cli never raises
        return CliRun(None, stderr=str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def as_cost(value) -> float | None:
    """A cost a CLI reported: a number of at least 0, or None (unknown). Anything else is a claim not to be believed."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value >= 0 and value == value and value != float("inf") else None


def write_log(task: Task, text: str, name: str = "anbieter.json") -> Path:
    """Write an adapter's log into the work folder of the task.

    The provider process had the folder to itself. Whatever it left under the log's name is removed first, a link
    unfollowed, and the file is created anew: a link there must not make the app write somewhere else.
    """
    path = task.workdir / name
    if os.path.lexists(path):
        try:
            os.unlink(path)            # a file, a hard link, a symbolic link, a junction
        except OSError:
            shutil.rmtree(path)        # a real folder
    with open(path, "x", encoding="utf-8") as f:
        f.write(text)
    return path
