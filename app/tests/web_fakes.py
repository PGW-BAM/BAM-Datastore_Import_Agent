"""Fakes for the tests of the set-up pages and "KI verbinden": a jobs runner that never starts a process, a console
starter, a desktop shortcut, and a client that remembers every response (to look for secrets in all of them)."""

from __future__ import annotations

import json

import pytest

from web_kit import Clock, signed_in

PROVIDERS = ("claude_cli", "vibe_cli", "api_anthropic", "api_openai")


def probe(**states) -> dict:
    """A probe_all answer: every provider "nicht installiert" unless named, e.g. api_openai=("bereit", True)."""
    out = {}
    for pid in PROVIDERS:
        state, ready = states.get(pid, ("nicht installiert", False))
        out[pid] = {"ready": ready, "state": state, "version": "2.30.0" if ready or state == "nicht angemeldet" else "",
                    "detail": "angemeldet über claude.ai" if ready else "Hinweis zum Zustand"}
    return {"ok": True, "providers": out, "problems": []}


class FakeRunner:
    """runner(argv, timeout) of jobs.Jobs: answers by action from `answers` (a dict or a function of argv)."""

    def __init__(self, answers=None):
        self.calls: list[tuple[list[str], float]] = []
        self.answers = answers or {}

    def __call__(self, argv, timeout):
        from bam_app.web.jobs import Outcome
        self.calls.append((list(argv), timeout))
        action = argv[5] if argv[4] == "bam_app.web.probe" else "pick_folder"
        key = action if action in ("probe_all", "pick_folder") else f"{action} {argv[6]}"
        answer = self.answers(argv) if callable(self.answers) else self.answers.get(key, self.answers.get(action))
        if isinstance(answer, Outcome):
            return answer
        if answer is None:
            answer = probe() if action == "probe_all" else {"ok": False, "sentence": "kein Ergebnis im Test"}
        return Outcome(0, json.dumps(answer))

    def actions(self) -> list[str]:
        return [" ".join(a[5:]) if a[4] == "bam_app.web.probe" else "pick_folder " + " ".join(a[5:]) for a, _ in self.calls]


class Starter:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))


class Shortcut:
    def __init__(self, there=False, problem=""):
        self.there, self.problem, self.created = there, problem, 0

    def exists(self):
        return self.there

    def create(self):
        self.created += 1
        if not self.problem:
            self.there = True
        return self.problem


class Recorder:
    """Wraps client.request so that every response (and every redirect on the way) is kept."""

    def __init__(self, client):
        self.responses = []
        inner = client.request

        def request(*args, **kwargs):
            r = inner(*args, **kwargs)
            self.responses.extend(list(r.history) + [r])
            return r
        client.request = request

    def everything(self) -> str:
        parts = []
        for r in self.responses:
            parts.append(r.text)
            parts.append(json.dumps(list(r.headers.items())))
            parts.append(str(r.url))
        return "\n".join(parts)


def app_with_fakes(workspace=None, answers=None, clock=None):
    """A signed-in app whose jobs run at once with a FakeRunner; console starter and shortcut are fakes too."""
    from bam_app.web import jobs, views_ki
    clock = clock or Clock()
    app, c, token = signed_in(workspace=workspace, clock=clock)
    runner = FakeRunner(answers)
    app.state.jobs = jobs.Jobs(runner=runner, clock=clock, background=lambda work: work(), python="python",
                               on_done=views_ki.remember_models(app))
    app.state.open_console = Starter()
    app.state.shortcut = Shortcut()
    return app, c, token, runner


@pytest.fixture
def no_real_children(monkeypatch):
    """No test of these pages starts a real child process: the real runner and the console starter refuse."""
    from bam_app.web import jobs, views_ki

    def refuse(*a, **k):
        raise AssertionError("a test tried to start a real child process")
    monkeypatch.setattr(jobs.ProcessRunner, "__call__", refuse)
    monkeypatch.setattr(views_ki, "open_console", refuse)
