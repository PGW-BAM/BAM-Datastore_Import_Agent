import json
import pickle
import sys
import types

import pytest

from bam_app import backend, openbis
from bam_app.openbis import NotAllowed, Session
from bam_app.state import State
from bam_app.workspace import Workspace

FO = "as.dto.{}.fetchoptions.{}FetchOptions"
ROLES = {"objects": [
    {"role": "ADMIN", "roleLevel": "SPACE", "space": {"code": "ANNA"}, "project": None,
     "user": {"userId": "anna"}, "authorizationGroup": None},
    {"role": "USER", "roleLevel": "SPACE", "space": {"code": "FB00_EQUIPMENT"}, "project": None, "user": None,
     "authorizationGroup": {"code": "FB00", "users": [{"userId": "anna"}, {"userId": "ben"}]}},
    {"role": "USER", "roleLevel": "PROJECT", "space": None, "project": {"identifier": {"identifier": "/BAM_EQUIPMENT/FB00_OPEN"}},
     "user": None, "authorizationGroup": {"code": "FB00", "users": [{"userId": "anna"}]}},
    {"role": "ADMIN", "roleLevel": "INSTANCE", "space": None, "project": None,
     "user": {"userId": "ben"}, "authorizationGroup": None},
]}


def session(call, instance="https://playground.datastore.bam.de"):
    return Session(instance=instance, call=call, user="anna")


def test_roles_of_the_signed_in_person_direct_and_through_groups():
    seen = []

    def call(method, *params):
        seen.append((method, params))
        return ROLES

    roles = openbis.roles(session(call))
    assert seen[0][0] == "searchRoleAssignments"
    assert roles == [
        {"role": "ADMIN", "level": "SPACE", "space": "ANNA", "project": None, "via": "direkt"},
        {"role": "USER", "level": "SPACE", "space": "FB00_EQUIPMENT", "project": None, "via": "FB00"},
        {"role": "USER", "level": "PROJECT", "space": None, "project": "/BAM_EQUIPMENT/FB00_OPEN", "via": "FB00"},
    ]


def test_roles_not_readable_is_none():
    def call(method, *params):
        raise RuntimeError("Access denied")

    assert openbis.roles(session(call)) is None


def test_what_the_person_may_do():
    roles = openbis.roles(session(lambda m, *p: ROLES))
    assert openbis.can(roles, "ANNA", "/ANNA/AG_NANO") == {"create_project": True, "create_objects": True, "instance_admin": False, "only_by_instance_role": False}
    assert openbis.can(roles, "FB00_EQUIPMENT", "/FB00_EQUIPMENT/X") == {"create_project": False, "create_objects": True, "instance_admin": False, "only_by_instance_role": False}
    assert openbis.can(roles, "BAM_EQUIPMENT", "/BAM_EQUIPMENT/FB00_OPEN")["create_objects"]
    assert openbis.can(roles, "FREMD", "/FREMD/X") == {"create_project": False, "create_objects": False, "instance_admin": False, "only_by_instance_role": False}


def test_dry_run_through_the_session(root, name, openbis_fake):
    ws = Workspace(root)
    s = session(openbis_fake, ws.load(name)["instance"])
    code, text = openbis.run(ws, name, "trockenlauf", s, State.new(ws.project_dir(name)))
    assert code == 0 and "Trockenlauf" in text


def test_creating_needs_checkpoint_e_and_a_confirmation(root, name, openbis_fake):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    s = session(openbis_fake, ws.load(name)["instance"])
    with pytest.raises(NotAllowed, match="Prüfpunkt E"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    assert openbis.run(ws, name, "trockenlauf", s, state)[0] == 0      # the dry run the person saw
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="bestätigt"):
        openbis.run(ws, name, "anlegen", s, state)
    code, _ = openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    assert code == 0 and "/TEST_SPACE/AG_NANO/AG-01" in openbis_fake.samples


def test_wrong_instance_is_refused(root, name, openbis_fake):
    ws = Workspace(root)
    with pytest.raises(NotAllowed, match="Instanz"):
        openbis.run(ws, name, "lesen", session(openbis_fake, "https://andere.bam.de"), State.new(ws.project_dir(name)))


