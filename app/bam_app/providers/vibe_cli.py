"""Provider: the person's own Mistral Vibe CLI in programmatic mode.

Measured on 2026-11-24 with vibe 2.26.1: the built-in agent accept-edits writes files without asking and refuses
shell calls; --enabled-tools limits the model to the four file tools; export.json under --output-dir carries
outcome, stop reason, error and cost. The agent auto-approve is disabled on purpose on BAM machines and is never used.

The report lies in a folder the model can write to with its own file tools, so what it says is a claim: it is read
defensively and never through a link.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Callable

from . import models
from .base import Probe, ProviderError, RunResult, Task, as_cost, is_link, remove_tree, run_cli, scrub_env, write_log

TOOLS = ("read_file", "write_file", "edit", "grep")
KEY_VARS = ("MISTRAL_API_KEY",)
KEEP = ()
MIN_VERSION = (2, 26)
LOGIN_WORDS = re.compile(r"\b401\b|unauthori[sz]ed|invalid api key|not logged in|authentication", re.I)
PROBE_SECONDS = 60
MAX_REPORT_BYTES = 1024 * 1024


def _remove_logdir(logdir: Path) -> bool:
    """Make sure nothing is under the report folder's name. False: something stays that must not be written through."""
    if is_link(logdir):
        for remove in (os.unlink, os.rmdir):        # a link is removed, never followed
            try:
                remove(logdir)
                break
            except OSError:
                continue
    else:
        shutil.rmtree(logdir, ignore_errors=True)    # never read the report of an earlier run
    return not is_link(logdir)


def _read_report(logdir: Path) -> dict | None:
    """The report of the run, or None when there is none: missing, a link, not a regular file, too big or not a JSON object."""
    path = logdir / "export.json"
    try:
        if is_link(logdir) or is_link(path) or not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(path, "rb") as f:
            data = json.loads(f.read(MAX_REPORT_BYTES).decode("utf-8"))
    except (OSError, ValueError, RecursionError):    # JSONDecodeError, UnicodeDecodeError and a huge number are ValueErrors
        return None
    return data if isinstance(data, dict) else None


NO_OWN_KEY = ("In den Einstellungen ist ein eigener Schlüssel für Vibe gewählt, aber keiner gespeichert. Speichern Sie ihn "
              "auf der Seite „KI verbinden“ oder schalten Sie die Auswahl aus; dann gilt die Anmeldung von Vibe selbst.")
MAX_SCRUB_BYTES = 5 * 1024 * 1024       # a file in the report folder bigger than this is removed, not cleaned


def _scrub_folder(folder: Path, needles: list[str]) -> None:
    """Every regular file below the folder (never through a link) with each needle replaced by ***, written back
    atomically; a file bigger than MAX_SCRUB_BYTES is removed. A link (also a junction) is neither followed nor entered.
    Never raises."""
    if not needles or is_link(folder) or not folder.is_dir():
        return
    binary = [n.encode("utf-8") for n in needles]
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                if is_link(path):
                    continue
                mode = os.lstat(path).st_mode
                if stat.S_ISDIR(mode):
                    stack.append(path)
                elif stat.S_ISREG(mode):
                    _scrub_file(path, binary)
            except OSError:
                continue


def _scrub_file(path: Path, needles: list[bytes]) -> None:
    if os.lstat(path).st_size > MAX_SCRUB_BYTES:
        os.unlink(path)
        return
    data = path.read_bytes()
    clean = data
    for needle in needles:
        clean = clean.replace(needle, b"***")
    if clean == data:
        return
    # a new file with a name nobody can have planted (mkstemp creates it exclusively: a link under a guessed name is not
    # written through), then it replaces the original
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".bam-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(clean)
        os.replace(tmp_name, path)
    finally:
        if os.path.lexists(tmp_name):
            os.unlink(tmp_name)


