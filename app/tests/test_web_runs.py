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
from bam_app.web.runs import RunView, _Run
from bam_app.web.runs import Runs as _Runs

SECONDS = 90


class Runs(_Runs):
    """answer() with seq 1 unless one is given: the fake runs of these tests open their messages with seq 1."""

    def answer(self, project, payload, seq=1):
        return super().answer(project, payload, seq)


def reply(runs, project, payload) -> str:
    """An answer to whatever is open now, with the seq the view shows (what a page does)."""
    return _Runs.answer(runs, project, payload, runs.view(project).seq)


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
    run.status, run.open, run.open_seq = "waiting", True, 1
    if confirm is not None:
        run.confirm = {"type": "confirm", "seq": 1, **confirm}
    else:
        run.stop = {"type": "stop", "seq": 1, "error": None, "gate": None, "page": None, "embedded_page": None, "text": "", **stop}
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
    "fragen": [{"answers": {"ablauf": "Text"}}, {"answers": {}}, {"answers": {"ablauf": "x"}, "ende": True}, {"answers": {"ablauf": "", "zweit": "x" * 20_000}}],
    "freigabe": [{"text": "A freigegeben"}, {"text": "Bitte ändern" + "x" * 49_000}],
    "vorprojekt": [{"pick": None, "mode": "new", "note": "Grund"}, {"pick": "synthese", "mode": "adopt"},
                   {"pick": "synthese", "mode": "adapt", "note": "anders"}],
    "senden": [{"link": "https://github.com/BAMresearch/bam-masterdata/issues/42"}, {"ohne_issue": True}],
    "openbis": [{"token": "t" * 4_096}, {"user": "anna", "password": "geheim"}],
    "bestaetigen": [{"confirm": True, "plan": "p"}, {"confirm": False}, {"confirm": False, "plan": "p"}],
}

BAD = {
    "fragen": [{"answers": "Text"}, {"answers": {"gibt-es-nicht": "x"}}, {"answers": {"ablauf": 5}}, {"answers": {"ablauf": None}},
               {"answers": {"ablauf": "x" * 20_001}}, {"answers": {"ablauf": "a"}, "extra": 1}, {}, {"text": "x"},
               {"answers": {"ablauf": "a"}, "ende": False}, {"answers": {"ablauf": "a"}, "ende": "ja"}, {"ende": True},
               {"answers": {"ablauf": "x" * 20_000, "zweit": "x" * 20_000, "dritt": "x"}}],
    "freigabe": [{"text": 5}, {"text": ""}, {"text": "   "}, {"text": "x" * 50_001}, {"text": "A", "mehr": 1}, {}, {"link": "x"},
                 {"text": ["A"]}, {"type": "answer", "text": "A"}],
    "vorprojekt": [{"mode": "x"}, {"mode": 5}, {}, {"pick": "synthese"}, {"pick": 5, "mode": "adopt"}, {"mode": "new", "note": 5},
                   {"mode": "new", "note": "x" * 5_001}, {"mode": "new", "extra": 1}],
    "senden": [{"link": 5}, {"link": ""}, {"link": "x" * 2_001}, {"link": "x", "mehr": 1}, {}, {"url": "x"},
               {"ohne_issue": "ja"}, {"ohne_issue": False}, {"ohne_issue": True, "link": "x"}],
    "openbis": [{"token": 5}, {"token": ""}, {"token": "t" * 4_097}, {"user": "a"}, {"password": "a"}, {"user": "a", "password": ""},
                {"user": "a", "password": "p" * 4_097}, {"token": "t", "user": "a"}, {"token": "t", "password": "p"}, {},
                {"confirm": True}, {"user": 1, "password": 2}],
    "bestaetigen": [{"confirm": "ja"}, {"confirm": 1}, {}, {"confirm": True, "x": 1}, {"token": "t"}, {"confirm": True},
                    {"confirm": True, "plan": 5}, {"confirm": True, "plan": ""}, {"confirm": True, "plan": "p" * 1_001}],
}


