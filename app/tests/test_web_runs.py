"""The manager of the worker processes: answers are checked before they are written; real workers are started, answered,
cancelled and killed."""

from __future__ import annotations

import io
import json
import os
import queue
import sys
import time
from pathlib import Path

import kit
import pytest
from test_cli import write_lock
from test_web_worker import APP, TOKEN, environment, replay_folder

from bam_app.web import runs as runs_module
from bam_app.web.runs import RunView, Runs, _Run

SECONDS = 90


# --------------------------------------------------------------------------------------------
# answers: the shape is checked before anything is written


class Pipe:
    """The stdin of a worker that never runs: keeps what is written."""

    def __init__(self):
        self.data = io.BytesIO()
        self.closed = False

    def write(self, data):
        self.data.write(data)

    def flush(self):
        pass

    def close(self):
        self.closed = True

    def lines(self):
        return [json.loads(x) for x in self.data.getvalue().decode("utf-8").splitlines()]


class Proc:
    pid = 0

    def __init__(self):
        self.stdin = Pipe()

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def waiting(root, stop: dict | None = None, confirm: dict | None = None, project: str = "synthese"):
    """A Runs that holds a run which waits for an answer to the given stop (or confirm)."""
    runs = Runs(root)
    run = _Run(project, Proc(), None)
    runs._runs[project] = run
    run.status, run.open = "waiting", True
    if confirm is not None:
        run.confirm = confirm
    else:
        run.stop = {"type": "stop", "error": None, "gate": None, "page": None, "embedded_page": None, "text": "", **stop}
    return runs, run


STOPS = {
    "fragen": {"kind": "fragen", "data": {"fragen": [{"id": "ablauf", "frage": "?"}, {"id": "zweit", "frage": "?"}]}},
    "freigabe": {"kind": "freigabe", "gate": "A", "data": {"shown": {}}},
    "vorprojekt": {"kind": "vorprojekt", "data": {"precedents": [{"project": "synthese", "title": "T", "name_de": "N"}]}},
    "senden": {"kind": "senden", "data": {"issue": "i", "mail": "m", "url": "u"}},
    "openbis": {"kind": "openbis", "data": {"action": "lesen", "instance": "https://x"}},
    "bestaetigen": {"kind": "openbis", "data": {"action": "anlegen", "instance": "https://x", "confirm": True, "plan": "p"}},
}

GOOD = {
    "fragen": [{"answers": {"ablauf": "Text"}}, {"answers": {}}, {"answers": {"ablauf": "", "zweit": "x" * 20_000}}],
    "freigabe": [{"text": "A freigegeben"}, {"text": "Bitte ändern" + "x" * 49_000}],
    "vorprojekt": [{"pick": None, "mode": "new", "note": "Grund"}, {"pick": "synthese", "mode": "adopt"},
                   {"pick": "synthese", "mode": "adapt", "note": "anders"}],
    "senden": [{"link": "https://github.com/BAMresearch/bam-masterdata/issues/42"}],
    "openbis": [{"token": "t" * 4_096}, {"user": "anna", "password": "geheim"}],
    "bestaetigen": [{"confirm": True}, {"confirm": False}],
}

BAD = {
    "fragen": [{"answers": "Text"}, {"answers": {"gibt-es-nicht": "x"}}, {"answers": {"ablauf": 5}}, {"answers": {"ablauf": None}},
               {"answers": {"ablauf": "x" * 20_001}}, {"answers": {"ablauf": "a"}, "extra": 1}, {}, {"text": "x"},
               {"answers": {"ablauf": "x" * 20_000, "zweit": "x" * 20_000, "dritt": "x"}}],
    "freigabe": [{"text": 5}, {"text": ""}, {"text": "   "}, {"text": "x" * 50_001}, {"text": "A", "mehr": 1}, {}, {"link": "x"},
                 {"text": ["A"]}, {"type": "answer", "text": "A"}],
    "vorprojekt": [{"mode": "x"}, {"mode": 5}, {}, {"pick": "synthese"}, {"pick": 5, "mode": "adopt"}, {"mode": "new", "note": 5},
                   {"mode": "new", "note": "x" * 5_001}, {"mode": "new", "extra": 1}],
    "senden": [{"link": 5}, {"link": ""}, {"link": "x" * 2_001}, {"link": "x", "mehr": 1}, {}, {"url": "x"}],
    "openbis": [{"token": 5}, {"token": ""}, {"token": "t" * 4_097}, {"user": "a"}, {"password": "a"}, {"user": "a", "password": ""},
                {"user": "a", "password": "p" * 4_097}, {"token": "t", "user": "a"}, {"token": "t", "password": "p"}, {},
                {"confirm": True}, {"user": 1, "password": 2}],
    "bestaetigen": [{"confirm": "ja"}, {"confirm": 1}, {}, {"confirm": True, "x": 1}, {"token": "t"}],
}


