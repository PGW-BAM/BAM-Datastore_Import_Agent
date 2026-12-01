import json
import shutil
from datetime import datetime, timedelta, timezone

import kit
import pytest
import yaml

from bam_app import openbis as ob
from bam_app import standard, steps
from bam_app.state import State
from bam_app.workspace import Workspace


def test_change_request_goes_back_to_the_ai_and_is_no_approval(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="A")
    calls = len(flow.ctx.provider.calls)
    assert steps.decide(flow, "A", "Abschnitt 3: Schritt 04 fehlt") is None
    last = flow.ctx.provider.calls[-1]
    assert len(flow.ctx.provider.calls) == calls + 1 and last.id == "prd"
    assert (last.inp / "feedback.md").read_text(encoding="utf-8") == "Abschnitt 3: Schritt 04 fehlt"
    assert flow.ctx.state.gate("A") == "offen" and steps.advance(flow).gate == "A"


def test_changed_file_reopens_the_approval(root):
    flow = kit.make_flow(root)
    kit.drive(flow, stop_at="openbis")
    assert steps._done(flow.ctx.state, 2)
    with open(flow.ctx.pdir / "prd.md", "a", encoding="utf-8") as fh:
        fh.write("\nNachtrag von Hand\n")
    stop = steps.advance(flow)
    assert (stop.kind, stop.gate) == ("freigabe", "A") and not steps._done(flow.ctx.state, 2)
    assert "gilt nicht mehr: prd.md" in flow.ctx.state.data["log"][-1]["text"]


def earlier_project(root, name="frueher"):
    ws = Workspace(root)
    shutil.copytree(ws.project_dir("synthese"), ws.project_dir(name))
    s = State.new(ws.project_dir(name))
    s.approve("B", by="ben", text="B freigegeben")
    s.save()


def test_earlier_project_is_offered_and_handed_to_the_design_task(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow, stop_at="vorprojekt")
    assert [x["project"] for x in stop.data["precedents"]] == ["frueher"]
    steps.choose_precedent(flow, "frueher", "adapt", "ohne TEM")
    assert kit.drive(flow, stop_at="B").gate == "B"
    task = next(t for t in flow.ctx.provider.calls if t.id == "struktur")
    assert (task.inp / "vorprojekt" / "design.json").is_file()
    assert "frueher" in (task.inp / "vorprojekt" / "hinweis.md").read_text(encoding="utf-8")
    assert "Anpassen: ohne TEM" in (task.inp / "vorprojekt" / "hinweis.md").read_text(encoding="utf-8")


def test_designing_anew_despite_an_earlier_project_is_recorded(root, openbis):
    earlier_project(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="B")                      # drive() answers "new"
    d = flow.ctx.state.data["deviations"][0]
    assert (d["setting"], d["recommended"], d["chosen"], d["reason"]) == ("vorprojekt", "frueher", "neu entwerfen", "anderer Ablauf")


def test_nothing_to_request_skips_request_and_delivery(root, openbis):
    ws = kit.new_project(root)
    design = json.loads((ws.project_dir("synthese") / "design.json").read_text(encoding="utf-8"))
    script = kit.Script(ws.project_dir("synthese"), gap=kit.reuse_only(design))     # every code is found in the standard
    flow = kit.make_flow(root, script=script, session=kit.session(root, openbis))
    stop = kit.drive(flow, stop_at="E")
    s = flow.ctx.state
    assert stop.gate == "E" and s.gate("C") == "entfällt" and s.gate("D") == "entfällt"
    assert s.data["steps"]["6"]["state"] == "skipped" and s.data["steps"]["7"]["state"] == "skipped"
    assert not any(t.id == "datenmodell" for t in flow.ctx.provider.calls)


