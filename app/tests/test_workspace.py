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
    assert who["user"] == "?" and who["since"]
    with pytest.raises(Locked) as e:
        with ws.lock(name, "ben"):
            pass
    assert e.value.args[0]["user"] == "?"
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
