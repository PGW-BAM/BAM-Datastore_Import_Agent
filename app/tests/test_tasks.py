import pytest

from bam_app import tasks
from bam_app.providers.base import ProviderError, RunResult
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, TaskSpec, run_task
from bam_app.workspace import Workspace


def check(d):
    return [] if "ok" in (d.out / "note.md").read_text(encoding="utf-8") else ["note.md: das Wort „ok“ fehlt"]


SPEC = TaskSpec(id="prd", inputs=("prd.md", "fehlt_vielleicht.md?", "@catalog"), outputs=("note.md",),
                optional_outputs=("extra/more.md",), check=check)


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("prd", "struktur", "objektliste", "gegenpruefung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Nichts erfinden.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, handler):
    ws = Workspace(root)
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=State.new(ws.project_dir(name)))


def writes(*texts):
    """Handler that writes note.md with the next text on every call."""
    queue = list(texts)

    def handler(task):
        (task.out / "note.md").write_text(queue.pop(0) if len(queue) > 1 else queue[0], encoding="utf-8")

    return handler


def test_success_is_taken_over(root, name):
    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 1 and res.errors == []
    assert (ctx.pdir / "note.md").read_text(encoding="utf-8") == "ok"
    task = ctx.provider.calls[0]
    assert (task.inp / "prd.md").exists() and (task.inp / "catalog.json").exists()
    assert not (task.inp / "fehlt_vielleicht.md").exists()
    text = task.instructions.read_text(encoding="utf-8")
    assert "Anweisung für prd." in text and "- out/note.md" in text and "- out/extra/more.md (nur wenn nötig)" in text
    assert "- in/prd.md" in text and "Nichts erfinden" in text
    assert (task.tier, task.max_turns, task.time_limit) == ("mittel", 30, 900)
    assert "prd: übernommen" in ctx.state.data["log"][-1]["text"] and (ctx.pdir / "status.json").exists()


def test_failed_check_goes_back_once_with_the_message(root, name):
    ctx = make_ctx(root, name, writes("falsch", "ok"))
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2
    second = ctx.provider.calls[1]
    assert "das Wort „ok“ fehlt" in (second.inp / "pruefung.md").read_text(encoding="utf-8")
    assert second.part == "Korrektur" and "in/pruefung.md" in second.instructions.read_text(encoding="utf-8")


def test_correction_starts_from_the_last_result(root, name):
    seen = []

    def handler(task):
        note = task.out / "note.md"
        seen.append(note.read_text(encoding="utf-8") if note.exists() else None)
        note.write_text("ok" if seen[-1] else "falsch", encoding="utf-8")

    assert run_task(make_ctx(root, name, handler), SPEC).ok
    assert seen == [None, "falsch"]