def test_missing_type_on_the_instance_waits_for_the_admin(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    del openbis.types["SAMPLE.NANOPARTICLE_BATCH"]
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "admin" and any("SAMPLE.NANOPARTICLE_BATCH" in m["what"] for m in stop.data["missing"])
    assert "SAMPLE.NANOPARTICLE_BATCH" in (flow.ctx.pdir / "request" / "nachfrage.md").read_text(encoding="utf-8")
    asked = sum(t.id == "nachfrage" for t in flow.ctx.provider.calls)
    assert steps.advance(flow).kind == "admin"
    assert sum(t.id == "nachfrage" for t in flow.ctx.provider.calls) == asked        # same gaps: not written again


def test_checkpoint_e_cannot_be_approved_while_the_check_reports_gaps(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")
    report = sorted((flow.ctx.pdir / "reports").glob("check_*.json"))[-1]
    data = json.loads(report.read_text(encoding="utf-8"))
    report.write_text(json.dumps({**data, "ready": False}), encoding="utf-8")
    with pytest.raises(steps.NotReady, match="Lücken"):
        steps.decide(flow, "E", "E freigegeben")
    assert flow.ctx.state.gate("E") == "offen"


def test_no_right_to_create_the_project_stops_before_the_dry_run(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    monkeypatch.setattr(ob, "roles", lambda session: [{"role": "USER", "level": "SPACE", "space": "TEST_SPACE", "project": None, "via": "FB00"}])
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    stop = kit.drive(flow)
    assert stop.kind == "fehler" and "kein Projekt anlegen" in stop.text
    assert not list((flow.ctx.pdir / "reports").glob("dryrun_*.json"))


def test_approving_another_variant_is_a_change_request(root, openbis):
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="B")
    assert steps.decide(flow, "B", "B freigegeben (Variante ZZ)") is None
    last = flow.ctx.provider.calls[-1]
    assert last.id == "struktur" and (last.inp / "feedback.md").read_text(encoding="utf-8") == "Bitte Variante ZZ ausarbeiten."
    assert flow.ctx.state.gate("B") == "offen"


# ---- standard: always fresh


class Standard:
    """Plays standard.update: returns what the test sets and can rewrite the workspace catalog."""

    def __init__(self, root):
        self.root, self.sha, self.fresh, self.calls = root, "a" * 40, True, 0

    def change(self, sha, edit):
        path = self.root / "generated" / "catalog.json"
        cat = json.loads(path.read_text(encoding="utf-8"))
        edit(cat["types"])
        cat["sha"] = self.sha = sha
        path.write_text(json.dumps(cat), encoding="utf-8")

    def __call__(self):
        self.calls += 1
        if not self.fresh:
            return standard.Update(fresh=False, ref="main", sha=self.sha, kind="network",
                                   reason="GitHub ist nicht erreichbar (Netz, Proxy oder Zeitüberschreitung).")
        return standard.Update(fresh=True, ref="main", sha=self.sha, date="2026-11-24",
                               checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def age_check(flow, hours):
    st = flow.ctx.state.data["standard"]
    st["checked_at"] = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")


def test_standard_is_recorded_and_asked_at_most_once_an_hour(root):
    std = Standard(root)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)
    steps.advance(flow)
    assert std.calls == 1 and flow.ctx.state.data["standard"]["sha"] == "a" * 40
    assert yaml.safe_load((flow.ctx.pdir / "project.yaml").read_text(encoding="utf-8"))["bam_masterdata"] == "main@aaaaaaa"
    assert (flow.ctx.pdir / "standard_index.json").is_file()
    age_check(flow, 2)
    steps.advance(flow)
    assert std.calls == 2


def test_standard_change_that_touches_the_project_repeats_the_comparison(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    assert steps._done(flow.ctx.state, 5)
    std.change("b" * 40, lambda types: types.append({"code": "SAMPLE.NANOPARTICLE_BATCH", "properties": [], "terms": []}))
    age_check(flow, 2)
    before = sum(t.id == "abgleich" for t in flow.ctx.provider.calls)
    steps.advance(flow)
    assert sum(t.id == "abgleich" for t in flow.ctx.provider.calls) == before + 1
    assert flow.ctx.state.data["notes"]["standard"]["now_in_standard"] == ["SAMPLE.NANOPARTICLE_BATCH"]
    assert any("inzwischen im Standard: SAMPLE.NANOPARTICLE_BATCH" in e["text"] for e in flow.ctx.state.data["log"])


def test_standard_change_elsewhere_changes_nothing_in_the_project(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="C")
    std.change("c" * 40, lambda types: types.append({"code": "GANZ.ANDERES", "properties": [], "terms": []}))
    age_check(flow, 2)
    before = len(flow.ctx.provider.calls)
    assert steps.advance(flow).gate == "C" and len(flow.ctx.provider.calls) == before
    assert "ohne Auswirkungen" in flow.ctx.state.data["log"][-1]["text"]
    assert flow.ctx.state.data["standard"]["sha"] == "c" * 40


def test_without_github_work_goes_on_but_sending_is_blocked(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="senden")
    std.fresh = False
    age_check(flow, 30)
    assert steps.advance(flow).kind == "senden"                       # still working with the old state
    with pytest.raises(steps.NotReady, match="frisch von GitHub"):
        steps.sent(flow, steps.ISSUES + "7")
    assert flow.ctx.state.gate("D") == "offen"
    std.fresh = True
    steps.sent(flow, steps.ISSUES + "7")
    assert flow.ctx.state.gate("D") == "freigegeben"


def test_for_showing_the_app_d_goes_on_without_an_issue_and_says_so(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    mail = (flow.ctx.pdir / "request" / "mail.txt").read_text(encoding="utf-8")
    steps.not_sent(flow)
    s = flow.ctx.state
    assert s.gate("D") == "freigegeben" and s.data["gates"]["D"]["note"] == steps.NOT_SENT
    assert (flow.ctx.pdir / "request" / "mail.txt").read_text(encoding="utf-8") == mail        # nothing filled in
    assert steps.advance(flow).kind != "senden" and s.data["steps"]["6"]["note"] == steps.NOT_SENT
    assert steps.NOT_SENT in (flow.ctx.pdir / "STATUS.md").read_text(encoding="utf-8")


def test_without_c_there_is_no_going_on_without_an_issue(root):
    flow = kit.make_flow(root)
    with pytest.raises(steps.NotReady, match="Prüfpunkt C"):
        steps.not_sent(flow)


def test_sent_needs_a_real_issue_link(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="senden")
    for bad in ("", "https://example.org/1", steps.ISSUES + "new", "gesendet"):
        with pytest.raises(ValueError):
            steps.sent(flow, bad)


def test_no_catalog_and_no_github_stops_at_step_one(root):
    std = Standard(root)
    std.fresh = False
    (root / "generated" / "catalog.json").unlink()
    stop = steps.advance(kit.make_flow(root, refresh_standard=std))
    assert stop.kind == "fehler" and "GitHub" in stop.text

def test_after_a_failed_check_the_app_waits_before_it_tries_again(root):
    std = Standard(root)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)                                        # the first check succeeds
    std.fresh = False
    age_check(flow, 2)
    steps.advance(flow)
    steps.advance(flow)
    assert std.calls == 2                                      # one failed attempt, then not again within ten minutes
    assert any("GitHub ist nicht erreichbar" in e["text"] for e in flow.ctx.state.data["log"])
    st = flow.ctx.state.data["standard"]
    st["tried_at"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(timespec="seconds")
    steps.advance(flow)
    assert std.calls == 3

def test_sending_names_the_real_reason_when_it_is_not_the_connection(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    std = Standard(root)
    flow = kit.make_flow(root, session=kit.session(root, openbis), refresh_standard=std)
    kit.drive(flow, stop_at="senden")
    age_check(flow, 30)
    reason = "Der neue Stand von bam-masterdata lässt sich nicht auswerten. Die App arbeitet mit dem bisherigen Katalog weiter."
    flow.refresh_standard = lambda: standard.Update(fresh=False, ref="main", sha=std.sha, kind="build", reason=reason)
    with pytest.raises(steps.NotReady, match="lässt sich nicht auswerten"):
        steps.sent(flow, steps.ISSUES + "7")

def test_a_second_expired_session_for_the_same_action_stops_asking(root, openbis, monkeypatch):
    from bam_app import openbis as ob

    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")

    def expired(*args, **kw):
        raise ob.SessionExpired("Die Anmeldung an openBIS ist abgelaufen. Bitte melden Sie sich erneut an.")

    monkeypatch.setattr(ob, "run", expired)
    first = steps._openbis(flow, "trockenlauf")
    assert first.kind == "openbis" and flow.session is None      # sign in again
    flow.session = kit.session(root, openbis)
    second = steps._openbis(flow, "trockenlauf")
    assert second.kind == "fehler" and "erneutem Anmelden" in second.text


def test_a_clone_moved_by_another_window_makes_the_check_due_at_once(root, monkeypatch):
    std = Standard(root)
    std.change("a" * 40, lambda types: None)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)
    assert std.calls == 1
    age_check(flow, 0.01)                                   # the last check is a minute old
    monkeypatch.setattr(standard, "clone_commit", lambda clone=None: "a" * 40)
    steps.advance(flow)
    assert std.calls == 1                                   # clone and catalog agree: the hourly limit holds
    monkeypatch.setattr(standard, "clone_commit", lambda clone=None: "b" * 40)
    steps.advance(flow)
    assert std.calls == 2


def test_an_inventory_export_of_another_instance_is_read_again(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="B")
    prj = flow.ctx.ws.load(flow.ctx.name)
    assert steps._inventory_ok(prj)
    inv = json.loads(prj["inventory"].read_text(encoding="utf-8"))
    inv["instance"] = "https://eine-andere-instanz.example.org"
    prj["inventory"].write_text(json.dumps(inv), encoding="utf-8")
    assert not steps._inventory_ok(prj)
    flow.ctx.state.data["steps"].pop("3")
    flow.session = None
    stop = steps.advance(flow)
    assert stop.kind == "openbis" and stop.data["action"] == "lesen"


def test_an_everyday_file_error_is_not_called_a_defect_of_the_app(root, monkeypatch):
    flow = kit.make_flow(root, refresh_standard=Standard(root))

    def locked(pdir, value):
        raise PermissionError(13, "Zugriff verweigert", str(flow.ctx.pdir / "project.yaml"))

    monkeypatch.setattr(steps, "_write_ref", locked)
    stop = steps.advance(flow)
    assert stop.kind == "fehler" and "project.yaml" in stop.text and "Zugriff verweigert" in stop.text
    assert "unexpected" not in stop.data and str(flow.ctx.pdir) not in stop.text


def test_the_approval_of_e_names_the_plan_it_was_given_for(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    assert kit.drive(flow, stop_at="E").gate == "E"
    assert steps.decide(flow, "E", "E freigegeben") is None
    build = flow.ctx.state.data["build"]
    assert flow.ctx.state.data["gates"]["E"]["plan"] == f"{build['dryrun_sha']}@{build['dryrun_instance']}"
    assert kit.drive(flow).kind == "fertig" and "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples


def moved_flow(root, monkeypatch):
    std = Standard(root)
    std.change("a" * 40, lambda types: None)
    flow = kit.make_flow(root, refresh_standard=std)
    steps.advance(flow)
    assert std.calls == 1
    monkeypatch.setattr(standard, "clone_commit", lambda clone=None: "b" * 40)      # differs from the catalog
    return std, flow


def test_a_differing_clone_does_not_skip_the_back_off_after_a_failed_attempt(root, monkeypatch):
    std, flow = moved_flow(root, monkeypatch)
    st = flow.ctx.state.data["standard"]
    st["tried_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    st["checked_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
    steps.advance(flow)
    assert std.calls == 1
    st["tried_at"] = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(timespec="seconds")
    steps.advance(flow)
    assert std.calls == 2


def test_a_differing_clone_skips_the_hourly_limit_after_a_good_check(root, monkeypatch):
    std, flow = moved_flow(root, monkeypatch)
    age_check(flow, 0.01)
    steps.advance(flow)
    assert std.calls == 2