def test_login_needs_a_token_or_name_and_password(monkeypatch):
    monkeypatch.delenv("OPENBIS_TOKEN", raising=False)
    with pytest.raises(openbis.LoginError):
        openbis.login("https://playground.datastore.bam.de")


# ---------------------------------------------------------------------------------------------- rework

SECRET = "GEHEIM-TOKEN-123"


def recorder(fake):
    calls = []

    def call(method, *params):
        calls.append(method)
        return fake(method, *params)

    return call, calls


def ready(root, name, fake, secret=""):
    """Workspace, state and a session on the project's instance whose calls are recorded."""
    ws = Workspace(root)
    call, calls = recorder(fake)
    s = Session(instance=ws.load(name)["instance"], call=call, user="anna", secret=secret)
    return ws, State.new(ws.project_dir(name)), s, calls


def edit_structure(ws, name, change):
    path = ws.project_dir(name) / "structure.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def no_trace(e):
    assert e.__cause__ is None and e.__context__ is None


def test_token_in_a_failure_of_the_server_is_not_passed_on_expired_session(root, name):
    ws = Workspace(root)

    def call(method, *params):
        raise RuntimeError(f"Session token '{SECRET}' is invalid: user is not logged in.")

    s = Session(instance=ws.load(name)["instance"], call=call, user="anna", secret=SECRET)
    with pytest.raises(openbis.SessionExpired) as ei:
        openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name)))
    assert SECRET not in str(ei.value)
    no_trace(ei.value)


def test_token_in_another_failure_is_struck_out(root, name):
    ws = Workspace(root)

    def call(method, *params):
        raise RuntimeError(f"Access denied for token {SECRET} on createSamples")

    s = Session(instance=ws.load(name)["instance"], call=call, user="anna", secret=SECRET)
    with pytest.raises(backend.ToolError) as ei:
        openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name)))
    assert "***" in str(ei.value) and SECRET not in str(ei.value)
    no_trace(ei.value)


def test_text_that_looks_like_a_personal_access_token_is_struck_out():
    assert "$pat-" not in openbis.clean("Fehler bei $pat-anna-240101abcdef", None)


def test_output_of_a_successful_action_is_cleaned_too(root, name, monkeypatch):
    ws = Workspace(root)
    monkeypatch.setattr(backend, "bridge_run", lambda *a, **k: (0, f"Stand {SECRET}"))
    s = Session(instance=ws.load(name)["instance"], call=lambda m, *p: {}, user="anna", secret=SECRET)
    assert openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name))) == (0, "Stand ***")


class _Logout:
    def logout(self):
        pass


def test_login_with_a_token_the_instance_does_not_confirm(monkeypatch):
    monkeypatch.setattr(backend.bridge, "connect", lambda url, token: (_Logout(), lambda m, *p: None))
    with pytest.raises(openbis.LoginError, match="nicht bestätigt"):
        openbis.login("https://playground.datastore.bam.de", token="irgendein-token")


def test_login_whoami_failing_names_only_the_kind_of_error(monkeypatch):
    def call(method, *params):
        raise RuntimeError(f"nope {SECRET}")

    monkeypatch.setattr(backend.bridge, "connect", lambda url, token: (_Logout(), call))
    with pytest.raises(openbis.LoginError) as ei:
        openbis.login("https://playground.datastore.bam.de", token="irgendein-token")
    assert "RuntimeError" in str(ei.value) and SECRET not in str(ei.value)


def test_login_failure_carries_no_secret(monkeypatch):
    def connect(url, token):
        raise ConnectionError(f"https://anna:{token}@host/ refused")

    monkeypatch.setattr(backend.bridge, "connect", connect)
    with pytest.raises(openbis.LoginError) as ei:
        openbis.login("https://playground.datastore.bam.de", token="GEHEIM-TOKEN-123")
    assert SECRET not in str(ei.value)
    no_trace(ei.value)
    tb = ei.value.__traceback__
    while tb:
        assert not any(SECRET in repr(v) for v in tb.tb_frame.f_locals.values())
        tb = tb.tb_next


