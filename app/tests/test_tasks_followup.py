"""Follow-ups of the final review: byte order marks, the part note, the review inputs, the cap on parts."""

import json
import os
import stat

import pytest

from bam_app import tasks
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, Part, TaskSpec, run_task
from bam_app.workspace import Workspace

FINDINGS = {"befunde": []}


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("struktur", "objektliste", "gegenpruefung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Regel.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, handler, size="klein"):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state)


def test_a_byte_order_mark_is_removed_from_the_result(root, name):
    def handler(task):
        (task.out / "note.md").write_text("Text", encoding="utf-8-sig")

    ctx = make_ctx(root, name, handler)
    assert run_task(ctx, TaskSpec(id="struktur", inputs=(), outputs=("note.md",))).ok
    assert (ctx.pdir / "note.md").read_bytes() == b"Text"


def test_the_part_note_says_that_the_part_wins(root, name):
    ctx = make_ctx(root, name, lambda task: (task.out / "liste.md").write_text("x", encoding="utf-8"), size="groß")
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("liste.md",),
                    next_part=lambda pdir, outs: Part("A", "Nur A.") if not outs else None)
    assert run_task(ctx, spec).ok
    text = ctx.provider.calls[0].instructions.read_text(encoding="utf-8")
    assert ("## Dieser Teil\n\nDieser Lauf bearbeitet nur den folgenden Teil der Aufgabe. Wo der Teil von der Aufgabe oben "
            "abweicht, gilt der Teil.\n\nNur A.") in text


def reviewing(root, name, with_prd):
    def handler(task):
        if task.id == "gegenpruefung":
            (task.out / "befunde.json").write_text(json.dumps(FINDINGS), encoding="utf-8")
        else:
            (task.out / "note.md").write_text("x", encoding="utf-8")

    ctx = make_ctx(root, name, handler, size="mittel")
    if not with_prd:
        (ctx.pdir / "prd.md").unlink()
    res = run_task(ctx, TaskSpec(id="struktur", inputs=(), outputs=("note.md",)))
    return ctx, res


def test_the_review_gets_the_prd_even_if_the_task_did_not_read_it(root, name):
    ctx, res = reviewing(root, name, with_prd=True)
    assert res.ok
    review = [t for t in ctx.provider.calls if t.id == "gegenpruefung"][0]
    assert (review.inp / "prd.md").is_file()
    assert not (ctx.provider.calls[0].inp / "prd.md").exists()


def test_the_review_still_runs_without_a_prd(root, name):
    ctx, res = reviewing(root, name, with_prd=False)
    assert res.ok and [t.id for t in ctx.provider.calls] == ["struktur", "gegenpruefung"]


def test_the_stop_on_too_many_parts_blames_the_size_not_the_input(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",), next_part=lambda pdir, outs: Part("x"))
    ctx = make_ctx(root, name, lambda task: (task.out / "note.md").write_text("x", encoding="utf-8"), size="groß")
    res = run_task(ctx, spec)
    text = " ".join(res.errors)
    assert "So große Projekte teilt die App noch nicht weiter auf; an Ihren Eingaben liegt es nicht." in text
    assert "Das ist ein Fehler der App" not in text


def revising(root, name, size="klein", spec=None, revision="PRD geändert", seen=None):
    seen = {} if seen is None else seen

    def handler(task):
        if task.id == "gegenpruefung":
            (task.out / "befunde.json").write_text(json.dumps(FINDINGS), encoding="utf-8")
            return
        old = task.out / "note.md"
        seen.setdefault("old", []).append(old.read_text(encoding="utf-8") if old.exists() else None)
        seen.setdefault("revision", []).append((task.inp / "revision.md").exists())
        old.write_text("neu", encoding="utf-8")

    ctx = make_ctx(root, name, handler, size=size)
    (ctx.pdir / "note.md").write_text("alt", encoding="utf-8")
    spec = spec or TaskSpec(id="struktur", inputs=(), outputs=("note.md",))
    return ctx, run_task(ctx, spec, revision=revision), seen


def test_a_revision_starts_from_the_result_and_is_not_worded_as_a_change_request(root, name):
    ctx, res, seen = revising(root, name)
    assert res.ok and seen["old"] == ["alt"]
    call = ctx.provider.calls[0]
    assert (call.inp / "revision.md").read_text(encoding="utf-8") == "PRD geändert"
    text = call.instructions.read_text(encoding="utf-8")
    assert "## Überarbeitung" in text and "Der Anlass der Überarbeitung steht in in/revision.md." in text
    assert "Änderungswünsche" not in text
    assert (ctx.pdir / "note.md").read_text(encoding="utf-8") == "neu"


def test_a_revision_is_never_split(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",),
                    next_part=lambda pdir, outs: Part("A", "Nur A.") if not outs else None)
    ctx, res, seen = revising(root, name, size="groß", spec=spec)
    assert res.ok and res.runs == 1 and ctx.provider.calls[0].part == ""


def test_the_review_of_a_revision_gets_the_reason_but_no_change_request(root, name):
    ctx, res, seen = revising(root, name, size="mittel")
    assert res.ok
    review = [t for t in ctx.provider.calls if t.id == "gegenpruefung"][0]
    assert (review.inp / "anlass_ueberarbeitung.md").read_text(encoding="utf-8") == "PRD geändert"
    assert not (review.inp / "aenderungswunsch.md").exists() and not (review.inp / "revision.md").exists()
    text = review.instructions.read_text(encoding="utf-8")
    assert "## Überarbeitung" not in text and tasks.REVIEW_FEEDBACK_NOTE not in text and "Änderungswünsche" not in text


def test_a_correction_run_keeps_the_revision(root, name):
    runs = []
    spec = TaskSpec(id="struktur", inputs=(), outputs=("note.md",), check=lambda d: [] if runs.append(1) or len(runs) > 1 else ["Fehler"])
    ctx, res, seen = revising(root, name, spec=spec)
    assert res.ok and res.runs == 2 and seen["revision"] == [True, True]


def test_without_a_revision_nothing_changes(root, name):
    ctx, res, seen = revising(root, name, revision=None)
    assert res.ok and seen["old"] == [None] and seen["revision"] == [False]
    assert "## Überarbeitung" not in ctx.provider.calls[0].instructions.read_text(encoding="utf-8")


def test_a_read_only_file_with_a_byte_order_mark_is_cleaned(root, name):
    def handler(task):
        path = task.out / "note.md"
        path.write_text("Text", encoding="utf-8-sig")
        os.chmod(path, stat.S_IREAD)

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, TaskSpec(id="struktur", inputs=(), outputs=("note.md",)))
    assert res.ok, res.errors
    assert (ctx.pdir / "note.md").read_bytes() == b"Text"
