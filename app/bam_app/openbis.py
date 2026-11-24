"""openBIS for the app: sign in, read the person's own roles, run the four bridge actions with the app's locks.

The token lives in this process only. It is never written anywhere and never handed to an AI provider.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Callable

from . import backend
from .state import State
from .workspace import Workspace

ACTIONS = ("lesen", "pruefen", "trockenlauf", "anlegen")
MANAGE = {"ADMIN", "POWER_USER"}          # may create projects in a space
WRITE = {"ADMIN", "POWER_USER", "USER"}   # may create collections and objects


class LoginError(RuntimeError):
    pass


class NotAllowed(RuntimeError):
    """The app refuses the action (checkpoint missing, not confirmed, wrong instance)."""


@dataclass
class Session:
    instance: str
    call: Callable                      # call(method, *params): openBIS V3 JSON API
    user: str
    close: Callable[[], None] = lambda: None


def login(instance: str, token: str | None = None, user: str | None = None, password: str | None = None) -> Session:
    """Personal access token (argument or OPENBIS_TOKEN), else user name and password. Needs pybis."""
    token = (token or os.environ.get("OPENBIS_TOKEN", "")).strip()
    if not token and not (user and password):
        raise LoginError("Zur Anmeldung braucht die App ein Token oder Benutzername und Passwort.")
    try:
        if token:
            o, call = backend.bridge.connect(instance, token)
        else:
            from pybis import Openbis

            o = Openbis(instance)
            o.login(user, password, save_token=False)
            call = backend.bridge.v3_caller(o)
        who = _whoami(call) or user or ""
    except LoginError:
        raise
    except Exception as e:  # noqa: BLE001 - network, certificate, wrong password: one message for the person
        # only the kind of failure is passed on: the text of the exception may contain the token, the password or
        # a URL with credentials, and the original exception is not chained for the same reason
        raise LoginError(f"Anmeldung an {instance} ging nicht ({type(e).__name__}). VPN an? Adresse richtig? "
                         "Token oder Passwort richtig?") from None
    return Session(instance=instance.rstrip("/"), call=call, user=who, close=o.logout)


def _whoami(call) -> str:
    try:
        info = call("getSessionInformation") or {}
    except Exception:  # noqa: BLE001
        return ""
    return info.get("userName") or (info.get("person") or {}).get("userId") or ""


def roles(session: Session) -> list[dict] | None:
    """Role assignments of the signed-in person, direct or through a group. None when they cannot be read."""
    T, fo = backend.bridge.T, "as.dto.{}.fetchoptions.{}FetchOptions"
    person = T(fo.format("person", "Person"))
    fetch = T(fo.format("roleassignment", "RoleAssignment"), space=T(fo.format("space", "Space")),
              project=T(fo.format("project", "Project")), user=person,
              authorizationGroup=T(fo.format("authorizationgroup", "AuthorizationGroup"), users=person))
    try:
        res = session.call("searchRoleAssignments", T("as.dto.roleassignment.search.RoleAssignmentSearchCriteria"), fetch)
        ref = backend.bridge.Deref(res)
        out = []
        for ra in res.get("objects", []):
            ra = ref(ra)
            user = ref(ra["user"])["userId"] if ra.get("user") else None
            group = ref(ra["authorizationGroup"]) if ra.get("authorizationGroup") else None
            members = {ref(u)["userId"] for u in (group or {}).get("users") or []}
            if user != session.user and session.user not in members:
                continue
            out.append({
                "role": ra["role"], "level": ra["roleLevel"],
                "space": ref(ra["space"])["code"] if ra.get("space") else None,
                "project": backend.bridge.ident(ref(ra["project"])["identifier"]) if ra.get("project") else None,
                "via": group["code"] if group else "direkt",
            })
        return out
    except Exception:  # noqa: BLE001 - not permitted or another server version: the app then works without this check
        return None


def can(role_list: list[dict], space: str, project: str) -> dict:
    """What the person may do in a space / project (identifier /SPACE/PROJECT)."""
    space, project = space.upper(), project.upper()
    inst = [r for r in role_list if r["level"] == "INSTANCE"]
    sp = [r for r in role_list if r["level"] == "SPACE" and (r["space"] or "").upper() == space]
    pj = [r for r in role_list if r["level"] == "PROJECT" and (r["project"] or "").upper() == project]
    return {"create_project": any(r["role"] in MANAGE for r in inst + sp),
            "create_objects": any(r["role"] in WRITE for r in inst + sp + pj),
            "instance_admin": any(r["role"] == "ADMIN" for r in inst)}


def run(ws: Workspace, name: str, action: str, session: Session, state: State, confirmed: bool = False) -> tuple[int, str]:
    """lesen | pruefen | trockenlauf | anlegen. Same files as tools/bruecke.py. Returns (exit code, output).

    anlegen only after checkpoint E and with an explicit confirmation; it creates what is missing and refuses
    while the check reports gaps (exit code 2).
    """
    if action not in ACTIONS:
        raise ValueError(action)
    prj = ws.load(name)
    if prj["instance"].rstrip("/") != session.instance.rstrip("/"):
        raise NotAllowed(f"Sie sind an {session.instance} angemeldet, das Projekt gehört zur Instanz {prj['instance']}.")
    if action == "anlegen":
        if state.gate("E") != "freigegeben":
            raise NotAllowed("Anlegen ist erst nach freigegebenem Prüfpunkt E möglich.")
        if not confirmed:
            raise NotAllowed("Das Anlegen wurde nicht bestätigt.")
    return backend.bridge_run(prj, action, session.call, yes=True)