def test_password_login_keeps_the_session_token_as_secret(monkeypatch):
    class Openbis:
        def __init__(self, url, **kw):
            self.token = ""

        def login(self, user, password, save_token=False):
            self.token = SECRET

        def logout(self):
            pass

    monkeypatch.setitem(sys.modules, "pybis", types.SimpleNamespace(Openbis=Openbis))
    monkeypatch.setattr(backend.bridge, "v3_caller", lambda o: (lambda m, *p: {"userName": "anna"}))
    s = openbis.login("https://playground.datastore.bam.de", user="anna", password="pw")
    assert s.secret == SECRET and s.user == "anna"


def test_instance_address_with_credentials_is_refused_before_contact(monkeypatch):
    contacted = []
    monkeypatch.setattr(backend.bridge, "connect", lambda url, token: contacted.append(url))
    with pytest.raises(openbis.LoginError):
        openbis.login("https://anna:pw@playground.datastore.bam.de", token="irgendein-token")
    assert contacted == []


def test_repr_of_a_session_shows_nothing_secret():
    def call(m, *p):
        return None

    s = Session(instance="https://x.bam.de", call=call, user="anna", close=_Logout().logout, secret=SECRET)
    text = repr(s)
    assert SECRET not in text and "function" not in text and "method" not in text and "Openbis" not in text
    with pytest.raises(Exception):
        pickle.dumps(s)


def test_closing_never_raises():
    def logout():
        raise ConnectionError("VPN weg")

    s = Session(instance="https://x.bam.de", call=lambda m, *p: None, user="anna", close=logout)
    s.close()


@pytest.mark.parametrize("address", ["HTTPS://Playground.Datastore.BAM.de/", "https://playground.datastore.bam.de:443"])
def test_same_instance_in_another_spelling_is_accepted(root, name, openbis_fake, address, monkeypatch):
    ws = Workspace(root)
    monkeypatch.setattr(backend, "bridge_run", lambda *a, **k: (0, "ok"))
    s = session(openbis_fake, address)
    assert openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name))) == (0, "ok")


@pytest.mark.parametrize("address", ["http://playground.datastore.bam.de", "https://andere.datastore.bam.de"])
def test_other_scheme_or_host_is_refused(root, name, openbis_fake, address):
    ws = Workspace(root)
    with pytest.raises(NotAllowed):
        openbis.run(ws, name, "lesen", session(openbis_fake, address), State.new(ws.project_dir(name)))


def test_creating_needs_the_dry_run_first(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="Trockenlauf"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    openbis.run(ws, name, "trockenlauf", s, state)
    assert state.data["build"]["dryrun_sha"] == openbis.plan_sha(ws.project_dir(name) / "structure.json")
    assert openbis.run(ws, name, "anlegen", s, state, confirmed=True)[0] == 0


def test_a_list_changed_after_the_dry_run_is_not_created(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    edit_structure(ws, name, lambda d: d.update(_note="geändert"))
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="seit dem Trockenlauf"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)


def test_an_attached_file_changed_after_the_dry_run_is_not_created(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    pdir = ws.project_dir(name)
    (pdir / "sop_workflow_plan.txt").write_text("Version 1", encoding="utf-8")
    edit_structure(ws, name, lambda d: d["objects"][0]["props"].update(FOR_WHAT="@file:sop_workflow_plan.txt"))
    assert openbis.run(ws, name, "trockenlauf", s, state)[0] == 0
    (pdir / "sop_workflow_plan.txt").write_text("Version 2", encoding="utf-8")
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="seit dem Trockenlauf"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)


def _foreign_space(d):
    d["space"] = "FREMD"


def _foreign_collection(d):
    d["objects"][1]["collection"] = "/OTHER/PRJ/COLL"


@pytest.mark.parametrize("change", [_foreign_space, _foreign_collection])
@pytest.mark.parametrize("action", ["trockenlauf", "anlegen"])
def test_only_the_projects_own_space_and_project(root, name, openbis_fake, change, action):
    ws, state, s, calls = ready(root, name, openbis_fake)
    if action == "anlegen":
        openbis.run(ws, name, "trockenlauf", s, state)      # a recorded dry run, so that the target check is reached
    edit_structure(ws, name, change)
    if action == "anlegen":
        state.data["build"]["dryrun_sha"] = openbis.plan_sha(ws.project_dir(name) / "structure.json")
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="im eigenen Projekt"):
        openbis.run(ws, name, action, s, state, confirmed=True)
    assert not [c for c in calls if c.startswith("create")]


