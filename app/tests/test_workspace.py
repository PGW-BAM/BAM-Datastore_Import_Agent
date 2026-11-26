import json
from pathlib import Path

import pytest
import yaml

from bam_app import backend
from bam_app.workspace import Locked, Workspace


def test_lists_projects(root, name):
    assert Workspace(root).project_names() == [name]


def test_create_project_from_templates(root):
    ws = Workspace(root)
    pdir = ws.create_project(
        "korrosion_test", title="Korrosionsversuche", title_en="Corrosion tests", division="FB 0.0",
        instance="https://playground.datastore.bam.de/", space="test_space", project="korrosion",
        inventory_projects=["/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN"])
    cfg = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
    assert cfg["project"] == "KORROSION" and cfg["space"] == "TEST_SPACE"
    assert cfg["instance"] == "https://playground.datastore.bam.de"
    assert cfg["bam_masterdata"] == "main (noch nicht geprüft)"   # step 1 writes the checked commit here
    assert (pdir / "interview.md").exists()
    assert backend.check_project(root, "korrosion_test", ("project",))[0] == []
    assert ws.project_names() == ["korrosion_test", "synthese"]


@pytest.mark.parametrize("bad", ["Bad Name", "1abc", "a", "ümlaut", "with-dash"])
def test_rejects_bad_names(root, bad):
    with pytest.raises(ValueError):
        Workspace(root).create_project(bad, title="t", title_en="t", division="FB 0.0",
                                       instance="https://x.bam.de", space="S", project="P")


def test_does_not_overwrite(root, name):
    with pytest.raises(FileExistsError):
        Workspace(root).create_project(name, title="t", title_en="t", division="FB 0.0",
                                       instance="https://x.bam.de", space="S", project="P")


def test_lock_blocks_a_second_user(root, name):
    ws = Workspace(root)
    with ws.lock(name, "anna"):
        assert ws.locked_by(name)["user"] == "anna"
        with pytest.raises(Locked):
            with ws.lock(name, "ben"):
                pass
    assert ws.locked_by(name) is None


GOOD = dict(title="Korrosionsversuche", title_en="Corrosion tests", division="FB 0.0",
            instance="https://playground.datastore.bam.de", space="anna", project="korrosion")


def test_only_the_starter_files_are_copied_and_named(root):
    pdir = Workspace(root).create_project("korrosion_test", **GOOD)
    assert sorted(p.name for p in pdir.iterdir()) == ["ablauf.md", "interview.md", "project.yaml"]
    assert "korrosion_test" in (pdir / "interview.md").read_text(encoding="utf-8")
    assert "<name>" not in (pdir / "ablauf.md").read_text(encoding="utf-8")


def test_input_is_normalised_and_summary_falls_back(root):
    pdir = Workspace(root).create_project("korrosion_test", **{**GOOD, "title": "  Titel: mit #Sonderzeichen @x  ",
                                                             "instance": " https://playground.datastore.bam.de/ "},
                                          inventory_projects=["/bam_equipment/test_open/"])
    cfg = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
    assert cfg["title"] == "Titel: mit #Sonderzeichen @x" and cfg["summary_en"] == "Corrosion tests"
    assert cfg["instance"] == "https://playground.datastore.bam.de" and cfg["inventory_projects"] == ["/BAM_EQUIPMENT/TEST_OPEN"]


@pytest.mark.parametrize("change", [{"project": "ag-nano"}, {"instance": "http://x.bam.de"}, {"title": ""},
                                    {"inventory_projects": ["bam/x"]}, {"inventory_projects": "/BAM/X"}, {"title": None}])
def test_values_that_fail_the_schema_are_refused_and_leave_nothing(root, change):
    ws = Workspace(root)
    with pytest.raises(ValueError):
        ws.create_project("korrosion_test", **{**GOOD, **change})
    assert sorted(p.name for p in ws.projects_dir.iterdir()) == ["synthese"]


def test_failure_halfway_leaves_nothing_and_can_be_repeated(root, monkeypatch):
    ws = Workspace(root)
    monkeypatch.setattr("bam_app.workspace.yaml.safe_dump", lambda *a, **k: (_ for _ in ()).throw(OSError("Laufwerk weg")))
    with pytest.raises(OSError):
        ws.create_project("korrosion_test", **GOOD)
    assert sorted(p.name for p in ws.projects_dir.iterdir()) == ["synthese"]
    monkeypatch.undo()
    assert ws.create_project("korrosion_test", **GOOD).is_dir()


