"""What every AI provider looks like to the app. The result of a run is always files under out/."""

from __future__ import annotations

import contextlib
import math
import os
import shutil
import signal
import stat
import subprocess
import tempfile
import time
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
    cost_by_provider: bool = False  # `cost` is the figure the endpoint itself reported ("laut Anbieter"), not an estimate


@dataclass
class Probe:
    ready: bool
    state: str          # bereit | nicht installiert | nicht angemeldet | Version zu alt | antwortet nicht |
    #                     unerwartete Antwort | nicht prüfbar (the last three: the program hangs, says something else,
    #                     or could not be asked)
    detail: str = ""
    version: str = ""


class Provider(Protocol):
    id: str

    def probe(self) -> Probe: ...

    def run(self, task: Task, on_event: Callable[[str], None] | None = None) -> RunResult: ...


@contextlib.contextmanager
def hidden_env(*names: str):
    """The named environment variables are not there while the block runs, and are back exactly as they were after it
    (also after an exception; a name that was absent stays absent). An SDK reads its credentials and its address from
    the environment whenever it builds a client, and it builds a new one for every with_options() or copy()."""
    hidden = {n: os.environ.pop(n) for n in names if n in os.environ}
    try:
        yield
    finally:
        os.environ.update(hidden)


SECRET_PARTS = ("TOKEN", "API_KEY", "APIKEY", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "PRIVATE_KEY",
                "CONNECTION_STRING", "WEBHOOK", "KEYFILE")                 # anywhere in a name
SECRET_WORDS = ("PASS", "PASSPHRASE", "PW", "PWD", "CRED", "CREDS", "AUTH", "DSN", "JWT", "SESSION", "PAT", "SAS",
                "LOGIN")                                                   # a part of a name between _ (or -)
SECRET_LAST = ("KEY", "KEYS")                                              # the last part of a name
NOT_SECRET = ("PWD", "OLDPWD", "SSH_AUTH_SOCK", "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE",
              "CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_SKIP_VERTEX_AUTH",
              "CLAUDE_CODE_API_KEY_HELPER_TTL_MS")      # match a mark, are kept (the last three are switches of Claude Code)
NOT_BY_PART = NOT_SECRET + ("WT_SESSION", "TERM_SESSION_ID", "DBUS_SESSION_BUS_ADDRESS", "NPM_CONFIG_ALWAYS_AUTH")  # the part rules spare these
NOT_BY_PART_PREFIX = ("XDG_SESSION_",)
ALWAYS_DROP = ("OPENBIS", "PYBIS")


def scrub_env(env: dict, personal_account: bool, key_vars: tuple[str, ...] = (), keep: tuple[str, ...] = (),
              also_drop: tuple[str, ...] = ()) -> dict:
    """Environment for a CLI subprocess. Dropped: whatever belongs to openBIS or pybis (in every case), the names in
    also_drop (the variables the app itself takes its API keys from; not the adapter's own key in the API-key account), and every variable whose name
    says it is a secret (token, API key, private key, password, auth, PAT, DSN, JWT, session, ...), so that no other
    service's secret reaches the program. Kept regardless: the names in keep (the provider's own sign-in variables) and
    a few names that only look like secrets (SSH_AUTH_SOCK, the client key of Claude Code); the names in key_vars (its
    own API keys) only when no personal login is meant. Everything else the program needs stays (PATH, the user
    profile, proxies, certificates, ...). Names are compared without regard to case, as Windows does.

    Only names are looked at, never values: a variable with an innocent name that holds a secret (a DATABASE_URL with
    a password in it) is passed on."""
    keep_names = {k.upper() for k in keep} | set(NOT_SECRET)
    key_names = {k.upper() for k in key_vars}
    drop_names = {k.upper() for k in also_drop}
    out = {}
    for name, value in env.items():
        upper = name.upper()
        own_key = upper in key_names and not personal_account      # the adapter's own key in the API-key account
        if any(part in upper for part in ALWAYS_DROP) or (upper in drop_names and not own_key):
            continue
        norm = upper.replace("-", "_")
        words = norm.split("_")
        spared = norm in NOT_BY_PART or norm.startswith(NOT_BY_PART_PREFIX)
        looks_secret = any(part in norm for part in SECRET_PARTS) or (
            not spared and (any(w in SECRET_WORDS for w in words) or words[-1] in SECRET_LAST))
        if upper in keep_names or own_key:
            out[name] = value
        elif upper in key_names or looks_secret:
            continue
        else:
            out[name] = value
    return out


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
    too_much: bool = False  # the program wrote far more than is kept and was stopped


MAX_CLI_OUTPUT = 10 * 1024 * 1024      # bytes kept of each of stdout and stderr
OUTPUT_STOP_FACTOR = 4                 # a program whose output file grows beyond this many times the kept size is stopped
POLL_SECONDS = 0.25                    # the wait for the program is done in slices of this length
CMD_UNSAFE = set("&|<>^%\"!()")        # what cmd.exe reads as something other than text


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