def test_another_structure_file_in_project_yaml_is_refused(root, name, openbis_fake):
    ws, state, s, calls = ready(root, name, openbis_fake)
    pdir = ws.project_dir(name)
    (pdir / "andere.json").write_text((pdir / "structure.json").read_text(encoding="utf-8"), encoding="utf-8")
    yaml_file = pdir / "project.yaml"
    yaml_file.write_text(yaml_file.read_text(encoding="utf-8") + "structure: andere.json\n", encoding="utf-8")
    with pytest.raises(NotAllowed):
        openbis.run(ws, name, "trockenlauf", s, state)
    assert not [c for c in calls if c.startswith("create")]


def test_stale_or_skipped_checkpoint_e_does_not_create(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    state.approve("E", by="anna", text="E freigegeben")
    edit_structure(ws, name, lambda d: d.update(_note="geändert"))
    with pytest.raises(NotAllowed):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    state.skip_gate("E", "nicht nötig")
    with pytest.raises(NotAllowed):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)


def test_a_state_of_another_project_is_refused(root, name, openbis_fake, tmp_path):
    ws, _, s, _ = ready(root, name, openbis_fake)
    with pytest.raises(ValueError):
        openbis.run(ws, name, "lesen", s, State.new(tmp_path / "anderes"))


@pytest.mark.parametrize("action", ["lesen", "pruefen", "trockenlauf"])
def test_reading_actions_change_nothing(root, name, openbis_fake, action):
    ws, state, s, calls = ready(root, name, openbis_fake)
    openbis.run(ws, name, action, s, state)
    assert calls and not [c for c in calls if c.startswith(("create", "update", "delete"))]


def test_user_ids_are_compared_without_case_and_nobody_means_nothing():
    assert openbis.roles(Session(instance="x", call=lambda m, *p: ROLES, user="Anna"))[0]["space"] == "ANNA"
    assert openbis.roles(Session(instance="x", call=lambda m, *p: ROLES, user="")) == []


def test_rights_that_come_only_from_an_instance_role():
    def r(role, level, space=None):
        return {"role": role, "level": level, "space": space, "project": None, "via": "direkt"}

    own = openbis.can([r("ADMIN", "SPACE", "ANNA")], "ANNA", "/ANNA/X")
    assert own["create_project"] and not own["only_by_instance_role"]
    inst = openbis.can([r("ADMIN", "INSTANCE")], "ANNA", "/ANNA/X")
    assert inst["create_project"] and inst["only_by_instance_role"]
    user = openbis.can([r("USER", "SPACE", "ANNA")], "ANNA", "/ANNA/X")
    assert not user["create_project"] and user["create_objects"]


# ---------------------------------------------------------------------------------------------- second pass


def test_a_dry_run_counts_only_for_its_own_instance(root, name, openbis_fake):
    ws, state, s, calls = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    assert openbis.dry_run_current(ws, name, state) is True
    yaml_file = ws.project_dir(name) / "project.yaml"
    yaml_file.write_text(yaml_file.read_text(encoding="utf-8").replace(
        "https://playground.datastore.bam.de", "https://main.datastore.bam.de"), encoding="utf-8")
    state.approve("E", by="anna", text="E freigegeben")
    assert openbis.dry_run_current(ws, name, state) is False
    main = Session(instance="https://main.datastore.bam.de", call=s.call, user="anna")
    with pytest.raises(NotAllowed, match="Trockenlauf"):
        openbis.run(ws, name, "anlegen", main, state, confirmed=True)
    assert not [c for c in calls if c.startswith("create")]


