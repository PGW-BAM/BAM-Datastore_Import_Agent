"""Fakes for the tests of the set-up pages and "KI verbinden": a jobs runner that never starts a process, a console
starter, a desktop shortcut, and a client that remembers every response (to look for secrets in all of them)."""

from __future__ import annotations

import json
import queue
import time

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


STALE = "Diese Antwort gehört zu einem früheren Stand. Bitte die Seite neu laden."


def stop(kind: str, seq: int = 1, **fields) -> dict:
    """A stop message in the shape of runs.RunView.stop."""
    return {"type": "stop", "seq": seq, "kind": kind, "text": "", "gate": None, "page": None, "embedded_page": None,
            "data": {}, "error": None, **fields}


class FakeRuns:
    """The methods of runs.Runs, without any process: a test sets the view of a project (waiting(), working(), ended())
    and reads what the pages did (started, answers, cancelled). answer() checks the seq like the real one and returns
    `refusal` when set."""

    def __init__(self, workspace=None):
        self.workspace = workspace
        self.views: dict = {}
        self.started: list = []
        self.answers: list = []
        self.cancelled: list = []
        self.subscribed: list = []
        self.unsubscribed: list = []
        self.refusal = ""
        self.start_error = None
        self.stopped = 0

    # the state a test puts in
    def _view(self, project, **kw):
        from bam_app.web.runs import RunView
        base = dict(status="working", stop=None, confirm=None, says=(), events=(), code=None, text="",
                    started=time.time(), seq=None)
        base.update(kw)
        self.views[project] = RunView(**base)
        return self.views[project]

    def waiting(self, project, stop_message=None, confirm=None, **kw):
        if confirm is not None:
            confirm = {"type": "confirm", "seq": kw.get("seq", 1), **confirm}
            return self._view(project, status="waiting", confirm=confirm, seq=confirm["seq"], **{k: v for k, v in kw.items() if k != "seq"})
        return self._view(project, status="waiting", stop=stop_message, seq=stop_message["seq"], **kw)

    def working(self, project, **kw):
        return self._view(project, status="working", **kw)

    def ended(self, project, code=0, text="Fertig.", **kw):
        return self._view(project, status="ended", code=code, text=text, **kw)

    # the interface of runs.Runs
    def start(self, project, provider=None):
        if self.start_error:
            raise ValueError(self.start_error)
        self.started.append((project, provider))

    def view(self, project):
        return self.views.get(project)

    def answer(self, project, payload, seq=None):
        view = self.views.get(project)
        if view is None or view.seq is None:
            return "Im Moment wird keine Antwort erwartet."
        if type(seq) is not int or seq != view.seq:
            return STALE
        if self.refusal:
            return self.refusal
        self.answers.append((project, dict(payload), seq))
        self._view(project, status="working")
        return ""

    def cancel(self, project, wait=False):
        self.cancelled.append(project)

    def stop_all(self):
        self.stopped += 1

    def active(self):
        return any(v.status != "ended" for v in self.views.values())

    def subscribe(self, project):
        q = queue.Queue()
        self.subscribed.append((project, q))
        return q

    def unsubscribe(self, project, q):
        self.unsubscribed.append((project, q))


def app_with_runs(workspace, clock=None):
    """A signed-in app on a work folder whose worker management is a FakeRuns (also after set_workspace)."""
    app, c, token = signed_in(workspace=workspace, clock=clock or Clock())
    runs = FakeRuns(workspace)
    app.state.runs = runs
    app.state.make_runs = lambda folder: runs
    return app, c, token, runs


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
