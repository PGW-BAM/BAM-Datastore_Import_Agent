"""Guards of the sequence: a checkpoint is decided only for what was shown, the confirmation counts once, and
broken files stop the flow with a message instead of an exception."""

import json
import shutil

import kit
import pytest
from test_steps_cases import Standard, age_check, earlier_project

from bam_app import steps
from bam_app.state import State
from bam_app.workspace import Workspace

INV = "/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN"


def to_confirm(flow):
    assert kit.drive(flow, stop_at="E").gate == "E"
    assert steps.decide(flow, "E", "E freigegeben") is None
    stop = steps.advance(flow)
    assert stop.kind == "openbis" and stop.data.get("confirm"), stop
    return stop


def append(path, text):
    with path.open("a", encoding="utf-8") as fh:
        fh.write(text)


def mine(openbis):
    return [k for k in openbis.samples if k.startswith("/TEST_SPACE/AG_NANO/")]


def test_confirmation_does_not_survive_an_interrupted_pass(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    flow.confirm_apply = to_confirm(flow).data["plan"]
    append(flow.ctx.pdir / "prd.md", "\nNachtrag\n")
    confirmations, stop = 0, steps.advance(flow)
    assert stop.gate == "A" and flow.confirm_apply is False
    for _ in range(40):
        if stop.kind in ("fertig", "fehler", "admin"):
            break
        if stop.kind == "freigabe":
            assert steps.decide(flow, stop.gate, f"{stop.gate} freigegeben") is None
        elif stop.kind == "senden":
            steps.sent(flow, steps.ISSUES + "1")
        elif stop.kind == "vorprojekt":
            steps.choose_precedent(flow, None, "new", "x")
        elif stop.kind == "fragen":
            steps.answer_round(flow, {q["id"]: "Antwort" for q in stop.data["fragen"]})
        elif stop.kind == "openbis" and stop.data.get("confirm"):
            confirmations += 1
            assert mine(openbis) == []                 # nothing is created before the question was asked again
            flow.confirm_apply = stop.data["plan"]
        stop = steps.advance(flow)
    assert stop.kind == "fertig" and confirmations == 1
    assert "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples


def test_confirmation_is_dropped_when_the_pass_stops_before_step_8(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    flow.confirm_apply = to_confirm(flow).data["plan"]
    flow.session = None
    stop = steps.advance(flow)
    assert stop.kind == "openbis" and flow.confirm_apply is False
    assert mine(openbis) == []


def test_E_cannot_be_approved_from_the_old_page_after_a_change_request(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    assert steps.decide(flow, "E", "Bitte S1-02 umbenennen") is None
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "E", "E freigegeben")
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "E")
    assert steps.decide(flow, "E", "E freigegeben") is None
    assert steps.advance(flow).data.get("confirm")


def test_D_and_unknown_gates_have_no_decision(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    with pytest.raises(ValueError):
        steps.decide(flow, "D", "D freigegeben")
    with pytest.raises(ValueError):
        steps.decide(flow, "D", "gesendet")
    with pytest.raises(ValueError):
        steps.decide(flow, "X", "X freigegeben")
    assert flow.ctx.state.gate("D") == "offen"


def test_change_request_at_A_must_be_shown_again_before_approval(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="A")
    assert steps.decide(flow, "A", "Abschnitt 3: Schritt 04 fehlt") is None
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "A", "A freigegeben")
    assert steps.advance(flow).gate == "A"
    assert steps.decide(flow, "A", "A freigegeben") is None


def test_B_cannot_be_approved_before_the_revision_after_a_changed_prd(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    s, p = flow.ctx.state, flow.ctx.pdir
    append(p / "prd.md", "\nNachtrag: Schritt 06 Lagerung.\n")
    assert steps.advance(flow).gate == "A"
    assert steps.decide(flow, "A", "A freigegeben") is None
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "B", "B freigegeben")
    assert steps.advance(flow).gate == "B" and s.data.get("size")
    assert steps.decide(flow, "B", "B freigegeben") is None


def test_nothing_can_be_decided_before_it_was_shown(root):
    flow = kit.make_flow(root)
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "A", "A freigegeben")
    assert flow.ctx.state.gate("A") == "offen"


def test_gap_the_person_fixes_on_the_instance_is_looked_at_again(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    gone = f"{INV}/TEM_01"
    saved = openbis.samples.pop(gone)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    with pytest.raises(steps.NotReady, match="Lücken") as e:
        steps.decide(flow, "E", "E freigegeben")
    assert "TEM_01" in str(e.value)
    openbis.samples[gone] = saved
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "E")
    assert steps.decide(flow, "E", "E freigegeben") is None