def _probe_session(root, name, failure, probe):
    """A session whose actions fail with `failure` and whose who-am-I question is answered by `probe`."""
    ws = Workspace(root)

    def call(method, *params):
        if method == "getSessionInformation":
            if isinstance(probe, Exception):
                raise probe
            return probe
        raise RuntimeError(failure)

    return ws, Session(instance=ws.load(name)["instance"], call=call, user="anna", secret=SECRET)


def test_a_failure_with_the_word_session_in_the_output_is_not_an_expired_session(root, name, monkeypatch):
    ws = Workspace(root)

    def bridge_run(*a, **k):
        raise backend.ToolError("angelegt: MESS_SESSION_03\nRuntimeError: Invalid value for property NOTES")

    monkeypatch.setattr(backend, "bridge_run", bridge_run)
    s = Session(instance=ws.load(name)["instance"], call=lambda m, *p: {"userName": "anna"}, user="anna", secret=SECRET)
    with pytest.raises(backend.ToolError) as ei:
        openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name)))
    assert not isinstance(ei.value, openbis.SessionExpired)
    no_trace(ei.value)


@pytest.mark.parametrize("failure, probe, expected", [
    (f"Fehler mit {SECRET}", None, openbis.SessionExpired),
    ("Session is no longer valid. Please log in again.", ConnectionError("VPN"), openbis.SessionExpired),
    ("ConnectionError: VPN", ConnectionError("VPN"), backend.ToolError),
])
def test_an_expired_session_is_asked_of_the_server(root, name, failure, probe, expected):
    ws, s = _probe_session(root, name, failure, probe)
    with pytest.raises(Exception) as ei:
        openbis.run(ws, name, "lesen", s, State.new(ws.project_dir(name)))
    assert type(ei.value) is expected
    assert SECRET not in str(ei.value)
    no_trace(ei.value)


def test_a_missing_structure_file_is_a_marker_and_not_a_current_dry_run(root, name, openbis_fake, tmp_path):
    assert isinstance(openbis.plan_sha(tmp_path / "structure.json"), str)
    ws, state, _, _ = ready(root, name, openbis_fake)
    (ws.project_dir(name) / "structure.json").unlink()
    assert openbis.dry_run_current(ws, name, state) is False


def test_an_address_without_scheme_or_host_is_refused(root, name, openbis_fake, monkeypatch):
    ws = Workspace(root)
    with pytest.raises(NotAllowed, match="unvollständig"):
        openbis.run(ws, name, "lesen", session(openbis_fake, "playground.datastore.bam.de"), State.new(ws.project_dir(name)))
    contacted = []
    monkeypatch.setattr(backend.bridge, "connect", lambda url, token: contacted.append(url))
    with pytest.raises(openbis.LoginError):
        openbis.login("playground.datastore.bam.de", token="GEHEIM-TOKEN-123")
    assert contacted == []


def test_the_encoded_and_the_dollarless_form_of_the_secret_are_struck_out():
    assert "pat-anna" not in openbis.clean("x %24pat-anna-240101abcdef y", None)
    s = Session(instance="https://x.bam.de", call=lambda m, *p: None, secret="$pat-GEHEIM-TOKEN-123")
    text = openbis.clean("a %24pat-GEHEIM-TOKEN-123 b pat-GEHEIM-TOKEN-123 c", s)
    assert "GEHEIM" not in text


def test_a_login_the_instance_does_not_confirm_signs_out_and_holds_nothing(monkeypatch):
    out = []

    class Openbis:
        def __init__(self, url, **kw):
            self.token = ""

        def login(self, user, password, save_token=False):
            self.token = SECRET

        def logout(self):
            out.append("logout")

    monkeypatch.setitem(sys.modules, "pybis", types.SimpleNamespace(Openbis=Openbis))
    monkeypatch.setattr(backend.bridge, "v3_caller", lambda o: (lambda m, *p: None))
    with pytest.raises(openbis.LoginError) as ei:
        openbis.login("https://playground.datastore.bam.de", user="anna", password="pw")
    assert out == ["logout"]
    tb = ei.value.__traceback__
    while tb:
        assert not any(SECRET in repr(v) for v in tb.tb_frame.f_locals.values())
        tb = tb.tb_next


