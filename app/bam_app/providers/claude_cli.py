"""Provider: the person's own Claude Code CLI in headless mode (claude -p).

The CLI works in the task folder with file tools only: no shell, no network tools. The app never touches the
login; signing in is done by the person with `claude auth login`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Callable

from . import models
from .base import Probe, ProviderError, RunResult, Task, as_cost, remove_tree, run_cli, scrub_env, write_log

TOOLS = "Read,Write,Edit,Glob,Grep"
KEY_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
KEEP = ("CLAUDE_CODE_OAUTH_TOKEN",)         # the sign-in of the personal account, if the person made one that way
PROMPT = ("Lies die Datei AUFGABE.md in diesem Ordner und erledige genau diese Aufgabe. Lies nur Dateien in diesem Ordner "
          "und schreibe nur die dort genannten Dateien unter out/. Antworte am Ende mit einem Satz.")
LIMIT_SUBTYPES = ("error_max_turns", "error_max_budget_usd")
PROBE_SECONDS = 60


class ClaudeCli:
    id = "claude_cli"

    def __init__(self, overrides: dict | None = None, personal_account: bool = True, command: list[str] | None = None,
                 isolate: bool = False, drop_env: tuple[str, ...] = ()):
        self.drop_env = tuple(drop_env)            # variables the app takes its own API keys from: never handed to the CLI
        self.overrides = overrides
        self.personal_account = personal_account   # True: subscription login, API keys are kept away from the CLI
        self.command = command
        self.isolate = isolate                     # see plan 1c task 8: skip the person's own hooks, plugins, skills

    def _cmd(self) -> list[str] | None:
        if self.command is not None:
            return self.command or None        # an empty command is no program, not a reason to look further
        exe = shutil.which("claude")
        return [exe] if exe else None

    def _env(self) -> dict:
        return scrub_env(dict(os.environ), self.personal_account, KEY_VARS, KEEP, self.drop_env)

    def probe(self) -> Probe:
        """Asked in a new empty folder, not in the person's current one: the program may load settings from where it starts."""
        folder = None
        try:
            folder = Path(tempfile.mkdtemp(prefix="bam_probe_"))
            return self._probe(folder)
        except Exception as e:      # noqa: BLE001 - a probe never raises
            return Probe(False, "nicht prüfbar", f"Claude Code ließ sich nicht prüfen: {e}")
        finally:
            if folder is not None:
                remove_tree(folder)

    def _probe(self, cwd: Path | None = None) -> Probe:
        cmd = self._cmd()
        if cmd is None:
            return Probe(False, "nicht installiert", "Claude Code installieren: https://claude.com/claude-code")
        v = run_cli(cmd + ["--version"], cwd=cwd, env=self._env(), timeout=PROBE_SECONDS)
        if v.missing:
            return Probe(False, "nicht installiert", "Claude Code installieren: https://claude.com/claude-code")
        if v.timed_out:
            return Probe(False, "antwortet nicht", "Claude Code hat auf die Frage nach der Version nicht geantwortet.")
        m = re.search(r"\d+\.\d+\.\d+", v.stdout)
        if v.code != 0 or not m:
            return Probe(False, "unerwartete Antwort", "Claude Code nennt seine Version nicht. Ist es richtig installiert?")
        version = m.group(0)
        st = run_cli(cmd + ["auth", "status"], cwd=cwd, env=self._env(), timeout=PROBE_SECONDS)
        if st.timed_out:
            return Probe(False, "antwortet nicht", "Claude Code hat auf die Frage nach der Anmeldung nicht geantwortet.", version)
        try:
            status = json.loads(st.stdout)
        except json.JSONDecodeError:
            status = None
        if not isinstance(status, dict):
            return Probe(False, "unerwartete Antwort", "Claude Code nennt den Anmeldestand nicht in der erwarteten Form. "
                         "Im Terminal anmelden: claude auth login", version)
        if status.get("loggedIn") is not True:
            return Probe(False, "nicht angemeldet", "Im Terminal anmelden: claude auth login", version)
        method = status.get("authMethod")
        return Probe(True, "bereit", f"angemeldet über {method if isinstance(method, str) else 'unbekannt'}", version)

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult:
        cmd = self._cmd()
        if cmd is None:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Claude Code ist nicht installiert.")
        try:
            model = models.model_for(self.id, task.tier, self.overrides)
        except ValueError as e:
            return RunResult(False, ProviderError.OTHER, str(e))
        args = cmd + ["-p", "--output-format", "json", "--tools", TOOLS, "--permission-mode", "acceptEdits",
                      "--max-turns", str(task.max_turns), "--no-session-persistence", "--model", model]
        if task.max_cost is not None:
            args += ["--max-budget-usd", str(task.max_cost)]
        if self.isolate:
            args += ["--setting-sources", "project", "--disable-slash-commands"]
        proc = run_cli(args, cwd=task.workdir, env=self._env(), stdin_text=PROMPT, timeout=task.time_limit)
        if proc.missing:
            return RunResult(False, ProviderError.NOT_INSTALLED, "Claude Code ist nicht installiert.")
        if proc.timed_out:
            return RunResult(False, ProviderError.TIMEOUT, f"Claude hat die Zeitgrenze von {task.time_limit} Sekunden überschritten.")
        if proc.too_much:
            return RunResult(False, ProviderError.OTHER, "Das Programm hat zu viel ausgegeben und wurde beendet.")
        if proc.code is None:
            return RunResult(False, ProviderError.OTHER, f"Claude ließ sich nicht starten: {proc.stderr.strip()[:400]}")
        log = self._log(task, proc.stdout)
        try:
            data = json.loads(proc.stdout)
        except (ValueError, RecursionError):      # JSONDecodeError, a number of thousands of digits, deep nesting
            data = None
        if not isinstance(data, dict):
            head = (proc.stdout or proc.stderr).strip()[:400]
            return RunResult(False, ProviderError.OTHER, f"Claude hat keine auswertbare Antwort geliefert: {head}", log=log)
        cost, text = as_cost(data.get("total_cost_usd")), str(data.get("result") or "")
        if proc.code == 0 and not data.get("is_error"):
            return RunResult(True, cost=cost, log=log)
        if data.get("subtype") in LIMIT_SUBTYPES:
            return RunResult(False, ProviderError.LIMIT, "Claude hat die Grenze für Runden oder Kosten erreicht.", cost, log)
        turns = data.get("num_turns")
        if text.startswith("Not logged in") and (turns is None or (type(turns) is int and turns == 0)):
            return RunResult(False, ProviderError.NOT_LOGGED_IN, "Claude ist nicht angemeldet. Im Terminal: claude auth login", cost, log)
        return RunResult(False, ProviderError.OTHER, f"Claude meldet einen Fehler: {text[:400]}", cost, log)

    @staticmethod
    def _log(task: Task, text: str) -> Path | None:
        try:
            return write_log(task, text)
        except OSError:
            return None