def test_sending_needs_a_fresh_standard_check_also_without_the_function(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    flow.ctx.state.data.pop("standard", None)
    with pytest.raises(steps.NotReady, match="--offline"):
        steps.sent(flow, steps.ISSUES + "5")
    assert flow.ctx.state.gate("D") == "offen"
    assert "<Issue-Link>" in (flow.ctx.pdir / "request" / "mail.txt").read_text(encoding="utf-8")


def other_division_project(root, name="fremd"):
    ws = Workspace(root)
    cfg = ws.load("synthese")["cfg"]
    ws.create_project(name, title="Fremd", title_en="Foreign", division="FB 9.9", instance=cfg["instance"],
                      space=cfg["space"], project=cfg["project"], inventory_projects=cfg["inventory_projects"])
    shutil.copy(ws.project_dir("synthese") / "design.json", ws.project_dir(name) / "design.json")
    s = State.load(ws.project_dir(name)) or State.new(ws.project_dir(name))
    s.approve("B", by="ben", text="B freigegeben")
    s.save()


def test_only_offered_projects_can_be_chosen_as_a_model(root, openbis):
    earlier_project(root)
    other_division_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="vorprojekt").kind == "vorprojekt"
    before = flow.ctx.state.data.get("precedent")
    for bad in ("gibt_es_nicht", "..", kit.NEW, "fremd", "synthese"):
        with pytest.raises(ValueError):
            steps.choose_precedent(flow, bad, "adopt")
        assert flow.ctx.state.data.get("precedent") == before


def test_a_model_project_that_is_gone_is_offered_again_or_dropped(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="vorprojekt")
    steps.choose_precedent(flow, "frueher", "adapt", "ohne TEM")
    (Workspace(root).project_dir("frueher") / "design.json").unlink()
    stop = steps.advance(flow)
    assert stop.kind in ("vorprojekt", "freigabe"), stop.text
    assert kit.drive(flow, stop_at="B").gate == "B"


def at_B_without_size(flow):
    kit.drive(flow, stop_at="B")
    s = flow.ctx.state
    s.data.pop("size", None)
    s.data["design"] = {"done": False}
    return flow.ctx.pdir / "requirements.json"


def at_B_with_step_3_again(flow):
    kit.drive(flow, stop_at="B")
    flow.ctx.state.data["steps"].pop("3")
    return flow.ctx.ws.load(flow.ctx.name)["inventory"]


def at_E_with_rights_read(flow):
    assert kit.drive(flow, stop_at="E").gate == "E"
    return flow.ctx.pdir / "structure.json"


def at_C_with_design(flow):
    kit.drive(flow, stop_at="C")
    return flow.ctx.pdir / "design.json"


def at_E_with_a_newer_check(flow):
    kit.drive(flow, stop_at="E")
    flow.ctx.state.data["steps"].pop("7")
    return flow.ctx.pdir / "reports" / "check_99991231T235959.json"


CASES = {"requirements.json": at_B_without_size, "design.json": at_C_with_design,
         "structure.json": at_E_with_rights_read, "inventory": at_B_with_step_3_again, "check": at_E_with_a_newer_check}


