"""Regression tests for the task engine: links, all-or-nothing takeover, review inputs, robustness."""

import copy
import json
import os
import shutil

import pytest

from bam_app import tasks
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, Part, TaskSpec, run_task
from bam_app.workspace import Workspace

SPEC = TaskSpec(id="prd", inputs=("prd.md",), outputs=("note.md",))
HINWEIS = {"art": "hinweis", "stelle": "entwurf.md", "regel": "P4", "text": "Schritte ließen sich bündeln"}
needs_nt = pytest.mark.skipif(os.name != "nt", reason="Windows junctions")


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("prd", "struktur", "objektliste", "gegenpruefung", "inventar_auswertung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Nichts erfinden.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, handler, size="klein"):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state)


def write_note(task, text="ok"):
    (task.out / "note.md").write_text(text, encoding="utf-8")


def junction(target, link):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@needs_nt
def test_junction_in_out_is_removed_not_followed(root, name, tmp_path):
    target = tmp_path / "fremd"
    target.mkdir()
    (target / "secret.txt").write_text("geheim", encoding="utf-8")

    def handler(task):
        write_note(task)
        junction(target, task.out / "link")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, SPEC)
    assert res.ok
    assert (target / "secret.txt").read_text(encoding="utf-8") == "geheim"
    assert not os.path.lexists(ctx.provider.calls[0].out / "link")
    assert list(ctx.pdir.rglob("secret.txt")) == []


@needs_nt
def test_junction_named_like_a_writable_folder(root, name, tmp_path):
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("datamodel/x.py",))
    target = tmp_path / "fremd"
    target.mkdir()
    (target / "x.py").write_text("geheim", encoding="utf-8")

    def handler(task):
        write_note(task)
        junction(target, task.out / "datamodel")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, spec)
    assert res.ok
    assert not (ctx.pdir / "datamodel" / "x.py").exists()
    assert (target / "x.py").read_text(encoding="utf-8") == "geheim"


def test_file_symlink_is_not_taken_over(root, name, tmp_path):
    outside = tmp_path / "aussen.txt"
    outside.write_text("geheim", encoding="utf-8")
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("extra.md",))

    def handler(task):
        write_note(task)
        try:
            os.symlink(outside, task.out / "extra.md")
        except OSError:
            pytest.skip("no privilege for symbolic links")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, spec)
    assert res.ok and outside.read_text(encoding="utf-8") == "geheim"
    assert not (ctx.pdir / "extra.md").exists()


def test_takeover_is_all_or_nothing(root, name, monkeypatch):
    spec = TaskSpec(id="prd", inputs=(), outputs=("a.md", "b.md"))
    ctx = make_ctx(root, name, lambda t: [(t.out / n).write_text("neu", encoding="utf-8") for n in ("a.md", "b.md")])
    (ctx.pdir / "a.md").write_text("alt a", encoding="utf-8")
    (ctx.pdir / "b.md").write_text("alt b", encoding="utf-8")
    real = tasks._replace

    def flaky(src, dst):
        if dst.name == "b.md":
            raise PermissionError("gesperrt")
        return real(src, dst)

    monkeypatch.setattr(tasks, "_replace", flaky)
    res = run_task(ctx, spec)
    assert not res.ok and res.setup_problem
    assert (ctx.pdir / "a.md").read_text(encoding="utf-8") == "alt a"
    assert (ctx.pdir / "b.md").read_text(encoding="utf-8") == "alt b"
    leftovers = [p for p in ctx.pdir.rglob("*") if ".work" not in p.parts and p.suffix in (".neu", ".alt")]
    assert leftovers == []
    assert not any("übernommen" in e["text"] for e in ctx.state.data["log"])


def test_stale_optional_output_is_removed_but_feedback_keeps_it(root, name):
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("hinweise.md",))
    ctx = make_ctx(root, name, write_note)
    (ctx.pdir / "hinweise.md").write_text("alt", encoding="utf-8")
    assert run_task(ctx, spec).ok
    assert not (ctx.pdir / "hinweise.md").exists()
    (ctx.pdir / "hinweise.md").write_text("alt", encoding="utf-8")
    assert run_task(ctx, spec, feedback="mehr").ok
    assert (ctx.provider.calls[-1].out / "hinweise.md").read_text(encoding="utf-8") == "alt"
    assert (ctx.pdir / "hinweise.md").read_text(encoding="utf-8") == "alt"