def _kill_group(proc: subprocess.Popen) -> None:
    """Outside Windows: whatever of the program's process group is left. Never raises."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass


def kill_with_me(proc):
    """Windows: a job object that ends every process in it when its handle is closed (or when this process ends, also
    when it is killed hard), with the program in it. proc: a subprocess.Popen, a multiprocessing.Process or the
    process handle itself. Returns what close_job() takes, or None when no job can be made (the caller then goes on
    without; never raises). Elsewhere nothing is done."""
    if os.name != "nt":
        return None
    try:
        handle = getattr(proc, "_handle", None)
        if handle is None:
            handle = getattr(getattr(proc, "_popen", None), "_handle", None)      # multiprocessing.Process (spawn)
        if handle is None and isinstance(proc, int):
            handle = proc
        if handle is None:
            return None
        import ctypes
        from ctypes import wintypes

        class BasicLimits(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", IoCounters),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        job = k.CreateJobObjectW(None, None)
        if not job:
            return None
        info = ExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # ...ExtendedLimitInformation
            k.CloseHandle(job)
            return None
        if not k.AssignProcessToJobObject(job, int(handle)):
            k.CloseHandle(job)
            return None
        return job
    except Exception:                  # noqa: BLE001 - without the job the process-tree kill remains
        return None


def close_job(job) -> None:
    """Close what kill_with_me returned: ends every process still in the job. Never raises."""
    if job:
        try:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle(job)         # ends every process still in the job
        except Exception:              # noqa: BLE001
            pass


def _size(path: Path) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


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
    if os.name == "nt" and args and str(args[0]).lower().endswith((".cmd", ".bat")):
        own = str(args[0])             # the program's path: Python quotes it exactly when it holds a space or a tab, and inside
        quoted = " " in own or "\t" in own
        unsafe = "%!\"" if quoted else CMD_UNSAFE       # quotes cmd.exe reads & | < > ^ ( ) literally
        odd = any((c.isspace() and c not in " \t") or (ord(c) < 32 and c != "\t") or ord(c) == 127 for c in own)   # not quoted by Python
        if odd or any(c in unsafe for c in own):        # (the working folder is never read by cmd.exe)
            return CliRun(None, stderr=f"Das Programm ist eine .cmd-Datei und verträgt diesen Pfad nicht: {own}")
        for arg in args[1:]:           # cmd.exe would read these as something other than text
            if any(c.isspace() or c in CMD_UNSAFE for c in str(arg)):
                return CliRun(None, stderr=f"Das Programm ist eine .cmd-Datei und verträgt dieses Argument nicht: {arg}")
    try:
        tmp = Path(tempfile.mkdtemp(prefix="bam_cli_"))
    except OSError as e:
        return CliRun(None, stderr=str(e))
    proc = job = None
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
                except FileNotFoundError:
                    if cwd is not None and not Path(cwd).is_dir():     # the folder vanished since the check above
                        return CliRun(None, stderr=f"Der Arbeitsordner {cwd} fehlt.")
                    return CliRun(None, missing=True)
                except (OSError, ValueError) as e:
                    return CliRun(None, stderr=str(e))
                job = kill_with_me(proc)
                timed_out = too_much = False
                limit = MAX_CLI_OUTPUT * OUTPUT_STOP_FACTOR
                deadline = time.monotonic() + timeout
                try:
                    while proc.poll() is None:
                        if time.monotonic() >= deadline:
                            timed_out = True
                            break
                        if any(_size(p) > limit for p in (out_p, err_p)):
                            too_much = True
                            break
                        try:
                            proc.wait(POLL_SECONDS)       # returns at once when the program ends
                        except subprocess.TimeoutExpired:
                            pass
                except BaseException:          # Ctrl+C, a cancelled worker: the program must not go on unwatched
                    _stop_tree(proc)
                    raise
                if timed_out or too_much:
                    _stop_tree(proc)
            finally:
                if fin:
                    fin.close()
        stderr = _read_capped(err_p)
        if too_much:
            stderr = stderr.rstrip("\n") + "\nDie Ausgabe des Programms war zu groß und wurde abgeschnitten."
        stopped = timed_out or too_much
        return CliRun(None if stopped else proc.returncode, _read_capped(out_p), stderr, timed_out, too_much=too_much)
    except Exception as e:             # noqa: BLE001 - run_cli never raises (Ctrl+C passes through, after cleanup)
        return CliRun(None, stderr=str(e))
    finally:
        close_job(job)                # ends whatever of the program's tree is still running, also after a normal exit
        if proc is not None:
            _kill_group(proc)
            try:
                proc.wait(timeout=2)   # the program itself is gone before its files are removed
            except (subprocess.SubprocessError, OSError):
                pass
        remove_tree(tmp)


def remove_tree(path: Path, attempts: int = 8) -> None:
    """Remove a folder of ours that processes may still hold files of for a moment (Windows: a program that was just
    stopped, a virus scanner). Retried with short pauses; never raises."""
    for attempt in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.1 * (attempt + 1))
    shutil.rmtree(path, ignore_errors=True)


MAX_PLAUSIBLE_COST = 10_000.0          # USD; a CLI's report of more than this is not believed


def as_cost(value) -> float | None:
    """A cost a CLI reported: a number of at least 0, or None (unknown). Anything else is a claim not to be believed."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        cost = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(cost) or cost < 0 or cost > MAX_PLAUSIBLE_COST:
        return None
    return cost + 0.0                  # -0.0 becomes 0.0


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