@pytest.mark.parametrize("kind", list(STOPS))
def test_a_good_answer_is_written_as_one_line_and_the_stop_is_closed(root, kind):
    for payload in GOOD[kind]:
        runs, run = waiting(root, STOPS[kind])
        assert runs.answer("synthese", dict(payload)) == ""
        (line,) = run.proc.stdin.lines()
        assert line == {"type": "answer", **payload} or (kind == "vorprojekt" and line["mode"] == payload["mode"])
        assert run.open is False and run.stop is None and run.status == "working"
        assert runs.answer("synthese", dict(payload)) != ""             # the same stop is not answered twice
        assert len(run.proc.stdin.lines()) == 1


@pytest.mark.parametrize("kind", list(STOPS))
def test_every_wrong_shape_is_refused_with_a_sentence_and_nothing_is_written(root, kind):
    for payload in BAD[kind]:
        runs, run = waiting(root, STOPS[kind])
        refusal = runs.answer("synthese", payload)
        assert isinstance(refusal, str) and refusal, payload
        assert run.proc.stdin.lines() == [] and run.open is True and run.stop is not None, payload


def test_an_answer_needs_an_open_stop_of_a_project_of_the_workspace(root):
    runs = Runs(root)
    assert runs.answer("synthese", {"text": "A freigegeben"})                       # no worker at all
    assert runs.answer("gibt_es_nicht", {"text": "A freigegeben"})                  # not a project of the workspace
    assert runs.answer("../synthese", {"text": "x"}) and runs.answer("", {}) and runs.answer(None, {})
    runs, run = waiting(root, STOPS["freigabe"])
    assert runs.answer("synthese", ["text"]) and runs.answer("synthese", None) and runs.answer("synthese", "x")
    run.open = False
    assert runs.answer("synthese", {"text": "A freigegeben"})                       # the stop was answered already
    run.open, run.status = True, "ended"
    assert runs.answer("synthese", {"text": "A freigegeben"})                       # the worker has ended
    assert run.proc.stdin.lines() == []


def test_a_confirm_is_answered_with_ok_and_the_id_of_the_open_question(root):
    runs, run = waiting(root, confirm={"id": "consent", "text": "Einverstanden?"})
    for bad in ({"ok": "ja"}, {}, {"ok": True, "id": "unlock"}, {"ok": True, "x": 1}, {"confirm": True}):
        assert runs.answer("synthese", bad) and run.proc.stdin.lines() == []
    assert runs.answer("synthese", {"ok": True, "id": "consent"}) == ""
    assert run.proc.stdin.lines() == [{"type": "confirm", "id": "consent", "ok": True}]
    assert run.confirm is None and run.status == "working"


def test_a_token_or_password_is_written_to_the_pipe_and_kept_nowhere_else(root, caplog):
    runs, run = waiting(root, STOPS["openbis"])
    assert runs.answer("synthese", {"user": "marker-user", "password": TOKEN}) == ""
    assert TOKEN in run.proc.stdin.data.getvalue().decode("utf-8")
    view = runs.view("synthese")
    assert TOKEN not in repr(view) and "marker-user" not in repr(view)
    assert all(TOKEN not in repr(v) for k, v in vars(run).items() if k not in ("proc",))
    assert TOKEN not in caplog.text

    # an exception while writing does not carry the payload either
    runs, run = waiting(root, STOPS["openbis"])

    class Broken(Pipe):
        def write(self, data):
            raise OSError(data)                       # an error whose text is the line that was written

    run.proc.stdin = Broken()
    refusal = runs.answer("synthese", {"token": TOKEN})
    assert refusal and TOKEN not in refusal
    runs, run = waiting(root, STOPS["openbis"])
    run.proc.stdin = Broken()
    run.proc.stdin.flush = lambda: (_ for _ in ()).throw(ValueError(TOKEN))
    assert TOKEN not in runs.answer("synthese", {"token": TOKEN})