def test_a_list_edited_while_the_dry_run_runs_is_not_recorded(root, name, openbis_fake, monkeypatch):
    ws, state, s, _ = ready(root, name, openbis_fake)

    def bridge_run(*a, **k):
        edit_structure(ws, name, lambda d: d.update(_note="während des Laufs"))
        return 0, ""

    monkeypatch.setattr(backend, "bridge_run", bridge_run)
    assert openbis.run(ws, name, "trockenlauf", s, state)[0] == 0
    assert not state.data.get("build", {}).get("dryrun_sha")
    assert openbis.dry_run_current(ws, name, state) is False


def test_a_foreign_space_without_objects_is_refused(root, name, openbis_fake):
    ws, state, s, calls = ready(root, name, openbis_fake)

    def change(d):
        d["space"] = "FREMD"
        d["objects"] = []

    edit_structure(ws, name, change)
    with pytest.raises(NotAllowed, match="im eigenen Projekt"):
        openbis.run(ws, name, "trockenlauf", s, state)
    assert not [c for c in calls if c.startswith("create")]


@pytest.mark.parametrize("change", [_foreign_space, _foreign_collection])
def test_the_target_check_is_what_refuses_a_recorded_and_approved_list(root, name, openbis_fake, change):
    ws, state, s, calls = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    edit_structure(ws, name, change)
    state.data["build"]["dryrun_sha"] = openbis.plan_sha(ws.project_dir(name) / "structure.json")
    state.approve("E", by="anna", text="E freigegeben")
    with pytest.raises(NotAllowed, match="im eigenen Projekt"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    assert not [c for c in calls if c.startswith("create")]


def test_a_stale_checkpoint_e_refuses_even_after_a_new_dry_run(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    state.approve("E", by="anna", text="E freigegeben")
    edit_structure(ws, name, lambda d: d.update(_note="geändert"))
    openbis.run(ws, name, "trockenlauf", s, state)
    with pytest.raises(NotAllowed, match="Prüfpunkt E"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)


def test_a_skipped_checkpoint_e_refuses(root, name, openbis_fake):
    ws, state, s, _ = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    state.skip_gate("E", "x")
    with pytest.raises(NotAllowed, match="Prüfpunkt E"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)


def test_without_a_user_there_are_no_roles_even_when_others_have_some():
    assert openbis.roles(Session(instance="x", call=lambda m, *p: ROLES, user="")) == []


def test_checkpoint_e_is_given_for_one_plan(root, name, openbis_fake):
    ws, state, s, calls = ready(root, name, openbis_fake)
    openbis.run(ws, name, "trockenlauf", s, state)
    state.approve("E", by="anna", text="E freigegeben")
    build = state.data["build"]
    state.data["gates"]["E"]["plan"] = "anderer-plan@https://playground.datastore.bam.de:443"
    with pytest.raises(NotAllowed, match="anderen Trockenlauf freigegeben"):
        openbis.run(ws, name, "anlegen", s, state, confirmed=True)
    assert not [c for c in calls if c.startswith("create")]
    state.data["gates"]["E"]["plan"] = f"{build['dryrun_sha']}@{build['dryrun_instance']}"
    assert openbis.run(ws, name, "anlegen", s, state, confirmed=True)[0] == 0


def test_two_addresses_are_the_same_instance_only_when_complete_and_equal():
    assert openbis.same_instance("https://a.example.org", "HTTPS://a.example.org:443/")
    assert not openbis.same_instance("https://a.example.org", "https://b.example.org")
    assert not openbis.same_instance("https://a.example.org", "http://a.example.org")
    assert not openbis.same_instance("", "") and not openbis.same_instance("a.example.org", "a.example.org")
