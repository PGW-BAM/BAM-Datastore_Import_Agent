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