@pytest.mark.parametrize("bad", ["abc\n", "con", "nul", "com1", "..", "a/b", ".x", "-x", "", None])
def test_more_bad_names(root, bad):
    with pytest.raises(ValueError):
        Workspace(root).create_project(bad, **GOOD)


@pytest.mark.parametrize("bad", ["..", "a/b", "../x", ".lock", "-x", ""])
def test_no_path_outside_projects(root, bad):
    ws = Workspace(root)
    for call in (ws.project_dir, ws.locked_by, ws.clear_lock):
        with pytest.raises(ValueError):
            call(bad)
    with pytest.raises(ValueError):
        with ws.lock(bad, "anna"):
            pass
    assert not (Path(root) / ".lock").exists()


def test_project_names_skips_what_is_not_a_project(root):
    ws = Workspace(root)
    (ws.projects_dir / "leer").mkdir()
    (ws.projects_dir / "notiz.txt").write_text("x", encoding="utf-8")
    (ws.projects_dir / ".neu-x-12345678").mkdir()
    (ws.projects_dir / ".neu-x-12345678" / "project.yaml").write_text("name: x\n", encoding="utf-8")
    (ws.projects_dir / "-alt").mkdir()
    (ws.projects_dir / "-alt" / "project.yaml").write_text("name: x\n", encoding="utf-8")
    assert ws.project_names() == ["synthese"]


def test_unreadable_lock_still_counts_as_locked(root, name):
    ws = Workspace(root)
    (ws.project_dir(name) / ".lock").write_text("", encoding="utf-8")
    who = ws.locked_by(name)
    assert who["user"] == "unbekannt" and who["host"] == "unbekannt" and who["since"]
    with pytest.raises(Locked) as e:
        with ws.lock(name, "ben"):
            pass
    assert e.value.args[0]["user"] == "unbekannt"
    ws.clear_lock(name)
    assert ws.locked_by(name) is None


def test_release_leaves_a_lock_that_someone_else_took(root, name):
    ws = Workspace(root)
    with ws.lock(name, "anna"):
        ws.clear_lock(name)                       # Ben was asked, cleared the stale lock ...
        ben = ws.lock(name, "ben")
        ben.__enter__()                           # ... and took it
    assert ws.locked_by(name)["user"] == "ben"    # Anna's exit must not remove Ben's lock
    ben.__exit__(None, None, None)
    assert ws.locked_by(name) is None


def test_lock_names_host_and_process_and_needs_the_project(root, name):
    ws = Workspace(root)
    with ws.lock(name, "anna"):
        who = ws.locked_by(name)
        assert who["host"] and who["pid"] and json.loads((ws.project_dir(name) / ".lock").read_text(encoding="utf-8"))["token"]
    with pytest.raises(FileNotFoundError):
        with ws.lock("gibt_es_nicht", "anna"):
            pass


def test_an_interrupt_between_creating_the_lock_and_the_yield_leaves_no_lock(root, name, monkeypatch):
    import os

    ws = Workspace(root)
    real_close = os.close

    def interrupted(fd):
        real_close(fd)
        raise KeyboardInterrupt                      # what the worker's cancel (interrupt_main) or Ctrl+C does

    monkeypatch.setattr("bam_app.workspace.os.close", interrupted)
    with pytest.raises(KeyboardInterrupt):
        with ws.lock(name, "anna"):
            pytest.fail("the lock must not be given")
    monkeypatch.undo()
    assert ws.locked_by(name) is None


def test_a_lock_that_this_call_did_not_create_is_never_removed(root, name):
    ws = Workspace(root)
    with ws.lock(name, "anna"):
        for _ in range(3):
            with pytest.raises(Locked):
                with ws.lock(name, "ben"):
                    pass
        assert ws.locked_by(name)["user"] == "anna"