class VibeCli:
    id = "vibe_cli"

    def __init__(self, overrides: dict | None = None, personal_account: bool = True, command: list[str] | None = None,
                 grace: int = 30, drop_env: tuple[str, ...] = (), api_key: str | None = None, own_key: bool = False):
        self.drop_env = tuple(drop_env)     # variables the app takes its own API keys from: never handed to Vibe
        self.overrides = overrides
        self.personal_account = personal_account
        self.command = command
        self.grace = grace          # seconds on top of Vibe's own --time-limit before the app stops the process
        self._api_key = api_key or None     # the app's own key for Vibe: only in the environment of its process; never logged or shown
        self.own_key = bool(own_key) or bool(self._api_key)    # the settings chose the app's own key (stored or not)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    @property
    def has_key(self) -> bool:
        """Whether the adapter hands Vibe a key of its own."""
        return bool(self._api_key)

    def _lacks_key(self) -> bool:
        """The settings chose the app's own key for Vibe but there is none."""
        return self.own_key and not self._api_key

    def _needles(self) -> list[str]:
        """The key as it may appear in a text: as it is and as inside a JSON string."""
        if not self._api_key:
            return []
        escaped = json.dumps(self._api_key)[1:-1]
        return [self._api_key] + ([escaped] if escaped != self._api_key else [])

    def _clean(self, text):
        """text without the adapter's own key (also in its JSON-escaped form), should the program have echoed it."""
        if isinstance(text, str):
            for needle in self._needles():
                text = text.replace(needle, "***")
        return text

    def _cmd(self) -> list[str] | None:
        if self.command is not None:
            return self.command or None        # an empty command is no program, not a reason to look further
        exe = shutil.which("vibe")
        return [exe] if exe else None

    def _env(self, with_key: bool = True) -> dict:
        env = scrub_env(dict(os.environ), self.personal_account, KEY_VARS, KEEP, self.drop_env)
        env["PYTHONIOENCODING"] = "utf-8"
        if self._api_key and with_key:          # after scrub_env, so that neither personal_account nor drop_env removes it
            env["MISTRAL_API_KEY"] = self._api_key
        return env

    def probe(self) -> Probe:
        """Asked in a new empty folder, not in the person's current one: the program may load settings from where it starts.
        The question for the version does not get the app's key. When the settings choose an own key and none is stored,
        the adapter is not ready (it never falls back to Vibe's own login or to a variable it inherited)."""
        if self._lacks_key():
            return Probe(False, "nicht angemeldet", NO_OWN_KEY)
        folder = None
        try:
            folder = Path(tempfile.mkdtemp(prefix="bam_probe_"))
            return self._probe(folder)
        except Exception as e:      # noqa: BLE001 - a probe never raises
            return Probe(False, "nicht prüfbar", f"Vibe ließ sich nicht prüfen: {self._clean(str(e))}")
        finally:
            if folder is not None:
                remove_tree(folder)

    def _probe(self, cwd: Path | None = None) -> Probe:
        cmd = self._cmd()
        install = "Mistral Vibe installieren: uv tool install mistral-vibe"
        if cmd is None:
            return Probe(False, "nicht installiert", install)
        out = run_cli(cmd + ["--version"], cwd=cwd, env=self._env(with_key=False), timeout=PROBE_SECONDS)
        if out.missing:
            return Probe(False, "nicht installiert", install)
        if out.timed_out:
            return Probe(False, "antwortet nicht", "Vibe hat auf die Frage nach der Version nicht geantwortet.")
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", out.stdout)
        if out.code != 0 or not m:
            return Probe(False, "unerwartete Antwort", "Vibe nennt seine Version nicht. Ist es richtig installiert?")
        version = m.group(0)
        if (int(m.group(1)), int(m.group(2))) < MIN_VERSION:
            need = ".".join(map(str, MIN_VERSION))
            return Probe(False, "Version zu alt", f"Die App braucht Vibe ab {need}. Aktualisieren: vibe update", version)
        return Probe(True, "bereit", "Die Anmeldung zeigt sich erst beim ersten Lauf (vibe --setup richtet sie ein).", version)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        if self._lacks_key():
            return RunResult(False, ProviderError.NOT_LOGGED_IN, NO_OWN_KEY)
        try:
            return self._run(task)
        finally:
            if self._api_key:      # whatever the program left in its report folder: after the report was read
                _scrub_folder(task.workdir / "vibe", self._needles())

    def _run(self, task: Task) -> RunResult:
        cmd = self._cmd()
        if cmd is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Mistral Vibe ist nicht installiert.")
        try:
            model = models.model_for(self.id, task.tier, self.overrides)
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        logdir = task.workdir / "vibe"
        if not _remove_logdir(logdir):
            return RunResult(False, ProviderError.OTHER, "Im Arbeitsordner liegt eine Verknüpfung „vibe“, die sich nicht entfernen lässt.")
        args = cmd + ["--prompt-file", task.instructions.name, "--output", "json", "--workdir", ".",
                      "--output-dir", logdir.name, "--agent", "accept-edits", "--trust",
                      "--max-turns", str(task.max_turns), "--time-limit", str(task.time_limit)]
        for tool in TOOLS:
            args += ["--enabled-tools", tool]
        if task.max_cost is not None:
            args += ["--max-price", str(task.max_cost)]
        env = self._env()
        if model:
            env["VIBE_ACTIVE_MODEL"] = model
        proc = run_cli(args, cwd=task.workdir, env=env, timeout=task.time_limit + self.grace)
        if proc.missing:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Mistral Vibe ist nicht installiert.")
        if proc.timed_out:
            return RunResult(False, ProviderError.TIMEOUT, f"Vibe hat die Zeitgrenze von {task.time_limit} Sekunden überschritten.")
        if proc.too_much:
            return RunResult(False, ProviderError.OTHER, "Das Programm hat zu viel ausgegeben und wurde beendet.")
        if proc.code is None:
            return RunResult(False, ProviderError.OTHER, f"Vibe ließ sich nicht starten: {self._clean(proc.stderr).strip()[:400]}")
        try:
            log = write_log(task, self._clean(proc.stdout))
        except OSError:
            log = None
        export = _read_report(logdir)
        if export is None:
            head = self._clean(proc.stderr or proc.stdout).strip()[:400]
            return RunResult(False, ProviderError.OTHER, f"Vibe hat ohne Bericht aufgehört (Exit-Code {proc.code}): {head}")
        cost = as_cost(export.get("cost_usd"))
        if proc.code == 0 and export.get("outcome") == "finished":
            return RunResult(True, cost=cost, log=log)
        reason = export["stop_reason"] if isinstance(export.get("stop_reason"), str) else ""
        error = export.get("error")
        text = error.get("message") if isinstance(error, dict) else None
        message = (text if isinstance(text, str) else "") or proc.stderr.strip()
        message = self._clean(message)[:400]
        if proc.code == 3:
            kind = ProviderError.TIMEOUT if "time" in reason else ProviderError.LIMIT
            return RunResult(False, kind, f"Vibe hat eine Grenze erreicht ({reason or 'ohne Angabe'}).", cost, log)
        if LOGIN_WORDS.search(message):
            return RunResult(False, ProviderError.NOT_LOGGED_IN, "Vibe ist nicht angemeldet. Im Terminal: vibe --setup", cost, log)
        return RunResult(False, ProviderError.OTHER, f"Vibe meldet einen Fehler: {message}", cost, log)
