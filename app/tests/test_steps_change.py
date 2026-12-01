"""Going back: looking at an approved checkpoint changes nothing; only a change the person confirms sets anything going,
and then only what its revision really changes."""

import pytest

import kit

from bam_app import steps
from bam_app.providers.base import ProviderError, RunResult
from bam_app.state import State


def at_sending(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="senden").kind == "senden"
    return flow


def status_bytes(flow) -> bytes:
    return (flow.ctx.pdir / "status.json").read_bytes()


def test_the_effects_name_what_may_run_again_and_what_stays(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    s = flow.ctx.state
    before = status_bytes(flow)
    effects = steps.change_effects(s, "A")
    assert effects["gates"] == ["B", "C"] and 5 in effects["steps"] and not effects["created"] and effects["sent"] == ""
    assert steps.change_effects(s, "C")["gates"] == []
    assert status_bytes(flow) == before                  # looking is free: nothing is written
    steps.sent(flow, steps.ISSUES + "9")
    assert "issues/9" in steps.change_effects(flow.ctx.state, "B")["sent"]


def test_a_confirmed_change_revises_the_result_and_reopens_its_checkpoint(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    s = flow.ctx.state
    steps.request_change(s, "B", "Bitte die Probe als eigenes Objekt", by="anna")
    s.save()
    assert s.gate("B") == "freigegeben" and s.data["change"]["gate"] == "B"       # noted only, nothing undone yet
    calls = len(flow.ctx.provider.calls)
    stop = steps.advance(flow)
    task = flow.ctx.provider.calls[calls]
    assert task.id == "struktur" and "eigenes Objekt" in (task.inp / "feedback.md").read_text(encoding="utf-8")
    assert (stop.kind, stop.gate) == ("freigabe", "B") and "change" not in s.data
    assert "Änderung nach der Freigabe bestätigt" in " ".join(e["text"] for e in s.data["log"])
    # the fake AI writes the same structure again: nothing later changed, so C stays approved and the flow goes on
    assert steps.decide(flow, "B", "B freigegeben") is None
    assert steps.advance(flow).kind == "senden" and s.gate("C") == "freigegeben"


def test_a_failed_revision_keeps_the_approval_and_the_change(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    s = flow.ctx.state
    steps.request_change(s, "B", "Bitte anders", by="anna")
    flow.ctx.provider.handler = lambda task: RunResult(ok=False, error=ProviderError.OTHER, message="kaputt")
    assert steps.advance(flow).kind == "fehler"
    assert s.gate("B") == "freigegeben" and s.data["change"]["text"] == "Bitte anders"
    assert State.load(flow.ctx.pdir).data["change"]["gate"] == "B"                 # saved: the next pass tries again


def test_a_changed_request_has_to_be_sent_again(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    steps.sent(flow, steps.ISSUES + "9")
    s = flow.ctx.state
    steps.request_change(s, "C", "Bitte ohne das Vokabular", by="anna")
    stop = steps.advance(flow)
    assert flow.ctx.provider.calls[-1].id in ("abgleich", "datenmodell", "antragstexte")
    assert s.gate("D") == "offen" and s.gate("C") == "offen" and stop.gate == "C"


@pytest.mark.parametrize("gate, text, why", [
    ("D", "anders", "freigegebener Prüfpunkt"),          # what was sent stays sent
    ("E", "anders", "freigegebener Prüfpunkt"),          # not approved yet in this flow
    ("B", "   ", "beschreiben Sie"),
])
def test_only_an_approved_checkpoint_with_words_can_be_changed(root, openbis, monkeypatch, gate, text, why):
    flow = at_sending(root, openbis, monkeypatch)
    with pytest.raises((steps.NotReady, ValueError), match=why):
        steps.request_change(flow.ctx.state, gate, text, by="anna")
    assert "change" not in flow.ctx.state.data


def test_new_inventory_projects_read_the_instance_again_and_keep_the_structure(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    s = flow.ctx.state
    effects = steps.settings_effects(s, space_changed=False, inventory_changed=True)
    assert effects["read"] and not effects["design"] and not effects["blocked"]
    steps.settings_change(s, space_changed=False, inventory_changed=True)
    assert not steps._done(s, 3) and s.gate("B") == "freigegeben" and steps._done(s, 4)


def test_a_new_space_adapts_the_structure_and_b_is_approved_again(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    s = flow.ctx.state
    assert steps.settings_effects(s, space_changed=True, inventory_changed=False)["design"]
    steps.settings_change(s, space_changed=True, inventory_changed=False)
    assert s.gate("B") == "offen" and s.data["design"] == {"done": False, "revise": "space"}
    calls = len(flow.ctx.provider.calls)
    stop = steps.advance(flow)
    revised = [t for t in flow.ctx.provider.calls[calls:] if t.id == "struktur"]
    assert revised and "Space des Projekts" in (revised[0].workdir / "AUFGABE.md").read_text(encoding="utf-8") + "".join(
        p.read_text(encoding="utf-8") for p in revised[0].inp.rglob("*.md"))
    assert (stop.kind, stop.gate) == ("freigabe", "B")


def test_the_space_cannot_change_once_something_is_created(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow).kind == "fertig"
    s = flow.ctx.state
    assert steps.settings_effects(s, space_changed=True, inventory_changed=False)["blocked"]
    with pytest.raises(steps.NotReady, match="zweite Struktur"):
        steps.settings_change(s, space_changed=True, inventory_changed=False)
    steps.settings_change(s, space_changed=False, inventory_changed=True)        # new devices stay possible


def test_one_change_at_a_time(root, openbis, monkeypatch):
    flow = at_sending(root, openbis, monkeypatch)
    steps.request_change(flow.ctx.state, "B", "eins", by="anna")
    with pytest.raises(steps.NotReady, match="schon eine Änderung vorgemerkt"):
        steps.request_change(flow.ctx.state, "A", "zwei", by="anna")
