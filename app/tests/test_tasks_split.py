import pytest

from bam_app import tasks
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, Part, TaskSpec, run_task
from bam_app.workspace import Workspace

LABELS = ("Gerüst", "Serie A", "Serie B")


def next_part(pdir, outs):
    return Part(LABELS[len(outs)], f"Nur {LABELS[len(outs)]} bearbeiten.") if len(outs) < len(LABELS) else None


SPEC = TaskSpec(id="objektliste", inputs=("prd.md",), outputs=("liste.md",), next_part=next_part)


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    (folder / "objektliste.md").write_text("Anweisung.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Regel.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def appends(task):
    """Adds one line per run to whatever is already under out/."""
    path = task.out / "liste.md"
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(before + f"{task.part or 'alles'}\n", encoding="utf-8")


def make_ctx(root, name, size):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(appends), state=state)


def test_large_project_runs_the_parts_in_order_and_carries_the_result(root, name):
    ctx = make_ctx(root, name, "groß")
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 3
    assert [t.part for t in ctx.provider.calls] == list(LABELS)
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "Gerüst\nSerie A\nSerie B\n"
    text = ctx.provider.calls[1].instructions.read_text(encoding="utf-8")
    assert "(Serie A)" in text and "Nur Serie A bearbeiten." in text
    assert ctx.provider.calls[0].tier == "schwer"          # "mittel" tasks run one tier higher in large projects
    assert ctx.provider.calls[0].max_turns == 180


@pytest.mark.parametrize("size", ["klein", "mittel"])
def test_smaller_projects_are_one_run(root, name, size):
    ctx = make_ctx(root, name, size)
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 1 and ctx.provider.calls[0].part == ""
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "alles\n"
    assert ctx.provider.calls[0].tier == "mittel"


def test_feedback_is_never_split(root, name):
    ctx = make_ctx(root, name, "groß")
    (ctx.pdir / "liste.md").write_text("a\nb\n", encoding="utf-8")
    res = run_task(ctx, SPEC, feedback="bitte eine Zeile ergänzen")
    assert res.ok and res.runs == 1 and ctx.provider.calls[0].part == ""
    assert (ctx.pdir / "liste.md").read_text(encoding="utf-8") == "a\nb\nalles\n"