def review_ctx(root, name, main=None, findings=lambda: []):
    seen = {}

    def handler(task):
        if task.id == "gegenpruefung":
            seen["prd"] = (task.inp / "prd.md").read_text(encoding="utf-8")
            wish = task.inp / "aenderungswunsch.md"
            seen["wish_text"] = wish.read_text(encoding="utf-8") if wish.exists() else None
            seen["aufgabe"] = task.instructions.read_text(encoding="utf-8")
            text = json.dumps({"befunde": findings()})
            (task.out / "befunde.json").write_text(text, encoding="utf-8-sig")
        else:
            if main:
                main(task)
            (task.out / "entwurf.md").write_text("x", encoding="utf-8")

    return make_ctx(root, name, handler, size="mittel"), seen


REVIEWED = TaskSpec(id="struktur", inputs=("prd.md",), outputs=("entwurf.md",))


def test_reviewer_sees_the_original_inputs(root, name):
    ctx, seen = review_ctx(root, name, main=lambda t: (t.inp / "prd.md").write_text("manipuliert", encoding="utf-8"))
    original = (ctx.pdir / "prd.md").read_text(encoding="utf-8")
    assert run_task(ctx, REVIEWED).ok
    assert seen["prd"] == original != "manipuliert"


def test_reviewer_sees_the_change_request(root, name):
    ctx, seen = review_ctx(root, name)
    assert run_task(ctx, REVIEWED, feedback="Bitte Variante B").ok
    assert seen["wish_text"] == "Bitte Variante B" and "in/aenderungswunsch.md" in seen["aufgabe"]


def test_findings_file_with_bom(root, name):
    ctx, _ = review_ctx(root, name, findings=lambda: [HINWEIS])
    res = run_task(ctx, REVIEWED)
    assert res.ok and res.hints == [HINWEIS]


def test_provider_deleting_out_is_survived(root, name):
    calls = []

    def handler(task):
        calls.append(task)
        if len(calls) == 1:
            shutil.rmtree(task.workdir / "out")
        else:
            write_note(task)

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2
    assert "note.md: Datei fehlt" in (calls[1].inp / "pruefung.md").read_text(encoding="utf-8")


def test_next_part_none_at_once_is_one_run(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",), next_part=lambda pdir, outs: None)
    ctx = make_ctx(root, name, write_note, size="groß")
    res = run_task(ctx, spec)
    assert res.ok and res.runs == 1


def test_endless_parts_are_stopped(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",), next_part=lambda pdir, outs: Part("x"))
    ctx = make_ctx(root, name, write_note, size="groß")
    res = run_task(ctx, spec)
    assert res.setup_problem and not res.ok and res.runs == tasks.MAX_PARTS
    assert not (ctx.pdir / "note.md").exists()


def test_check_that_raises_is_a_setup_problem(root, name):
    def check(d):
        raise KeyError("x")

    ctx = make_ctx(root, name, write_note)
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert res.setup_problem and not res.ok and "Interner Fehler" in res.errors[0] and res.runs == 1


def test_hints_are_cleared_by_a_clean_review(root, name):
    box = [[HINWEIS]]
    ctx, _ = review_ctx(root, name, findings=lambda: box[0])
    assert run_task(ctx, REVIEWED).ok
    assert ctx.state.data["notes"]["struktur"] == [HINWEIS]
    box[0] = []
    assert run_task(ctx, REVIEWED).ok
    assert "struktur" not in ctx.state.data["notes"]


def test_work_folder_names_and_run_file(root, name):
    spec = TaskSpec(id="inventar_auswertung", inputs=(), outputs=("note.md",))
    ctx = make_ctx(root, name, write_note)
    assert run_task(ctx, spec).ok and run_task(ctx, spec).ok
    work = ctx.pdir / ".work"
    assert sorted(p.name for p in work.iterdir()) == ["001-inventar_aus", "002-inventar_aus"]
    info = json.loads((work / "001-inventar_aus" / "lauf.json").read_text(encoding="utf-8"))
    assert set(info) == {"task", "part", "tier", "provider", "started"}
    shutil.rmtree(work / "001-inventar_aus")
    assert run_task(ctx, spec).ok
    assert sorted(p.name for p in work.iterdir()) == ["002-inventar_aus", "003-inventar_aus"]


def test_case_of_names_is_corrected(root, name):
    ctx = make_ctx(root, name, lambda t: (t.out / "Note.md").write_text("ok", encoding="utf-8"))
    res = run_task(ctx, SPEC)
    assert res.ok
    assert [n for n in os.listdir(ctx.pdir) if n.lower() == "note.md"] == ["note.md"]


def test_failing_state_save_rolls_everything_back(root, name):
    ctx = make_ctx(root, name, write_note)
    before = copy.deepcopy(ctx.state.data)
    real = ctx.state.save
    calls = []

    def save():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("voll")
        return real()

    ctx.state.save = save
    res = run_task(ctx, SPEC)
    assert res.setup_problem and not res.ok
    assert not (ctx.pdir / "note.md").exists()
    assert ctx.state.data == before
