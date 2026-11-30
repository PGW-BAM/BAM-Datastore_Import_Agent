import json

import kit

from bam_app import steps


def test_whole_workflow_without_network(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "fertig", stop.text
    s, p = flow.ctx.state, flow.ctx.pdir
    assert [s.gate(g) for g in "ABCDE"] == ["freigegeben"] * 5
    assert all(steps._done(s, n) for n in range(1, 9))
    assert "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples
    assert "| 8 | Struktur anlegen | erledigt |" in (p / "STATUS.md").read_text(encoding="utf-8")
    assert "issues/123" in (p / "request" / "mail.txt").read_text(encoding="utf-8")
    assert s.data["size"]["class"] == "klein" and s.data["precedent"]["mode"] == "new"
    for page in ("prd", "struktur", "antrag", "trockenlauf"):
        assert (p / "review" / f"{page}.html").is_file()
    assert json.loads((p / "spec.json").read_text(encoding="utf-8"))["object_types"]


def test_interview_starts_with_the_persons_own_words(root):
    flow = kit.make_flow(root)
    first = steps.advance(flow)
    assert first.kind == "fragen" and first.data["fragen"][0]["id"] == "ablauf"
    assert flow.ctx.provider.calls == []                       # the first round needs no AI
    steps.answer_round(flow, {"ablauf": "Einwaage, Synthese, Aufreinigung, DLS, TEM"})
    text = (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    assert "## Runde 1: Ablauf in eigenen Worten" in text and "| Einwaage, Synthese, Aufreinigung, DLS, TEM | Person |" in text
    second = steps.advance(flow)
    assert second.kind == "fragen" and second.data["fragen"][0]["frage"] == "Welche Waage benutzen Sie?"
    assert steps.advance(flow).data == second.data and len(flow.ctx.provider.calls) == 1   # asked once, waits for the answer
    steps.answer_round(flow, {"f1": ""})
    assert "| Welche Waage benutzen Sie? | offen | – |" in (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    third = steps.advance(flow)
    assert (third.kind, third.gate) == ("freigabe", "A") and third.page.name == "prd.html"


def test_a_taken_over_suggestion_is_the_persons_answer_without_the_word_vorschlag(root):
    flow = kit.make_flow(root)
    steps.advance(flow)
    steps.answer_round(flow, {"ablauf": "Vorschlag: Einwaage, Synthese"})
    assert "| Einwaage, Synthese | Person |" in (flow.ctx.pdir / "interview.md").read_text(encoding="utf-8")
    round_ = {"fragen": [{"id": "f1", "frage": "Welche Waage?", "vorschlag": "Vorschlag:  Analysenwaage"}]}
    assert steps._plain_round(round_)["fragen"][0]["vorschlag"] == "Analysenwaage"
    assert steps.plain_suggestion("Der Vorschlag: bleibt") == "Der Vorschlag: bleibt"


def test_without_a_session_the_flow_asks_for_openbis(root):
    flow = kit.make_flow(root)
    stop = kit.drive(flow, stop_at="openbis")
    assert stop.kind == "openbis" and stop.data["action"] == "lesen" and stop.data["instance"].startswith("https://")
    assert flow.ctx.state.gate("A") == "freigegeben" and steps._done(flow.ctx.state, 2)

def test_changed_prd_after_approval_redoes_what_was_made_from_it(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    calls = len(flow.ctx.provider.calls)
    with (p / "prd.md").open("a", encoding="utf-8") as f:
        f.write("\nNachtrag: Schritt 06 Lagerung.\n")
    stop = steps.advance(flow)
    assert stop.gate == "A" and s.gate("B") == "offen" and s.gate("E") == "offen"
    assert not (p / "requirements.json").exists() and "size" not in s.data
    assert steps.decide(flow, "A", "A freigegeben") is None
    assert steps.advance(flow).gate == "B"
    again = flow.ctx.provider.calls[calls:]
    assert [task.id for task in again] == ["anforderungen", "struktur"]
    assert "geändert" in (again[-1].inp / "revision.md").read_text(encoding="utf-8")    # revised, not designed from scratch
    assert not (again[-1].inp / "feedback.md").exists()                                 # and not as a wish of the person
    assert any("Schritt 4 wird wiederholt" in e["text"] for e in s.data["log"])


def test_changed_structure_redoes_comparison_request_and_objects(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    design = json.loads((p / "design.json").read_text(encoding="utf-8"))
    design["section_names_de"] = {**design.get("section_names_de", {}), "Extra": "Zusatz"}
    (p / "design.json").write_text(json.dumps(design, ensure_ascii=False, indent=1), encoding="utf-8")
    stop = steps.advance(flow)
    assert stop.gate == "B"                                      # the approval of the structure no longer counts
    assert s.gate("C") == "offen" and s.gate("D") == "offen" and s.gate("E") == "offen"
    assert not s.data["request"]["built"] and not s.data["build"]["structure"]
    assert not any(steps._done(s, n) for n in (4, 5, 6, 7, 8))

def test_steps_done_without_a_record_are_followed_from_now_on(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    flow.ctx.state.data["made_from"] = {}                     # as in a project taken over from variant 2
    flow.ctx.state.save()
    again = kit.make_flow(root, session=kit.session(root, openbis))
    assert sorted(again.ctx.state.data["made_from"]) == ["4", "5", "6", "8"]     # 8: the list of objects exists


def test_no_request_left_means_no_request_is_rebuilt(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    script = kit.Script(kit.new_project(root).project_dir("synthese"))
    flow = kit.make_flow(root, script, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    design = json.loads((p / "design.json").read_text(encoding="utf-8"))
    script.gap = kit.reuse_only(design)                        # the standard now has everything
    s.data["steps"].pop("5")                                   # as after a change of the standard that touches the project
    stop = steps.advance(flow)
    assert s.gate("C") == "entfällt" and s.gate("D") == "entfällt" and "6" not in s.data["made_from"]
    calls = len(flow.ctx.provider.calls)
    steps.advance(flow)
    assert s.gate("C") == "entfällt" and [t.id for t in flow.ctx.provider.calls[calls:]] == []   # no datenmodell run
    assert stop.kind != "fehler", stop.text