def test_messages_of_the_worker_are_collected_in_a_frozen_view(root):
    runs = Runs(root)
    run = _Run("synthese", Proc(), None)
    runs._runs["synthese"] = run
    q = runs.subscribe("synthese")
    handle = runs._handle
    handle(run, {"type": "hello", "project": "synthese", "pid": 1})
    assert runs.view("synthese").status == "working" and q.get_nowait() == {"type": "changed"}
    for i in range(300):
        handle(run, {"type": "say", "text": f"Zeile {i}"})
    for i in range(80):
        handle(run, {"type": "event", "text": f"Ereignis {i}"})
    handle(run, {"type": "say", "text": "x" * 5_000})
    handle(run, {"type": "stop", "kind": "fragen", "text": "?", "data": {"fragen": []}})
    view = runs.view("synthese")
    assert isinstance(view, RunView) and view.status == "waiting" and view.stop["kind"] == "fragen"
    assert len(view.says) == 200 and view.says[-1] == "x" * runs_module.SAY_CHARS and len(view.events) == 50
    assert view.events[-1] == "Ereignis 79" and view.code is None
    with pytest.raises(Exception):
        view.status = "ended"                                          # frozen
    handle(run, {"type": "working"})
    assert runs.view("synthese").status == "working" and runs.view("synthese").stop is None
    handle(run, {"type": "confirm", "id": "consent", "text": "Einverstanden?"})
    assert runs.view("synthese").confirm == {"id": "consent", "text": "Einverstanden?"} and runs.view("synthese").status == "waiting"
    handle(run, {"type": "stop", "kind": "fertig", "text": "Fertig."})
    handle(run, {"type": "end", "code": 0, "text": "Fertig."})
    view = runs.view("synthese")
    assert view.code == 0 and view.text == "Fertig." and view.stop["kind"] == "fertig" and view.status != "ended"   # until it is gone
    runs.unsubscribe("synthese", q)
    while not q.empty():
        q.get_nowait()
    handle(run, {"type": "say", "text": "nach dem Abmelden"})
    assert q.empty()
    assert runs.view("gibt_es_nicht") is None and runs.active()


def test_subscribers_get_one_small_notice_for_many_changes(root):
    runs = Runs(root)
    run = _Run("synthese", Proc(), None)
    runs._runs["synthese"] = run
    q, other = runs.subscribe("synthese"), runs.subscribe("synthese")
    for i in range(10):
        runs._handle(run, {"type": "say", "text": str(i)})
    assert q.get_nowait() == {"type": "changed"} and q.empty() and other.get_nowait() == {"type": "changed"}


# --------------------------------------------------------------------------------------------
# real workers


@pytest.fixture
def real(root, tmp_path, monkeypatch):
    """Runs with replay and offline, an environment that touches neither the real settings nor the key store."""
    for key, value in environment(tmp_path).items():
        monkeypatch.setenv(key, value)
    runs = Runs(root, replay=replay_folder(root, tmp_path), offline=True)
    yield runs
    runs.stop_all()


def wait_for(runs, project, condition, seconds=SECONDS):
    q = runs.subscribe(project)
    try:
        deadline = time.monotonic() + seconds
        while True:
            view = runs.view(project)
            if view is not None and condition(view):
                return view
            assert time.monotonic() < deadline, f"timeout; the view: {view}"
            try:
                q.get(timeout=0.5)
            except queue.Empty:
                pass
    finally:
        runs.unsubscribe(project, q)


def lock_of(root, project=kit.NEW) -> Path:
    return root / "projects" / project / ".lock"


def alive(runs, project) -> bool:
    return runs._runs[project].proc.poll() is None