@pytest.mark.parametrize("case", CASES)
def test_a_broken_file_gives_a_message_and_the_flow_goes_on_after_the_repair(case, root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    if case == "check":
        openbis.samples.pop(f"{INV}/TEM_01")        # a gap that only the person can fix: step 7 reads the report
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    path = CASES[case](flow)
    original = path.read_text(encoding="utf-8") if path.is_file() else None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{kaputt", encoding="utf-8")
    flow.ctx.state.data["marker"] = case
    stop = steps.advance(flow)
    assert stop.kind == "fehler" and path.name in stop.text, stop.text
    assert f'"marker": "{case}"' in (flow.ctx.pdir / "status.json").read_text(encoding="utf-8")
    if original is None:
        path.unlink()
    else:
        path.write_text(original, encoding="utf-8")
    assert steps.advance(flow).kind != "fehler"


def test_any_other_exception_is_a_stop_and_the_state_is_saved(root, monkeypatch):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="openbis")                    # steps 1 and 2 are done: the next one is step 3

    def boom(f):
        raise RuntimeError("x")

    monkeypatch.setattr(steps, "_s3", boom)
    flow.ctx.state.data["marker"] = "saved"
    stop = steps.advance(flow)
    assert stop.kind == "fehler" and stop.data.get("unexpected")
    assert '"marker": "saved"' in (flow.ctx.pdir / "status.json").read_text(encoding="utf-8")


def test_a_failing_write_does_not_lose_a_change_of_the_standard(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    assert steps._done(flow.ctx.state, 5)
    std.change("b" * 40, lambda types: types.append({"code": "SAMPLE.NANOPARTICLE_BATCH", "properties": [], "terms": []}))
    age_check(flow, 2)
    flow.ctx.state.save()
    real, failed = steps._write_ref, []

    def once(pdir, value):
        if not failed:
            failed.append(1)
            raise OSError("gesperrt")
        return real(pdir, value)

    monkeypatch.setattr(steps, "_write_ref", once)
    assert steps.advance(flow).kind == "fehler"
    again = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    steps.advance(again)
    assert sum(t.id == "abgleich" for t in again.ctx.provider.calls) == 1
    assert again.ctx.state.data["notes"]["standard"]["now_in_standard"] == ["SAMPLE.NANOPARTICLE_BATCH"]


def test_a_design_that_is_gone_is_designed_again(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="C")
    (flow.ctx.pdir / "design.json").unlink()
    assert kit.drive(flow, stop_at="B").gate == "B"
    assert (flow.ctx.pdir / "design.json").is_file()


def test_a_prd_that_is_gone_is_written_again(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="openbis")
    (flow.ctx.pdir / "prd.md").unlink()
    assert kit.drive(flow, stop_at="A").gate == "A"
    assert (flow.ctx.pdir / "prd.md").is_file()


def test_a_request_whose_mail_is_gone_is_built_again(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    (flow.ctx.pdir / "request" / "mail.txt").unlink()
    assert kit.drive(flow, stop_at="senden").kind == "senden"
    assert "<Issue-Link>" in (flow.ctx.pdir / "request" / "mail.txt").read_text(encoding="utf-8")


def test_a_failed_prd_task_is_retried_without_asking_the_interview_again(root):
    class Failing(kit.Script):
        failed = False

        def prd(self, task):
            if not self.failed:
                self.failed = True
                raise RuntimeError("provider down")
            super().prd(task)

    ws = kit.new_project(root)
    flow = kit.make_flow(root, Failing(ws.project_dir("synthese")))
    stop = kit.drive(flow, stop_at="fehler")
    assert stop.kind == "fehler"
    calls = len(flow.ctx.provider.calls)
    stop = steps.advance(flow)
    assert stop.gate == "A"
    assert [t.id for t in flow.ctx.provider.calls[calls:]] == ["prd"]


def test_change_request_at_C_that_leaves_nothing_to_request(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)

    class Reuse(kit.Script):
        def abgleich(self, task):
            if (task.inp / "feedback.md").exists():
                design = json.loads((task.inp / "design.json").read_text(encoding="utf-8"))
                return self._write(task, "gap-report.md", kit.reuse_only(design))
            super().abgleich(task)

    ws = kit.new_project(root)
    flow = kit.make_flow(root, Reuse(ws.project_dir("synthese")), session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="C").gate == "C"
    assert steps.decide(flow, "C", "Bitte prüfen, ob nicht alles im Standard ist") is None
    s = flow.ctx.state
    assert s.gate("C") == "entfällt" and s.gate("D") == "entfällt"
    assert s.data["steps"]["6"]["state"] == "skipped" and s.data["steps"]["7"]["state"] == "skipped"
    calls = len(flow.ctx.provider.calls)
    assert kit.drive(flow, stop_at="E").gate == "E"
    assert not any(t.id == "datenmodell" for t in flow.ctx.provider.calls[calls:])


def test_change_request_at_B_keeps_the_model_project(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="vorprojekt")
    steps.choose_precedent(flow, "frueher", "adapt", "ohne TEM")
    assert kit.drive(flow, stop_at="B").gate == "B"
    assert steps.decide(flow, "B", "Bitte flacher") is None
    last = flow.ctx.provider.calls[-1]
    assert last.id == "struktur" and (last.inp / "vorprojekt" / "design.json").is_file()


def test_the_flow_can_be_closed_and_opened_before_every_step(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    ws = kit.new_project(root)
    script = kit.Script(ws.project_dir("synthese"))

    def reopen():
        return kit.make_flow(root, script, session=kit.session(root, openbis))

    stop = None
    for _ in range(80):
        flow = reopen()
        stop = steps.advance(flow)
        if stop.kind in ("fertig", "fehler", "admin"):
            break
        flow = reopen()
        if stop.kind == "fragen":
            steps.answer_round(flow, {q["id"]: "Antwort" for q in stop.data["fragen"]})
        elif stop.kind == "freigabe":
            assert steps.decide(flow, stop.gate, f"{stop.gate} freigegeben") is None
        elif stop.kind == "vorprojekt":
            steps.choose_precedent(flow, None, "new", "x")
        elif stop.kind == "senden":
            steps.sent(flow, steps.ISSUES + "123")
        elif stop.kind == "openbis" and stop.data.get("confirm"):
            flow.confirm_apply = stop.data["plan"]
            stop = steps.advance(flow)
            if stop.kind in ("fertig", "fehler"):
                break
    assert stop.kind == "fertig", stop.text


# ---- second pass: the confirmation names its plan, a half-done reset is repeated, what was shown belongs to this project


def approved_E(flow):
    assert kit.drive(flow, stop_at="E").gate == "E"
    assert steps.decide(flow, "E", "E freigegeben") is None


def test_a_confirmation_that_no_stop_asked_for_does_not_create(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    approved_E(flow)
    flow.confirm_apply = True                     # a button on page E, before any question was asked
    stop = steps.advance(flow)
    assert stop.kind == "openbis" and stop.data["confirm"] and stop.data["plan"] and mine(openbis) == []
    flow.confirm_apply = "falsch"
    again = steps.advance(flow)
    assert again.data["confirm"] and mine(openbis) == []
    flow.confirm_apply = again.data["plan"]
    assert steps.advance(flow).kind == "fertig" and mine(openbis)


def test_the_token_of_an_earlier_plan_does_not_confirm_a_new_one(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    approved_E(flow)
    old = steps.advance(flow).data["plan"]
    path = flow.ctx.pdir / "structure.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["_note"] = str(data.get("_note", "")) + " geändert"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "E")
    assert steps.decide(flow, "E", "E freigegeben") is None
    flow.confirm_apply = old
    stop = steps.advance(flow)
    assert stop.data.get("confirm") and stop.data["plan"] != old and mine(openbis) == []


def test_the_confirmation_names_the_count_of_the_dry_run_even_without_its_report(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    approved_E(flow)
    reports = sorted((flow.ctx.pdir / "reports").glob("dryrun_*.json"))
    count = len(json.loads(reports[-1].read_text(encoding="utf-8"))["created"])
    assert count > 0
    for r in reports:
        r.unlink()
    stop = steps.advance(flow)
    assert stop.data.get("confirm") and stop.data["count"] == count
    flow.confirm_apply = stop.data["plan"]
    assert steps.advance(flow).kind == "fertig"
    assert 0 < len(mine(openbis)) <= count


def test_a_failing_removal_inside_the_cascade_is_repeated(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    p, s = flow.ctx.pdir, flow.ctx.state
    append(p / "prd.md", "\nNachtrag\n")
    real = type(p).unlink

    def locked(self, *a, **k):
        if self.name == "requirements.json":
            raise PermissionError(13, "gesperrt")
        return real(self, *a, **k)

    monkeypatch.setattr(type(p), "unlink", locked)
    assert steps.advance(flow).kind == "fehler"
    assert not steps._done(s, 4)
    monkeypatch.setattr(type(p), "unlink", real)
    calls, stop = len(flow.ctx.provider.calls), None
    for _ in range(10):
        stop = steps.advance(flow)
        if stop.kind == "freigabe" and stop.gate == "A":
            assert steps.decide(flow, "A", "A freigegeben") is None
            continue
        break
    assert "struktur" in [t.id for t in flow.ctx.provider.calls[calls:]]
    assert (stop.kind, stop.gate) == ("freigabe", "B")


def test_questions_that_are_gone_are_asked_again(root):
    flow = kit.make_flow(root)
    steps.advance(flow)
    (flow.ctx.pdir / "runde.json").unlink()
    first = steps.advance(flow)
    assert first.kind == "fragen" and first.data["fragen"][0]["id"] == "ablauf"


def test_later_questions_that_are_gone_are_asked_of_the_ai_again(root):
    ws = kit.new_project(root)
    later = kit.make_flow(root, kit.Script(ws.project_dir("synthese"), rounds=2))
    steps.advance(later)
    steps.answer_round(later, {"ablauf": "Einwaage, Synthese"})
    stop = steps.advance(later)
    assert stop.kind == "fragen" and later.ctx.state.data["interview"]["round"] == 2
    (later.ctx.pdir / "runde.json").write_text("{kaputt", encoding="utf-8")
    calls = len(later.ctx.provider.calls)
    stop = steps.advance(later)
    assert stop.kind == "fragen" and [t.id for t in later.ctx.provider.calls[calls:]] == ["interview_runde"]


def test_a_missing_ablauf_is_written_again_and_decide_never_raises_valueerror(root, monkeypatch):
    from bam_app.state import NothingToApprove

    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="openbis")
    (flow.ctx.pdir / "ablauf.md").unlink()
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "A") and (flow.ctx.pdir / "ablauf.md").is_file()

    def refuse(self, *a, **k):
        raise NothingToApprove("x")

    monkeypatch.setattr(State, "approve", refuse)
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "A", "A freigegeben")


def test_a_page_whose_save_failed_was_not_shown(root, monkeypatch):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="A")
    flow.ctx.state.data["shown"].pop("A")
    real = State.save
    monkeypatch.setattr(State, "save", lambda self: (_ for _ in ()).throw(OSError("gesperrt")))
    assert steps.advance(flow).kind == "fehler"
    monkeypatch.setattr(State, "save", real)
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "A", "A freigegeben")


def test_a_copied_project_folder_carries_no_record_of_what_was_shown(root, openbis):
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="B").gate == "B"
    ws = Workspace(root)
    shutil.copytree(ws.project_dir(kit.NEW), ws.project_dir("kopie"))
    from bam_app.providers.fake import FakeProvider

    other = steps.open_flow(ws, "kopie", FakeProvider(kit.Script(ws.project_dir("synthese"))), user="ben")
    with pytest.raises(steps.NotReady):
        steps.decide(other, "B", "B freigegeben")


def test_an_answer_from_an_old_page_is_refused(root):
    class Revising(kit.Script):
        def prd(self, task):
            super().prd(task)
            if (task.inp / "feedback.md").exists():
                append(task.out / "prd.md", "\nÜberarbeitet\n")

    ws = kit.new_project(root)
    flow = kit.make_flow(root, Revising(ws.project_dir("synthese")))
    first = kit.drive(flow, stop_at="A")
    assert steps.decide(flow, "A", "Abschnitt 3: Schritt 04 fehlt") is None
    second = steps.advance(flow)
    assert second.gate == "A" and second.data["shown"] != first.data["shown"]
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "A", "A freigegeben", shown=first.data["shown"])
    assert steps.decide(flow, "A", "A freigegeben", shown=second.data["shown"]) is None


def test_an_approval_from_the_old_page_does_not_skip_the_page_of_the_new_dry_run(root, openbis, monkeypatch):
    from bam_app import openbis as ob

    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    real, calls = ob.dry_run_current, []

    def stale_once(*a, **k):
        calls.append(1)
        return False if len(calls) == 1 else real(*a, **k)

    monkeypatch.setattr(ob, "dry_run_current", stale_once)
    flow.session = None
    assert steps.advance(flow).kind == "openbis"
    try:
        steps.decide(flow, "E", "E freigegeben")
    except steps.NotReady:
        pass
    flow.session = kit.session(root, openbis)
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "E")