@pytest.mark.parametrize("kind", list(STOPS))
def test_a_good_answer_is_written_as_one_line_and_the_stop_is_closed(root, kind):
    for payload in GOOD[kind]:
        runs, run = waiting(root, STOPS[kind])
        assert runs.answer("synthese", dict(payload)) == ""
        (line,) = run.proc.stdin.lines()
        assert line == {"type": "answer", "seq": 1, **payload} or (kind == "vorprojekt" and line["mode"] == payload["mode"])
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
    for bad in ({"ok": "ja"}, {}, {"ok": True}, {"ok": True, "id": "unlock"}, {"ok": True, "x": 1}, {"confirm": True}):
        assert runs.answer("synthese", bad) and run.proc.stdin.lines() == []
    assert runs.answer("synthese", {"ok": True, "id": "consent"}) == ""
    assert run.proc.stdin.lines() == [{"type": "confirm", "id": "consent", "ok": True, "seq": 1}]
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
    handle(run, {"type": "stop", "seq": 1, "kind": "fragen", "text": "?", "data": {"fragen": []}})
    view = runs.view("synthese")
    assert isinstance(view, RunView) and view.status == "waiting" and view.stop["kind"] == "fragen" and view.seq == 1
    assert len(view.says) == 200 and view.says[-1] == "x" * runs_module.SAY_CHARS and len(view.events) == 50
    assert view.events[-1] == "Ereignis 79" and view.code is None
    with pytest.raises(Exception):
        view.status = "ended"                                          # frozen
    handle(run, {"type": "working"})
    assert runs.view("synthese").status == "working" and runs.view("synthese").stop is None
    handle(run, {"type": "confirm", "seq": 2, "id": "consent", "text": "Einverstanden?"})
    assert runs.view("synthese").confirm == {"type": "confirm", "seq": 2, "id": "consent", "text": "Einverstanden?"}
    assert runs.view("synthese").status == "waiting" and runs.view("synthese").seq == 2
    handle(run, {"type": "stop", "seq": 3, "kind": "fertig", "text": "Fertig."})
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
    assert reply(real, kit.NEW, {"answers": {"ablauf": 7}}) and real.view(kit.NEW).status == "waiting"     # refused, still open
    assert reply(real, kit.NEW, {"answers": {"ablauf": "Wir wiegen."}}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert view.stop["kind"] == "freigabe" and view.stop["gate"] == "A" and Path(view.stop["embedded_page"]).is_file()
    assert reply(real, kit.NEW, {"text": 5}) and reply(real, kit.NEW, {"text": "Bitte ändern: mehr Genauigkeit."}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert view.stop["kind"] == "freigabe" and view.stop["error"] is None            # the revised page is shown again
    real.cancel(kit.NEW, wait=True)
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
    real.cancel(kit.NEW, wait=True)
    assert time.monotonic() - started < 4          # the worker ended by itself, it was not waited for in vain
    view = real.view(kit.NEW)
    assert view.status == "ended" and view.code == 130 and "Abgebrochen" in view.text
    assert proc.poll() is not None and not lock_of(root).exists()
    real.cancel(kit.NEW, wait=True)                # again: nothing happens
    real.cancel("gibt_es_nicht")


def test_cancel_returns_at_once_and_the_run_ends_in_the_background(real, root):
    kit.new_project(root)
    real.start(kit.NEW)
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    started = time.monotonic()
    real.cancel(kit.NEW)
    assert time.monotonic() - started < 0.5
    view = wait_for(real, kit.NEW, lambda v: v.status == "ended")
    assert view.code == 130 and not lock_of(root).exists()


def test_sixty_start_and_cancel_rounds_leave_no_lock_and_never_end_with_code_3(real, root):
    kit.new_project(root)
    for i in range(60):
        real.start(kit.NEW)
        wait_for(real, kit.NEW, lambda v: v.status in ("working", "waiting", "ended"))     # cancelled the moment it turns "working"
        if i % 3 == 2:
            time.sleep(0.02 * (i % 7))
        real.cancel(kit.NEW, wait=True)
        view = real.view(kit.NEW)
        assert view.status == "ended" and view.code != 3 and not lock_of(root).exists(), (i, view.code, view.text)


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
    real.cancel(kit.NEW, wait=True)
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
    assert reply(real, kit.NEW, {"ok": "ja", "id": "unlock"}) and reply(real, kit.NEW, {"ok": True, "id": "unlock"}) == ""
    view = wait_for(real, kit.NEW, lambda v: v.status == "waiting" and v.stop is not None)
    assert view.stop["kind"] == "fragen"


def test_a_worker_that_is_killed_shows_as_ended_with_a_sentence(real, root):
    kit.new_project(root)
    real.start(kit.NEW)
    wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    real._runs[kit.NEW].proc.kill()
    view = wait_for(real, kit.NEW, lambda v: v.status == "ended")
    assert view.code == 70 and "unerwartet beendet" in view.text and view.confirm is None
    assert not lock_of(root).exists()                # the killed worker could not let it go: the manager did
    assert real.answer(kit.NEW, {"answers": {"ablauf": "x"}}, 1)                 # nobody listens any more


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
        runs.cancel("synthese", wait=True)
        view = runs.view("synthese")
        assert view.status == "ended" and view.code == 130 and proc.poll() is not None
    finally:
        runs.stop_all()


# --------------------------------------------------------------------------------------------
# an answer belongs to the stop it was given for


def opened(root, *messages, project="synthese"):
    runs = _Runs(root)
    run = _Run(project, Proc(), None)
    runs._runs[project] = run
    for m in messages:
        runs._handle(run, m)
    return runs, run


def confirm(seq, key):
    return {"type": "confirm", "seq": seq, "id": key, "text": "Frage?"}


def freigabe(seq, gate="A"):
    return {"type": "stop", "seq": seq, "kind": "freigabe", "gate": gate, "text": "", "data": {"shown": {}}, "error": None,
            "page": None, "embedded_page": None}


def test_a_double_click_on_the_unlock_question_does_not_answer_the_consent_question(root):
    runs, run = opened(root, confirm(1, "unlock"))
    assert runs.view("synthese").seq == 1
    assert runs.answer("synthese", {"ok": True, "id": "unlock"}, 1) == ""
    runs._handle(run, confirm(2, "consent"))                                  # the worker goes on and asks the next question
    assert runs.view("synthese").seq == 2
    refusal = runs.answer("synthese", {"ok": True, "id": "unlock"}, 1)       # the second click of the double click, 11 ms later
    assert refusal == "Diese Antwort gehört zu einem früheren Stand. Bitte die Seite neu laden."
    assert runs.answer("synthese", {"ok": True, "id": "unlock"}, 2)           # right seq, wrong id
    assert [x["id"] for x in run.proc.stdin.lines()] == ["unlock"]            # only one line was ever written
    assert runs.view("synthese").confirm["id"] == "consent" and run.open       # the consent is still waiting for the person


def test_an_answer_with_an_old_seq_after_the_stop_changed_is_refused(root):
    runs, run = opened(root, freigabe(1, "A"))
    runs._handle(run, freigabe(2, "E"))                                       # a newer stop for another checkpoint
    for seq in (1, 0, 3, None, "2", True, 2.0):
        assert runs.answer("synthese", {"text": "E freigegeben"}, seq) and run.proc.stdin.lines() == [], seq
    assert _Runs.answer(runs, "synthese", {"text": "E freigegeben"}) == STALE_TEXT      # seq is required
    assert runs.answer("synthese", {"text": "E freigegeben"}, 2) == ""
    assert run.proc.stdin.lines() == [{"type": "answer", "seq": 2, "text": "E freigegeben"}]


STALE_TEXT = "Diese Antwort gehört zu einem früheren Stand. Bitte die Seite neu laden."


def test_the_view_shows_the_seq_only_while_something_is_open(root):
    runs, run = opened(root, freigabe(1))
    assert runs.view("synthese").seq == 1
    runs.answer("synthese", {"text": "A freigegeben"}, 1)
    assert runs.view("synthese").seq is None
    runs._handle(run, {"type": "working"})
    assert runs.view("synthese").seq is None
    runs._handle(run, {"type": "stop", "seq": 4, "kind": "fertig", "text": "Fertig.", "data": {}})
    assert runs.view("synthese").seq is None                                   # nothing to answer


def test_the_answer_to_a_confirmation_of_a_plan_carries_the_plan(root):
    stop = {"type": "stop", "seq": 5, "kind": "openbis", "text": "Anlegen?", "gate": None, "page": None, "embedded_page": None,
            "error": None, "data": {"action": "anlegen", "instance": "https://x", "confirm": True, "plan": "plan-A"}}
    runs, run = opened(root, stop)
    assert runs.answer("synthese", {"confirm": True}, 5) and run.proc.stdin.lines() == []
    assert runs.answer("synthese", {"confirm": True, "plan": "plan-A"}, 5) == ""
    assert run.proc.stdin.lines() == [{"type": "answer", "seq": 5, "confirm": True, "plan": "plan-A"}]


# --------------------------------------------------------------------------------------------
# the lock after the end, the reader that must not die, limits, views


def test_a_lock_that_names_the_gone_worker_is_removed_and_one_of_anyone_else_stays(root):
    import socket

    class Gone(Proc):
        pid = 4242

    for pid, host, removed in ((4242, socket.gethostname(), True), (4243, socket.gethostname(), False),
                               (4242, "anderer-rechner-" + socket.gethostname(), False)):
        runs = _Runs(root)
        run = _Run("synthese", Gone(), None)
        runs._runs["synthese"] = run
        lock = root / "projects" / "synthese" / ".lock"
        lock.write_text(json.dumps({"user": "anna", "since": "x", "pid": pid, "host": host, "token": "t"}), encoding="utf-8")
        runs._finish(run)
        assert lock.exists() is not removed and run.status == "ended", (pid, host)
        lock.unlink(missing_ok=True)
    runs._finish(run)                                                           # no lock at all: nothing happens
    lock = root / "projects" / "synthese" / ".lock"
    for content in ("kein json", ""):                  # a start that was cut off while the file was written
        lock.write_text(content, encoding="utf-8")
        run.started = time.time() - 1                  # the worker started before the file was made: it can only be its file
        runs._finish(run)
        assert not lock.exists(), content
        lock.write_text(content, encoding="utf-8")
        run.started = time.time() + 60                 # the file is older than the worker: not its file
        runs._finish(run)
        assert lock.exists(), content
        lock.unlink()


def test_the_lock_and_the_job_go_before_the_status_is_ended_and_before_anyone_is_told(root, monkeypatch):
    runs = _Runs(root)
    run = _Run("synthese", Proc(), None)
    runs._runs["synthese"] = run
    q = runs.subscribe("synthese")
    seen = []
    monkeypatch.setattr(_Runs, "_remove_lock", lambda self, r: seen.append(("lock", r.status, q.empty())))
    monkeypatch.setattr(_Runs, "_close_job", lambda self, r: seen.append(("job", r.status, q.empty())))
    runs._finish(run)
    assert seen == [("lock", "starting", True), ("job", "starting", True)]       # not "ended" yet, nobody told yet
    assert run.status == "ended" and q.get_nowait() == {"type": "changed"}


NESTED = "import sys, time\nsys.stdout.write('{\"type\": \"hello\"}\\n')\nsys.stdout.write('[' * 100000 + '\\n')\nsys.stdout.flush()\ntime.sleep(60)\n"
HELLO_SLEEP = "import sys, time\nsys.stdout.write('{\"type\": \"hello\"}\\n')\nsys.stdout.flush()\ntime.sleep(60)\n"


@pytest.mark.parametrize("body, stage, error", [
    (NESTED, None, None),                                    # json.loads raises RecursionError
    (HELLO_SLEEP, "_handle", RuntimeError("x")),            # the handling of a message
    (HELLO_SLEEP, "_handle", MemoryError()),
    ("pass\n", "_crash_text", RuntimeError("x")),            # the sentence for a crash
    ("pass\n", "_remove_lock", RuntimeError("x")),
    ("pass\n", "_close_job", RuntimeError("x")),
    ("pass\n", "_notify", RuntimeError("x")),
])
def test_the_reader_survives_any_exception_and_the_run_ends(root, tmp_path, monkeypatch, body, stage, error):
    runs = Runs(root, python=launcher(tmp_path, body))
    try:
        runs.start("synthese")                       # (before the injection: start() itself notifies)
        if stage is not None:
            def boom(*args, **kwargs):
                raise error

            monkeypatch.setattr(_Runs, stage, boom)
        view = wait_for(runs, "synthese", lambda v: v.status == "ended", seconds=60) if stage != "_notify" else None
        if stage == "_notify":
            deadline = time.monotonic() + 60
            while runs.view("synthese").status != "ended":
                assert time.monotonic() < deadline
                time.sleep(0.1)
            view = runs.view("synthese")
        assert view.code in (70, 130) and view.text and not runs.active()
    finally:
        monkeypatch.undo()
        runs.stop_all()


def test_an_answer_that_is_too_long_for_the_pipe_is_refused_and_nothing_is_written(root, monkeypatch):
    runs, run = waiting(root, STOPS["freigabe"])
    monkeypatch.setattr(runs_module, "MAX_LINE", 1_000)
    refusal = runs.answer("synthese", {"text": "ä" * 600})
    assert "zu lang" in refusal and run.proc.stdin.lines() == [] and run.open


def test_a_write_to_the_pipe_does_not_hold_the_managers_lock(root):
    import threading

    runs, run = waiting(root, STOPS["freigabe"])
    release, entered = threading.Event(), threading.Event()

    class Blocking(Pipe):
        def write(self, data):
            entered.set()
            release.wait(30)
            super().write(data)

    run.proc.stdin = Blocking()
    result = []
    t = threading.Thread(target=lambda: result.append(runs.answer("synthese", {"text": "A freigegeben"})))
    t.start()
    assert entered.wait(10)
    started = time.monotonic()
    assert runs.view("synthese").status == "working" and runs.active()          # not blocked behind the write
    assert time.monotonic() - started < 2
    release.set()
    t.join(10)
    assert result == [""]


def test_a_payload_that_cannot_be_encoded_is_refused_without_echoing_it(root):
    runs, run = waiting(root, STOPS["freigabe"])
    refusal = runs.answer("synthese", {"text": "geheim \udcff"})
    assert refusal and "geheim" not in refusal and run.proc.stdin.lines() == [] and run.open


def test_a_lone_surrogate_in_a_message_of_the_worker_is_made_safe(root):
    runs, run = opened(root, {"type": "stop", "seq": 1, "kind": "fertig", "text": "Datei \udcff", "data": {"a\udcff": ["\udcff"]}})
    runs._handle(run, {"type": "say", "text": "x\udcff"})
    view = runs.view("synthese")
    for text in (view.stop["text"], view.says[0], json.dumps(view.stop["data"], ensure_ascii=False)):
        text.encode("utf-8")
    assert view.stop["text"] == "Datei ?"


def test_only_a_known_provider_is_started_and_the_name_comes_after_two_dashes(root, tmp_path, monkeypatch):
    body = ("import json, os, sys\n"
            "env = sorted(k for k in os.environ if 'OPENBIS' in k.upper() or 'PYBIS' in k.upper())\n"
            "sys.stdout.write(json.dumps({'type': 'end', 'code': 0, 'text': json.dumps([sys.argv[1:], env])}) + '\\n')\n")
    for key in ("OPENBIS_TOKEN", "openbis_x", "PYBIS_Y"):
        monkeypatch.setenv(key, "geheim")
    runs = Runs(root, python=launcher(tmp_path, body), offline=True)
    try:
        for bad in ("gibt_es_nicht", "", "--evil", "claude_cli; x"):
            with pytest.raises(ValueError, match="KI-Anbieter"):
                runs.start("synthese", provider=bad)
        assert not runs.active()
        runs.start("synthese", provider="claude_cli")
        view = wait_for(runs, "synthese", lambda v: v.status == "ended")
        argv, env = json.loads(view.text)
        assert argv[-2:] == ["--", "synthese"] and "--provider" in argv and argv[argv.index("--provider") + 1] == "claude_cli"
        assert env == []                                                          # no variable of openBIS or pybis reached the worker
    finally:
        runs.stop_all()


def test_a_message_with_an_unknown_kind_or_no_seq_fails_the_run(root, tmp_path):
    for message in ({"type": "stop", "seq": 1, "kind": "unbekannt"}, {"type": "stop", "kind": "fragen"},
                    {"type": "stop", "seq": "1", "kind": "fragen"}, {"type": "confirm", "id": "x"}):
        body = f"import sys, time\nsys.stdout.write({json.dumps(message)!r} + '\\n')\nsys.stdout.flush()\ntime.sleep(60)\n"
        runs = Runs(root, python=launcher(tmp_path, body))
        try:
            runs.start("synthese")
            view = wait_for(runs, "synthese", lambda v: v.status == "ended", seconds=60)
            assert view.code == 70 and "unbekannter Form" in view.text, message
        finally:
            runs.stop_all()


def test_the_view_has_guaranteed_shapes_and_cannot_be_used_to_change_the_run(root):
    runs, run = opened(root, {"type": "stop", "seq": 1, "kind": "fragen", "text": "x" * 30_000, "gate": 5, "page": ["p"],
                              "embedded_page": None, "error": 7, "data": {"fragen": [{"id": "a", "frage": "?"}]}, "extra": "x"})
    view = runs.view("synthese")
    assert set(view.stop) == {"type", "seq", "kind", "text", "gate", "page", "embedded_page", "data", "error"}
    assert len(view.stop["text"]) == 20_000 and view.stop["gate"] is None and view.stop["page"] is None
    assert view.stop["error"] is None and view.stop["embedded_page"] is None and view.stop["seq"] == 1
    view.stop["data"]["fragen"].append("zerstört")                              # a template (or anyone) changes its copy
    view.stop["kind"] = "freigabe"
    again = runs.view("synthese")
    assert again.stop["kind"] == "fragen" and len(again.stop["data"]["fragen"]) == 1
    assert runs.answer("synthese", {"answers": {"a": "x"}}, 1) == ""            # the real stop was not touched

    runs, run = opened(root, {"type": "stop", "seq": 2, "kind": "fehler", "text": "Defekt", "data": "kein dict"})
    assert runs.view("synthese").stop["data"] == {}
    runs, run = opened(root, confirm(3, "consent"))
    assert set(runs.view("synthese").confirm) == {"type", "seq", "id", "text"}
    assert isinstance(runs.view("synthese").says, tuple) and isinstance(runs.view("synthese").events, tuple)


# --------------------------------------------------------------------------------------------
# a restarted run cannot be answered from an old page; a start meets a run that is being ended; the view is cheap


def test_two_consecutive_runs_never_share_the_numbers_of_their_first_stop(real, root):
    kit.new_project(root)
    draws = iter([5, 5, 6, 2_000_000])                       # the random source repeats itself: the manager draws again
    real.random_seq = lambda: next(draws)
    real.start(kit.NEW)
    first = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert first.seq == 5 == first.stop["seq"]
    old_answer = {"answers": {"ablauf": "Antwort einer alten Seite"}}
    real.cancel(kit.NEW, wait=True)
    real.start(kit.NEW)
    second = wait_for(real, kit.NEW, lambda v: v.status == "waiting")
    assert second.seq == 2_000_000 != first.seq
    refusal = _Runs.answer(real, kit.NEW, old_answer, 5)                     # the page of the first run answers
    assert refusal == "Diese Antwort gehört zu einem früheren Stand. Bitte die Seite neu laden."
    view = real.view(kit.NEW)
    assert view.status == "waiting" and view.seq == 2_000_000               # the second run still waits, nothing was written


def test_the_numbers_of_consecutive_workers_of_a_project_start_far_apart(root):
    runs = _Runs(root)
    runs.random_seq = lambda: 77
    first = runs._draw_first_seq("synthese")
    runs.random_seq = iter([77, 78, 9_999 + 77, 500_000]).__next__
    second = runs._draw_first_seq("synthese")
    assert first == 77 and second == 500_000 and abs(second - first) >= runs_module.SEQ_GAP
    assert 1 <= _Runs(root).random_seq() < 2**31 + 1


def test_a_start_while_the_cancel_is_still_finishing_says_so(root, tmp_path, monkeypatch):
    monkeypatch.setattr(runs_module, "WAIT_SECONDS", 3)
    body = ("import sys, time\nsys.stdout.write('{\"type\": \"hello\"}\\n')\nsys.stdout.flush()\n"
            "while True:\n    time.sleep(1)\n")                 # a worker that ignores the closed input
    runs = Runs(root, python=launcher(tmp_path, body))
    try:
        runs.start("synthese")
        wait_for(runs, "synthese", lambda v: v.status == "working")
        runs.start("synthese")                                   # a working run: a silent no-op, as before
        runs.cancel("synthese")                                  # returns at once
        with pytest.raises(ValueError, match="Der vorige Lauf wird noch beendet. Bitte gleich noch einmal versuchen."):
            runs.start("synthese")
        wait_for(runs, "synthese", lambda v: v.status == "ended", seconds=60)
        runs.start("synthese")                                   # now it can start again
        wait_for(runs, "synthese", lambda v: v.status == "working")
    finally:
        runs.stop_all()


def test_the_view_copies_the_stop_outside_the_managers_lock(root, monkeypatch):
    import threading

    runs, run = opened(root, {"type": "stop", "seq": 1, "kind": "fragen", "text": "?", "data": {"fragen": [{"id": "a", "frage": "?"}]}})
    free = []
    real_copy = runs_module.copy.deepcopy

    def spying(value, *args):
        got = []
        t = threading.Thread(target=lambda: got.append(runs._lock.acquire(blocking=False)) or (got[0] and runs._lock.release()))
        t.start()
        t.join(5)
        free.append(got[0])
        return real_copy(value, *args)

    monkeypatch.setattr(runs_module.copy, "deepcopy", spying)
    view = runs.view("synthese")
    monkeypatch.undo()
    assert free and all(free)                                       # another thread could take the lock while the copy was made
    view.stop["data"]["fragen"].append("zerstört")                  # and a copy is still a copy
    assert len(runs.view("synthese").stop["data"]["fragen"]) == 1


# --- the worker's own pid (Windows venv launcher) ------------------------------------------------------------------------

def test_venv_direct_starts_the_base_python_with_the_venv_on_windows(monkeypatch):
    from bam_app.web import runs as runs_module
    monkeypatch.setattr(runs_module.os, "name", "nt")
    monkeypatch.setattr(runs_module.sys, "executable", r"C:\app\.venv\Scripts\python.exe")
    monkeypatch.setattr(runs_module.sys, "_base_executable", r"C:\Python313\python.exe", raising=False)
    monkeypatch.setattr(runs_module.sys, "prefix", r"C:\app\.venv")
    monkeypatch.setattr(runs_module.sys, "base_prefix", r"C:\Python313")
    monkeypatch.setattr(runs_module.os.path, "isfile", lambda p: True)
    python, env = runs_module.venv_direct(r"C:\app\.venv\Scripts\python.exe", {"A": "1"})
    assert python == r"C:\Python313\python.exe"
    assert env == {"A": "1", "__PYVENV_LAUNCHER__": r"C:\app\.venv\Scripts\python.exe"}


def test_venv_direct_leaves_another_python_or_no_venv_alone(monkeypatch):
    from bam_app.web import runs as runs_module
    monkeypatch.setattr(runs_module.os, "name", "nt")
    monkeypatch.setattr(runs_module.sys, "prefix", runs_module.sys.base_prefix)          # no venv
    assert runs_module.venv_direct(runs_module.sys.executable, {"A": "1"}) == (runs_module.sys.executable, {"A": "1"})
    assert runs_module.venv_direct(r"C:\other\python.exe", {}) == (r"C:\other\python.exe", {})
