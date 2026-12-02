import json

import pytest

from bam_app import tasks
from bam_app.providers.base import ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, TaskSpec, run_task
from bam_app.workspace import Workspace

SPEC = TaskSpec(id="struktur", inputs=("prd.md",), outputs=("entwurf.md",))
FEHLER = {"art": "fehler", "stelle": "entwurf.md: Zeile 1", "regel": "PRD §8", "text": "Entscheidung fehlt"}
HINWEIS = {"art": "hinweis", "stelle": "entwurf.md", "regel": "P4", "text": "Schritte 03 und 04 ließen sich bündeln"}


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("struktur", "gegenpruefung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Regel.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, size, findings):
    """findings: what the review writes; a list, or a string for broken output, or a RunResult for a failure."""

    def handler(task):
        if task.id == "gegenpruefung":
            if isinstance(findings, RunResult):
                return findings
            text = findings if isinstance(findings, str) else json.dumps({"befunde": findings})
            (task.out / "befunde.json").write_text(text, encoding="utf-8")
        else:
            (task.out / "entwurf.md").write_text(f"Entwurf {task.part}".strip(), encoding="utf-8")
        return None

    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state)


def ids(ctx):
    return [(t.id, t.part) for t in ctx.provider.calls]


def test_no_review_in_small_projects(root, name):
    ctx = make_ctx(root, name, "klein", [FEHLER])
    assert run_task(ctx, SPEC).ok and ids(ctx) == [("struktur", "")]


def test_error_finding_triggers_exactly_one_correction(root, name):
    ctx = make_ctx(root, name, "mittel", [FEHLER, HINWEIS])
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 3
    assert ids(ctx) == [("struktur", ""), ("gegenpruefung", "zu struktur"), ("struktur", "Korrektur")]
    fix = ctx.provider.calls[2]
    assert "Gegenprüfung: entwurf.md: Zeile 1: Entscheidung fehlt (Regel: PRD §8)" in (fix.inp / "pruefung.md").read_text(encoding="utf-8")
    assert res.hints == [HINWEIS] and ctx.state.data["notes"]["struktur"] == [HINWEIS]
    assert (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "Entwurf Korrektur"


def test_hint_only_changes_nothing(root, name):
    ctx = make_ctx(root, name, "mittel", [HINWEIS])
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2 and res.hints == [HINWEIS]
    assert (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "Entwurf"


def test_review_sees_inputs_result_and_the_checked_instruction(root, name):
    ctx = make_ctx(root, name, "mittel", [])
    run_task(ctx, SPEC)
    review = ctx.provider.calls[1]
    assert (review.inp / "prd.md").exists() and (review.inp / "ergebnis" / "entwurf.md").exists()
    assert (review.inp / "aufgabe_geprueft.md").read_text(encoding="utf-8") == "Anweisung für struktur."
    assert review.writable == ("befunde.json",) and review.tier == "schwer"


def test_broken_review_output_becomes_a_hint(root, name):
    ctx = make_ctx(root, name, "mittel", "{kaputt")
    res = run_task(ctx, SPEC)
    assert res.ok and res.hints[0]["art"] == "hinweis" and "kein gültiges Ergebnis" in res.hints[0]["text"]


def counted_ctx(root, name, bad):
    """Each structure run writes its number; the check rejects the numbers in bad. The review always finds FEHLER."""
    runs = []

    def handler(task):
        if task.id == "gegenpruefung":
            (task.out / "befunde.json").write_text(json.dumps({"befunde": [FEHLER, HINWEIS]}), encoding="utf-8")
        else:
            runs.append(task)
            (task.out / "entwurf.md").write_text(str(len(runs)), encoding="utf-8")
        return None

    def check(dirs):
        return ["Form kaputt"] if int((dirs.out / "entwurf.md").read_text(encoding="utf-8")) in bad else []

    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": "mittel"}
    spec = TaskSpec(id="struktur", inputs=("prd.md",), outputs=("entwurf.md",), check=check)
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state), spec


def test_the_review_gets_its_correction_even_when_the_checks_used_all_of_theirs(root, name):
    ctx, spec = counted_ctx(root, name, bad={1, 2})
    res = run_task(ctx, spec)
    assert res.ok and (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "4"
    assert [t.id for t in ctx.provider.calls] == ["struktur"] * 3 + ["gegenpruefung", "struktur"]
    assert res.hints == [HINWEIS] and tasks.OPEN_FINDINGS not in res.notes


def test_a_correction_of_the_review_that_breaks_a_check_leaves_the_checked_result_and_the_finding(root, name):
    ctx, spec = counted_ctx(root, name, bad={1, 2, 4})
    res = run_task(ctx, spec)
    assert res.ok and (ctx.pdir / "entwurf.md").read_text(encoding="utf-8") == "3"
    assert tasks.OPEN_FINDINGS in res.notes
    assert res.hints[0]["art"] == "fehler" and "Entscheidung fehlt" in res.hints[0]["text"] and res.hints[1] == HINWEIS
    assert ctx.state.data["notes"]["struktur"] == res.hints


def test_provider_failure_in_the_review_takes_nothing_over(root, name):
    ctx = make_ctx(root, name, "mittel", RunResult(ok=False, error=ProviderError.TIMEOUT, message="Zeit abgelaufen"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.provider_error is ProviderError.TIMEOUT and not (ctx.pdir / "entwurf.md").exists()
