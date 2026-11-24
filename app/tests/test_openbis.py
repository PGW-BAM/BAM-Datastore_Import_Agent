import pytest

from bam_app import openbis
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
    assert openbis.can(roles, "ANNA", "/ANNA/AG_NANO") == {"create_project": True, "create_objects": True, "instance_admin": False}
    assert openbis.can(roles, "FB00_EQUIPMENT", "/FB00_EQUIPMENT/X") == {"create_project": False, "create_objects": True, "instance_admin": False}
    assert openbis.can(roles, "BAM_EQUIPMENT", "/BAM_EQUIPMENT/FB00_OPEN")["create_objects"]
    assert openbis.can(roles, "FREMD", "/FREMD/X") == {"create_project": False, "create_objects": False, "instance_admin": False}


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