def test_a_worker_is_started_answered_and_goes_on(real, root):
    kit.new_project(root)
    real.start(kit.NEW)
    assert real.active()
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert view.stop["kind"] == "fragen" and view.started > 0 and view.code is None
    pid = real._runs[kit.NEW].proc.pid
    real.start(kit.NEW)                                                            # nothing happens: it is alive
    assert real._runs[kit.NEW].proc.pid == pid
    assert real.answer(kit.NEW, {"answers": {"ablauf": 7}}) and real.view(kit.NEW).status == "waiting"     # refused, still open
    assert real.answer(kit.NEW, {"answers": {"ablauf": "Wir wiegen."}}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert view.stop["kind"] == "freigabe" and view.stop["gate"] == "A" and Path(view.stop["embedded_page"]).is_file()
    assert real.answer(kit.NEW, {"text": 5}) and real.answer(kit.NEW, {"text": "Bitte ändern: mehr Genauigkeit."}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert view.stop["kind"] == "freigabe" and view.stop["error"] is None            # the revised page is shown again
    real.cancel(kit.NEW)
    view = real.view(kit.NEW)
    assert view.status == "ended" and view.code == 130 and not lock_of(root).exists() and not alive(real, kit.NEW)
    assert not real.active()
    real.start(kit.NEW)                                                            # an ended run can be started again
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert real._runs[kit.NEW].proc.pid != pid


def test_cancel_while_the_worker_waits_lets_the_lock_go_and_leaves_no_process(real, root):
    kit.new_project(root)
    real.start(kit.NEW)
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert lock_of(root).is_file()
    proc = real._runs[kit.NEW].proc
    started = time.monotonic()
    real.cancel(kit.NEW)
    assert time.monotonic() - started < 4          # the worker ended by itself, it was not waited for in vain
    view = real.view(kit.NEW)
    assert view.status == "ended" and view.code == 130 and "Abgebrochen" in view.text
    assert proc.poll() is not None and not lock_of(root).exists()
    real.cancel(kit.NEW)                           # again: nothing happens
    real.cancel("gibt_es_nicht")


@pytest.fixture
def slow(tmp_path, monkeypatch):
    """Every worker that starts needs a long time for its first step (a provider that takes minutes)."""
    folder = tmp_path / "slow"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(
        "import time\n"
        "from bam_app import steps\n"
        "orig = steps.advance\n"
        "def advance(f):\n"
        "    for _ in range(600):\n"
        "        time.sleep(0.1)\n"
        "    return orig(f)\n"
        "steps.advance = advance\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(APP), str(folder)]))


def test_cancel_while_the_worker_works_ends_it_and_lets_the_lock_go(real, root, slow):
    kit.new_project(root)
    real.start(kit.NEW)
    wait_for(real, kit.NEW, lambda v: v.status == "working")
    deadline = time.monotonic() + SECONDS
    while not lock_of(root).is_file():
        assert time.monotonic() < deadline
        time.sleep(0.1)
    time.sleep(0.5)                                 # it is inside the step now
    proc = real._runs[kit.NEW].proc
    started = time.monotonic()
    real.cancel(kit.NEW)
    assert time.monotonic() - started < 12
    view = real.view(kit.NEW)
    assert view.status == "ended" and view.code == 130 and proc.poll() is not None
    assert not lock_of(root).exists()


def test_a_project_that_a_live_process_holds_ends_with_code_3(real, root):
    kit.new_project(root)
    write_lock(root, kit.NEW, os.getpid())
    real.start(kit.NEW)
    view = wait_for(real, kit.NEW, lambda v: v.status == "ended")
    assert view.code == 3 and "wird gerade bearbeitet" in view.text and lock_of(root).is_file()
    assert not real.active()


def test_a_stale_lock_is_asked_about_through_a_confirm(real, root):
    from test_cli import ended_pid

    kit.new_project(root)
    write_lock(root, kit.NEW, ended_pid())
    real.start(kit.NEW)
    view = wait_for(real, kit.NEW, lambda v: v.confirm is not None)
    assert view.confirm["id"] == "unlock" and "nicht mehr aktiv" in view.confirm["text"] and view.status == "waiting"
    assert real.answer(kit.NEW, {"ok": "ja"}) and real.answer(kit.NEW, {"ok": True}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting" and v.stop is not None)
    assert view.stop["kind"] == "fragen"


def test_a_worker_that_is_killed_shows_as_ended_with_a_sentence(real, root):
    kit.new_project(root)
    real.start(kit.NEW)
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    real._runs[kit.NEW].proc.kill()
    view = wait_for(real, kit.NEW, lambda v: v.status == "ended")
    assert view.code == 70 and "unerwartet beendet" in view.text and view.confirm is None
    assert real.answer(kit.NEW, {"answers": {"ablauf": "x"}})                    # nobody listens any more


def test_a_worker_that_crashes_with_a_traceback_shows_only_the_class_of_the_problem(root, tmp_path, monkeypatch):
    runs = Runs(root, python=launcher(tmp_path, "import sys\nsys.stderr.write('Traceback (most recent call last):\\n"
                                                "  File x\\nPermissionError: [Errno 13] C:/geheim/pfad.txt\\n')\n"))
    try:
        runs.start("synthese")
        view = wait_for(runs, "synthese", lambda v: v.status == "ended")
        assert view.code == 70 and "PermissionError" in view.text and "geheim" not in view.text and "Errno" not in view.text
    finally:
        runs.stop_all()


def launcher(tmp_path: Path, body: str) -> str:
    """An "interpreter" that runs the given Python code whatever the arguments are (a stand-in for a worker)."""
    script = tmp_path / f"fake_worker_{abs(hash(body))}.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        path = script.with_suffix(".bat")
        path.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        path = script.with_suffix(".sh")
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize("body", [
    "print('das ist kein JSON')\n",
    "print('[1, 2]')\n",
    "print('\"text\"')\n",
    "import sys\nsys.stdout.write('x' * (1024 * 1024 + 10) + '\\n')\n",
    "import sys\nsys.stdout.write('{\"type\": \"hello\"}\\n')\nsys.stdout.flush()\nsys.stdout.write('{kaputt\\n')\nsys.stdout.flush()\nimport time\ntime.sleep(60)\n",
])
def test_a_line_that_is_not_a_json_object_or_is_too_long_ends_that_worker_with_a_german_error(root, tmp_path, body):
    runs = Runs(root, python=launcher(tmp_path, body))
    try:
        runs.start("synthese")
        started = time.monotonic()
        view = wait_for(runs, "synthese", lambda v: v.status == "ended", seconds=60)
        assert view.code == 70 and view.text.startswith("Der Arbeitsprozess") and time.monotonic() - started < 40
        assert not runs.active() and not alive(runs, "synthese")
    finally:
        runs.stop_all()


def test_stop_all_ends_every_worker(real, root):
    kit.new_project(root, name="zweit")
    kit.new_project(root)
    real.start(kit.NEW)
    real.start("zweit")
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    wait_for(real, "zweit", lambda v: v.status == "waiting")
    procs = [real._runs[n].proc for n in (kit.NEW, "zweit")]
    started = time.monotonic()
    real.stop_all()
    assert time.monotonic() - started < 8
    assert not real.active() and all(p.poll() is not None for p in procs)
    assert not lock_of(root).exists() and not lock_of(root, "zweit").exists()
    assert {real.view(n).status for n in (kit.NEW, "zweit")} == {"ended"}
    real.stop_all()


def test_start_refuses_a_project_the_workspace_does_not_have(real):
    with pytest.raises(ValueError, match="gibt es in diesem Arbeitsordner nicht"):
        real.start("gibt_es_nicht")
    with pytest.raises(ValueError):
        real.start("../synthese")
    assert not real.active() and real.view("gibt_es_nicht") is None


def test_a_worker_that_ignores_the_closed_input_is_ended_after_five_seconds(root, tmp_path, monkeypatch):
    monkeypatch.setattr(runs_module, "WAIT_SECONDS", 1)
    body = ("import sys, time\nsys.stdout.write('{\"type\": \"hello\"}\\n')\nsys.stdout.flush()\n"
            "while True:\n    time.sleep(1)\n")
    runs = Runs(root, python=launcher(tmp_path, body))
    try:
        runs.start("synthese")
        wait_for(runs, "synthese", lambda v: v.status == "working")
        proc = runs._runs["synthese"].proc
        runs.cancel("synthese")
        view = runs.view("synthese")
        assert view.status == "ended" and view.code == 130 and proc.poll() is not None
    finally:
        runs.stop_all()