def test_a_change_request_needs_a_shown_page_too(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    for gate in ("B", "E"):
        with pytest.raises(steps.NotReady):
            steps.decide(flow, gate, "Bitte flacher")
    assert flow.ctx.provider.calls == []
    assert kit.drive(flow, stop_at="E").gate == "E"
    flow.ctx.state.data["shown"].pop("E")
    calls = len(flow.ctx.provider.calls)
    with pytest.raises(steps.NotReady):
        steps.decide(flow, "E", "Bitte S1-02 umbenennen")
    assert len(flow.ctx.provider.calls) == calls


@pytest.mark.parametrize("damage", ["gone", "broken"])
def test_a_lost_index_of_the_standard_repeats_the_comparison(damage, root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    index = flow.ctx.pdir / "standard_index.json"
    if damage == "gone":
        index.unlink()
    else:
        index.write_text("{kaputt", encoding="utf-8")
    std.change("d" * 40, lambda types: types.append({"code": "GANZ.ANDERES", "properties": [], "terms": []}))
    age_check(flow, 2)
    before = sum(t.id == "abgleich" for t in flow.ctx.provider.calls)
    stop = steps.advance(flow)
    assert stop.kind != "fehler", stop.text
    assert sum(t.id == "abgleich" for t in flow.ctx.provider.calls) == before + 1