def test_a_stale_lock_is_lifted_only_when_it_is_still_the_one_that_was_offered(root, name, tmp_path):
    import json
    import socket

    from bam_app.__main__ import _locked

    ws = Workspace(root)
    lock = Path(root) / "projects" / name / ".lock"

    def write(pid, since):
        lock.write_text(json.dumps({"user": "anna", "since": since, "pid": pid, "host": socket.gethostname(), "token": "t"}),
                        encoding="utf-8")

    from test_cli import ended_pid

    gone = ended_pid()
    write(gone, "2026-11-24T10:00:00")
    calls = []

    def work():
        calls.append(1)
        with ws.lock(name, "ben"):
            return 0

    # nothing changed between the offer and the answer: lifted, the work goes on
    assert _locked(ws, name, lambda q: "ja", work) == 0 and len(calls) == 2

    # another run took the lock in between (a live process): never lifted
    write(gone, "2026-11-24T10:00:00")
    calls.clear()

    def another_run_takes_it(question):
        write(__import__("os").getpid(), "2026-11-26T09:00:00")
        return "ja"

    assert _locked(ws, name, another_run_takes_it, work) == 3 and len(calls) == 1 and lock.exists()

    # a different stale lock (same machine, another ended process): also not the one that was offered
    write(gone, "2026-11-24T10:00:00")
    calls.clear()

    def another_stale_lock(question):
        write(ended_pid(), "2026-11-25T09:00:00")
        return "ja"

    assert _locked(ws, name, another_stale_lock, work) == 3 and len(calls) == 1 and lock.exists()


@pytest.mark.parametrize("content", ["", "kein json", "[1, 2]", "\x00\x00"])
def test_an_empty_or_unreadable_lock_is_stale_only_after_thirty_seconds(root, name, monkeypatch, content):
    import os
    import time

    from bam_app import workspace
    from bam_app.__main__ import _locked

    ws = Workspace(root)
    lock = Path(root) / "projects" / name / ".lock"
    lock.write_text(content, encoding="utf-8")
    written = lock.stat().st_mtime
    monkeypatch.setattr(workspace, "_now", lambda: written + 5)                 # someone is just writing it
    assert not ws.lock_is_stale(name)
    monkeypatch.setattr(workspace, "_now", lambda: written + 30)
    assert not ws.lock_is_stale(name)
    monkeypatch.setattr(workspace, "_now", lambda: written + 31)                # nobody writes a file for this long
    assert ws.lock_is_stale(name)
    who = ws.locked_by(name)
    assert who["user"] == "unbekannt" and who["host"] == "unbekannt" and who["since"]
    # the person is offered "Sperre aufheben" instead of being blocked for good
    calls, asked = [], []

    def work():
        calls.append(1)
        with ws.lock(name, "ben"):
            return 0

    assert _locked(ws, name, lambda q: asked.append(q) or "ja", work) == 0
    assert len(calls) == 2 and "Sperre aufheben" in asked[0] and not lock.exists()
    # a fresh one is busy: nothing is offered
    lock.write_text(content, encoding="utf-8")
    monkeypatch.setattr(workspace, "_now", time.time)
    assert _locked(ws, name, lambda q: pytest.fail(q), work) == 3 and lock.exists()
    os.utime(lock, (written - 100, written - 100))                               # and an old one in the real clock is stale
    assert ws.lock_is_stale(name)
    ws.clear_lock(name)
    assert ws.locked_by(name) is None


def test_a_lock_that_vanished_after_the_offer_goes_on_and_another_token_is_not_the_offered_lock(root, name):
    import json
    import socket

    from bam_app.__main__ import _locked
    from test_cli import ended_pid

    ws = Workspace(root)
    lock = Path(root) / "projects" / name / ".lock"
    gone = ended_pid()

    def write(token):
        lock.write_text(json.dumps({"user": "anna", "since": "2026-11-24T10:00:00", "pid": gone, "host": socket.gethostname(),
                                    "token": token}), encoding="utf-8")

    calls = []

    def work():
        calls.append(1)
        with ws.lock(name, "ben"):
            return 0

    write("a")
    assert _locked(ws, name, lambda q: lock.unlink() or "ja", work) == 0 and len(calls) == 2    # vanished: just go on
    calls.clear()
    write("a")

    def other_token(q):
        write("b")                                      # the same pid, host and since, but another lock
        return "ja"

    assert _locked(ws, name, other_token, work) == 3 and len(calls) == 1 and lock.exists()


def test_failed_lock_write_leaves_no_lock(root, name, monkeypatch):
    ws = Workspace(root)
    monkeypatch.setattr("bam_app.workspace.os.fsync", lambda fd: (_ for _ in ()).throw(OSError("Laufwerk weg")))
    with pytest.raises(OSError):
        with ws.lock(name, "anna"):
            pass
    monkeypatch.undo()
    assert ws.locked_by(name) is None
    with ws.lock(name, "ben"):
        assert ws.locked_by(name)["user"] == "ben"