def test_gives_up_after_two_corrections_and_takes_nothing(root, name):
    ctx = make_ctx(root, name, writes("falsch"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 3 and res.errors == ["note.md: das Wort „ok“ fehlt"]
    assert not (ctx.pdir / "note.md").exists() and ctx.state.data["log"] == []


def test_foreign_files_are_dropped(root, name):
    def handler(task):
        (task.out / "note.md").write_text("ok", encoding="utf-8")
        (task.out / "evil.txt").write_text("x", encoding="utf-8")
        (task.out / "extra").mkdir()
        (task.out / "extra" / "more.md").write_text("mehr", encoding="utf-8")
        (task.out / "sub").mkdir()
        (task.out / "sub" / "evil.md").write_text("x", encoding="utf-8")

    ctx = make_ctx(root, name, handler)
    assert run_task(ctx, SPEC).ok
    assert (ctx.pdir / "extra" / "more.md").exists()
    assert not (ctx.pdir / "evil.txt").exists() and not (ctx.pdir / "sub").exists()
    assert not (ctx.provider.calls[0].out / "evil.txt").exists()


def test_missing_output_is_an_error(root, name):
    res = run_task(make_ctx(root, name, lambda task: None), SPEC)
    assert not res.ok and res.errors == ["note.md: Datei fehlt"] and res.runs == 3


def test_provider_failure_stops_at_once(root, name):
    ctx = make_ctx(root, name, lambda task: RunResult(ok=False, error=ProviderError.LIMIT, message="Kontingent verbraucht"))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.provider_error is ProviderError.LIMIT and res.errors == ["Kontingent verbraucht"] and res.runs == 1


def test_missing_input_is_a_setup_problem_not_a_crash(root, name):
    spec = TaskSpec(id="prd", inputs=("gibt_es_nicht.md",), outputs=("note.md",))
    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, spec)
    assert not res.ok and res.setup_problem and res.runs == 0 and "gibt_es_nicht.md" in res.errors[0]
    assert ctx.provider.calls == []
    res = run_task(ctx, SPEC, extra={"vorprojekt/design.json": ctx.pdir / "fehlt.json"})
    assert res.setup_problem and "vorprojekt/design.json" in res.errors[0] and ctx.provider.calls == []


def test_provider_that_raises_is_a_failed_run(root, name):
    def boom(task):
        raise RuntimeError("Verbindung getrennt")

    res = run_task(make_ctx(root, name, boom), SPEC)
    assert not res.ok and res.provider_error is ProviderError.OTHER and res.runs == 1
    assert "Verbindung getrennt" in res.errors[0] and not res.setup_problem


def test_feedback_revises_the_existing_result(root, name):
    ctx = make_ctx(root, name, writes("ok"))
    (ctx.pdir / "note.md").write_text("alter Stand ok", encoding="utf-8")
    seen = {}

    def handler(task):
        seen["before"] = (task.out / "note.md").read_text(encoding="utf-8")
        seen["feedback"] = (task.inp / "feedback.md").read_text(encoding="utf-8")
        (task.out / "note.md").write_text("neuer Stand ok", encoding="utf-8")

    ctx.provider = FakeProvider(handler)
    assert run_task(ctx, SPEC, feedback="Abschnitt 3: Schritt 04 ergänzen").ok
    assert seen == {"before": "alter Stand ok", "feedback": "Abschnitt 3: Schritt 04 ergänzen"}
    assert "in/feedback.md" in ctx.provider.calls[0].instructions.read_text(encoding="utf-8")


def test_extra_inputs_and_repo_files(root, name):
    spec = TaskSpec(id="prd", inputs=("@repo:workflow/strukturmuster.md", "@repo:templates/prd.md=vorlage/prd.md"),
                    outputs=("note.md",))
    ctx = make_ctx(root, name, writes("ok"))
    assert run_task(ctx, spec, extra={"bausteine.json": {"object_types": []}, "notiz.md": "Hinweis"}).ok
    inp = ctx.provider.calls[0].inp
    assert (inp / "strukturmuster.md").exists() and (inp / "vorlage" / "prd.md").exists()
    assert (inp / "bausteine.json").read_text(encoding="utf-8").startswith("{") and (inp / "notiz.md").read_text(encoding="utf-8") == "Hinweis"


def test_check_that_cannot_run_is_not_sent_back_to_the_ai(root, name):
    from bam_app.validators import NotCheckable

    def check(d):
        raise NotCheckable("bam-masterdata ist nicht eingerichtet")

    ctx = make_ctx(root, name, writes("ok"))
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert not res.ok and res.setup_problem and res.runs == 1 and res.errors == ["bam-masterdata ist nicht eingerichtet"]
    assert not (ctx.pdir / "note.md").exists()


def test_provider_not_allowed_by_the_division(root, name):
    from bam_app.profile import ProviderRule

    ctx = make_ctx(root, name, writes("ok"))
    ctx.rule = ProviderRule(allowed=frozenset({"api_openai"}))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 0 and "nicht zu" in res.errors[0] and not res.setup_problem
    ctx.rule = ProviderRule(problem="Ein Fachbereichsprofil ist nicht lesbar (x.yaml).")
    res = run_task(ctx, SPEC)
    assert not res.ok and res.runs == 0 and res.setup_problem and "x.yaml" in res.errors[0]
    ctx.rule = ProviderRule(allowed=frozenset({"fake"}))
    assert run_task(ctx, SPEC).ok
