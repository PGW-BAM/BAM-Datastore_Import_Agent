import kit

from bam_app import tiers
from bam_app.workspace import Workspace


def test_script_knows_every_task(root):
    script = kit.Script(Workspace(root).project_dir("synthese"))
    assert all(callable(getattr(script, task_id, None)) for task_id in tiers.BASE)


def test_new_project_takes_the_settings_of_the_finished_one(root):
    ws = kit.new_project(root)
    assert ws.load(kit.NEW)["read_projects"] == ws.load("synthese")["read_projects"]
