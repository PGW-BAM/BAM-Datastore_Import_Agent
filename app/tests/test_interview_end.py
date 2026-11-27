"""The interview ends: by the AI, by the person, or after MAX_ROUNDS rounds; the AI sees which topics it asked already.

First real start, 2026-11-27: the AI never said "fertig" and began again with step 01 after 28 rounds."""

from __future__ import annotations

import kit

from bam_app import steps


def answer(flow, stop):
    steps.answer_round(flow, {q["id"]: "Antwort" for q in stop.data["fragen"]})


def test_the_overview_counts_the_rounds_by_topic_and_leaves_out_the_starter_examples(tmp_path):
    (tmp_path / "interview.md").write_text(
        "# Interview\n\n## Runde 1: Ablaufliste (<Datum>)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n| Stimmt das? | | |\n\n"
        "## Runde 1: Ablauf in eigenen Worten (2026-11-27)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n| Ablauf? | Sägen | Person |\n\n"
        "**Verstanden:** x\n\n"
        "## Runde 2: 01 Sägen / Sawing (2026-11-27)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n| Wer? | Ich | Person |\n"
        "| Wie lange? | offen | – |\n\n"
        "## Runde 3: 01 Sägen / Sawing (2026-11-27)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n| Welche Säge? | Kasto | Person |\n",
        encoding="utf-8")
    found = steps.rounds((tmp_path / "interview.md").read_text(encoding="utf-8"))
    assert [(r["round"], r["topic"], r["asked"], r["answered"]) for r in found] == [
        (1, "Ablauf in eigenen Worten", 1, 1), (2, "01 Sägen / Sawing", 2, 1), (3, "01 Sägen / Sawing", 1, 1)]
    steps.write_overview(tmp_path, 3)
    text = (tmp_path / steps.OVERVIEW).read_text(encoding="utf-8")
    assert "Bisher 3 Runden" in text and f"noch {steps.MAX_ROUNDS - 3} Runden" in text and "letzten Runden" not in text
    assert "| 01 Sägen / Sawing | 2, 3 | 2 von 3 |" in text and "Ablaufliste" not in text
    steps.write_overview(tmp_path, steps.MAX_ROUNDS - 1)
    assert "letzten Runden" in (tmp_path / steps.OVERVIEW).read_text(encoding="utf-8")


def test_the_ai_gets_the_overview_with_each_round(root):
    flow = kit.make_flow(root, kit.Script(kit.new_project(root).project_dir("synthese"), rounds=2))
    answer(flow, steps.advance(flow))
    steps.advance(flow)
    task = flow.ctx.provider.calls[-1]
    overview = (task.workdir / "in" / "interview_stand.md").read_text(encoding="utf-8")
    assert "Bisher 1 Runden" in overview and "| Ablauf in eigenen Worten | 1 | 1 von 1 |" in overview
    assert "in/interview_stand.md" in (task.workdir / "AUFGABE.md").read_text(encoding="utf-8")


def test_the_person_can_end_the_interview(root):
    flow = kit.make_flow(root, kit.Script(kit.new_project(root).project_dir("synthese"), rounds=99))
    answer(flow, steps.advance(flow))
    second = steps.advance(flow)
    assert second.kind == "fragen"
    steps.answer_round(flow, {"f1": "Analysenwaage"}, end=True)
    text = (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    assert "| Analysenwaage | Person |" in text and "**Ende:** Die Person hat das Interview hier beendet" in text
    calls = len(flow.ctx.provider.calls)
    third = steps.advance(flow)
    assert (third.kind, third.gate) == ("freigabe", "A")
    assert [t.id for t in flow.ctx.provider.calls[calls:]] == ["prd"]          # no further round, the PRD at once


def test_the_interview_ends_after_max_rounds_even_if_the_ai_never_says_so(root, monkeypatch):
    monkeypatch.setattr(steps, "MAX_ROUNDS", 4)
    flow = kit.make_flow(root, kit.Script(kit.new_project(root).project_dir("synthese"), rounds=99))
    stop = steps.advance(flow)
    for _ in range(10):
        if stop.kind != "fragen":
            break
        answer(flow, stop)
        stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "A")
    ids = [t.id for t in flow.ctx.provider.calls]
    assert ids.count("interview_runde") == 3 and ids[-1] == "prd"              # round 1 needs no AI, rounds 2-4 do
    assert flow.ctx.state.data["interview"]["round"] == 4
