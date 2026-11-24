"""openBIS for the app: sign in, read the person's own roles, run the four bridge actions with the app's guards.

The token lives in this process only. It is never written anywhere and never handed to an AI provider, and no text
that leaves this module (messages, errors) contains it: whatever the server or pybis says is struck through first.

What the app does on an instance is small on purpose: read, check, and create the project, collections and objects
of the person's own project that are missing. It never creates types or vocabularies, changes or deletes nothing,
and creates only what the person saw in the dry run and approved at checkpoint E.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote, urlsplit

from . import backend
from .state import State, sha
from .workspace import Workspace

ACTIONS = ("lesen", "pruefen", "trockenlauf", "anlegen")
MANAGE = {"ADMIN", "POWER_USER"}          # may create projects in a space
WRITE = {"ADMIN", "POWER_USER", "USER"}   # may create collections and objects
# the wordings of a server that no longer accepts the session; applied to the last line of a failure text only
EXPIRED = re.compile(r"session.{0,40}(invalid|expired|no longer valid|timed out)|not logged in|log in again|InvalidSession", re.I)
TOKEN_LIKE = re.compile(r"(?:\$|%24)pat-[^\s'\"<>]+", re.I)


class LoginError(RuntimeError):
    pass


class NotAllowed(RuntimeError):
    """The app refuses the action (checkpoint missing, not confirmed, wrong instance, wrong target)."""


class SessionExpired(RuntimeError):
    """openBIS no longer accepts the session: the person has to sign in again."""


@dataclass
class Session:
    instance: str
    call: Callable = field(repr=False)          # call(method, *params): openBIS V3 JSON API
    user: str = ""
    close: Callable[[], None] = field(default=lambda: None, repr=False)
    secret: str = field(default="", repr=False)   # only to strike it out of texts; never written anywhere

    def __post_init__(self) -> None:
        self.close = _quietly(self.close)


def clean(text: str, session: Session | None = None) -> str:
    """A text of the server, pybis or the bridge without the token of the session and without anything that looks
    like a personal access token."""
    text = str(text)
    if session is not None and len(session.secret) >= 6:
        forms = {session.secret, quote(session.secret, safe="")}
        if session.secret.startswith("$") and len(session.secret) - 1 >= 6:
            forms.add(session.secret[1:])
        for form in sorted(forms, key=len, reverse=True):
            text = text.replace(form, "***")
    return TOKEN_LIKE.sub("***", text)


def _address(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit((url or "").strip())
    port = parts.port or {"https": 443, "http": 80}.get(parts.scheme.lower())
    return parts.scheme.lower(), (parts.hostname or "").lower(), port


def _complete(url: str) -> bool:
    scheme, host, _port = _address(url)
    return bool(scheme and host)


def same_instance(a: str, b: str) -> bool:
    """Both addresses are complete and name the same scheme, host and port."""
    return _complete(a) and _complete(b) and _address(a) == _address(b)


def _instance_key(url: str) -> str:
    """One string for an instance, equal for every spelling of the same address: <scheme>://<host>:<port>."""
    scheme, host, port = _address(url)
    return f"{scheme}://{host}:{port}"


def _quietly(fn: Callable) -> Callable[[], None]:
    def close() -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001 - signing out at the end must not end in a traceback (VPN gone)
            pass

    return close


def login(instance: str, token: str | None = None, user: str | None = None, password: str | None = None) -> Session:
    """Personal access token (argument or OPENBIS_TOKEN), else user name and password. Needs pybis.

    The sign-in counts only when the instance confirms who is signed in: a token that is wrong or expired is
    refused here, not at the first action.
    """
    token = (token or os.environ.get("OPENBIS_TOKEN", "")).strip()
    if not token and not (user and password):
        raise LoginError("Zur Anmeldung braucht die App ein Token oder Benutzername und Passwort.")
    parts = urlsplit((instance or "").strip())
    if parts.username or parts.password:
        token = password = ""
        raise LoginError("Die Adresse der Instanz darf keine Zugangsdaten enthalten.")
    if not _complete(instance):
        token = password = ""
        raise LoginError("Die Adresse der Instanz ist unvollständig (erwartet wird https://…).")
    failure, who, o, call = "", "", None, None
    try:
        if token:
            o, call = backend.bridge.connect(instance, token)
        else:
            from pybis import Openbis

            o = Openbis(instance)
            o.login(user, password, save_token=False)
            call = backend.bridge.v3_caller(o)
            token = str(getattr(o, "token", "") or "")
        who = _whoami(call)
    except Exception as e:  # noqa: BLE001 - network, certificate, wrong password: one message for the person
        failure = type(e).__name__      # only the kind: the text may contain the token, the password or a URL with both
    # raised outside the except block and with the secrets dropped from this frame: neither the exception context
    # nor a traceback that shows local variables can then carry them
    if failure or not who:
        token = password = ""
        if o is not None:
            _quietly(o.logout)()        # no half-open session behind a refused sign-in
        o = call = None
        if failure:
            raise LoginError(f"Anmeldung an {instance} ging nicht ({failure}). VPN an? Adresse richtig? "
                             "Token oder Passwort richtig?")
        raise LoginError(f"Die Instanz {instance} hat die Anmeldung nicht bestätigt. Ist das Token noch gültig?")
    return Session(instance=instance.rstrip("/"), call=call, user=who, close=_quietly(o.logout), secret=token)


def _whoami(call) -> str:
    info = call("getSessionInformation") or {}
    return info.get("userName") or (info.get("person") or {}).get("userId") or ""


def roles(session: Session) -> list[dict] | None:
    """Role assignments of the signed-in person, direct or through a group. None when they cannot be read
    (not permitted, or another server version): the server still enforces every right itself."""
    T, fo = backend.bridge.T, "as.dto.{}.fetchoptions.{}FetchOptions"
    person = T(fo.format("person", "Person"))
    fetch = T(fo.format("roleassignment", "RoleAssignment"), space=T(fo.format("space", "Space")),
              project=T(fo.format("project", "Project")), user=person,
              authorizationGroup=T(fo.format("authorizationgroup", "AuthorizationGroup"), users=person))
    me = (session.user or "").casefold()
    try:
        res = session.call("searchRoleAssignments", T("as.dto.roleassignment.search.RoleAssignmentSearchCriteria"), fetch)
        ref = backend.bridge.Deref(res)
        out = []
        for ra in res.get("objects", []):
            ra = ref(ra)
            user = ref(ra["user"])["userId"] if ra.get("user") else None
            group = ref(ra["authorizationGroup"]) if ra.get("authorizationGroup") else None
            members = {str(ref(u)["userId"]).casefold() for u in (group or {}).get("users") or []}
            if not me or (str(user or "").casefold() != me and me not in members):
                continue
            out.append({
                "role": ra["role"], "level": ra["roleLevel"],
                "space": ref(ra["space"])["code"] if ra.get("space") else None,
                "project": backend.bridge.ident(ref(ra["project"])["identifier"]) if ra.get("project") else None,
                "via": group["code"] if group else "direkt",
            })
        return out
    except Exception:  # noqa: BLE001
        return None


def can(role_list: list[dict], space: str, project: str) -> dict:
    """What the person may do in a space / project (identifier /SPACE/PROJECT).

    only_by_instance_role: the right comes from a role on the whole instance alone. That is the situation on a
    test instance; on the main instance of the Data Store nobody of a division has such a role.
    """
    space, project = space.upper(), project.upper()
    inst = [r for r in role_list if r["level"] == "INSTANCE"]
    sp = [r for r in role_list if r["level"] == "SPACE" and (r["space"] or "").upper() == space]
    pj = [r for r in role_list if r["level"] == "PROJECT" and (r["project"] or "").upper() == project]
    make_project, make_objects = any(r["role"] in MANAGE for r in sp), any(r["role"] in WRITE for r in sp + pj)
    by_instance_project, by_instance_objects = any(r["role"] in MANAGE for r in inst), any(r["role"] in WRITE for r in inst)
    return {"create_project": make_project or by_instance_project,
            "create_objects": make_objects or by_instance_objects,
            "instance_admin": any(r["role"] == "ADMIN" for r in inst),
            "only_by_instance_role": (by_instance_project and not make_project) or (by_instance_objects and not make_objects)}


def _file_refs(node) -> list[str]:
    if isinstance(node, str):
        return [node[6:]] if node.startswith("@file:") else []
    if isinstance(node, dict):
        return [r for v in node.values() for r in _file_refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in _file_refs(v)]
    return []


def plan_sha(structure_file: Path) -> str:
    """What a dry run was made from: the list of objects and the files it attaches. Changes when any of them does."""
    structure_file = Path(structure_file)
    if not structure_file.is_file():
        return "fehlt"
    parts = [sha(structure_file)]
    try:
        refs = sorted(set(_file_refs(backend.bridge.read_json(structure_file))))
    except Exception:  # noqa: BLE001
        refs = []
    for rel in refs:
        path = structure_file.parent / rel
        parts.append(f"{rel}={sha(path) if path.is_file() else 'fehlt'}")
    return "|".join(parts)


def dry_run_current(ws: Workspace, name: str, state: State) -> bool:
    """True when the last successful dry run was made from the list as it is now and on the project's instance."""
    build = state.data.get("build") or {}
    now = plan_sha(ws.project_dir(name) / "structure.json")
    return (now != "fehlt" and build.get("dryrun_sha") == now
            and build.get("dryrun_instance") == _instance_key(ws.load(name)["instance"]))


def _own_target(ws: Workspace, name: str, prj: dict) -> None:
    """The app creates only in the project's own space and project, from the project's own structure.json."""
    expected = ws.project_dir(name) / "structure.json"
    if Path(prj["structure"]).resolve() != expected.resolve():
        raise NotAllowed("In project.yaml steht eine andere Datei als structure.json des Projekts. Die App legt nur aus "
                         f"{expected.name} im Projektordner an; bitte den Eintrag „structure“ entfernen.")
    if not expected.is_file():
        return                      # the bridge says that the list is missing
    cfg = prj["cfg"]
    own = f"/{cfg['space']}/{cfg['project']}".upper()
    try:
        structure = backend.bridge.read_json(expected)
        target = f"/{structure['space']}/{structure['project']['code']}".upper()
        elsewhere = sorted({o["_project"] for o in backend.bridge._resolve(structure) if o["_project"] != own})
    except Exception:  # noqa: BLE001 - not our format: the bridge's own check names what is wrong
        return
    if target != own:
        raise NotAllowed(f"Die Objektliste nennt {target} als Ziel, das Projekt gehört aber nach {own}. Die App legt nur "
                         "im eigenen Projekt an.")
    if elsewhere:
        raise NotAllowed(f"Die Objektliste will Objekte außerhalb des eigenen Projekts anlegen ({', '.join(elsewhere)}). "
                         "Die App legt nur im eigenen Projekt an; fehlt etwas im Inventar, trägt es der Fachbereich dort ein.")


def _session_is_gone(failure: str, session: Session) -> bool:
    """Ask the server, not the words: a failure text starts with everything the bridge printed, which may contain
    any word (an object called MESS_SESSION_03). Only when the server cannot be asked, the last line of the text,
    the exception line, is read."""
    try:
        return not _whoami(session.call)        # answered without a user: the session is gone
    except Exception:  # noqa: BLE001 - cannot be asked: undecided
        pass
    lines = [ln for ln in failure.splitlines() if ln.strip()]
    return bool(lines and EXPIRED.search(lines[-1]))


def run(ws: Workspace, name: str, action: str, session: Session, state: State, confirmed: bool = False) -> tuple[int, str]:
    """lesen | pruefen | trockenlauf | anlegen. Same files as tools/bruecke.py. Returns (exit code, output).

    anlegen runs only when all of this holds: the session is on the project's instance; the target is the
    project's own space and project; checkpoint E is approved and not stale; the list of objects and its attached
    files are the ones the last dry run was made from; and the person confirmed. It creates what is missing and
    refuses while the check reports gaps (exit code 2).

    Raises NotAllowed (the app refuses), SessionExpired (sign in again) or backend.ToolError (the action failed;
    the text is safe to show).
    """
    if action not in ACTIONS:
        raise ValueError(action)
    pdir = ws.project_dir(name)
    if Path(state.pdir).resolve() != pdir.resolve():
        raise ValueError("state belongs to another project")
    prj = ws.load(name)
    if not (_complete(prj["instance"]) and _complete(session.instance)):
        raise NotAllowed("Die Adresse der Instanz ist unvollständig (erwartet wird https://…).")
    if _address(prj["instance"]) != _address(session.instance):
        raise NotAllowed(f"Sie sind an {session.instance} angemeldet, das Projekt gehört zur Instanz {prj['instance']}.")
    build = state.data.setdefault("build", {})
    if action in ("trockenlauf", "anlegen"):
        _own_target(ws, name, prj)
    if action == "anlegen":
        if state.gate("E") != "freigegeben":
            raise NotAllowed("Anlegen ist erst nach freigegebenem Prüfpunkt E möglich.")
        if not dry_run_current(ws, name, state):
            raise NotAllowed("Die Objektliste, eine angehängte Datei oder die Instanz wurde seit dem Trockenlauf geändert. "
                             "Bitte den Trockenlauf wiederholen und Prüfpunkt E neu freigeben.")
        approved = (state.data["gates"].get("E") or {}).get("plan")
        if approved is not None and approved != f"{build.get('dryrun_sha')}@{build.get('dryrun_instance')}":
            raise NotAllowed("Prüfpunkt E wurde für einen anderen Trockenlauf freigegeben. Bitte den aktuellen Trockenlauf "
                             "prüfen und neu freigeben.")
        if not confirmed:
            raise NotAllowed("Das Anlegen wurde nicht bestätigt.")
    before = plan_sha(pdir / "structure.json") if action == "trockenlauf" else None
    failed = ""
    try:
        code, text = backend.bridge_run(prj, action, session.call, yes=True)
    except backend.ToolError as e:
        failed = clean(str(e), session) or "ohne Meldung"
    if failed:      # raised outside the except block: the original error, which may carry the token, is not chained
        if _session_is_gone(failed, session):
            raise SessionExpired("Die Anmeldung an openBIS ist abgelaufen. Bitte melden Sie sich erneut an.")
        raise backend.ToolError(failed)
    if action == "trockenlauf":
        after = plan_sha(pdir / "structure.json")
        if code == 0 and after == before and after != "fehlt":
            build["dryrun_sha"], build["dryrun_instance"] = after, _instance_key(session.instance)
        else:       # failed, or the list changed while the dry run ran: nothing counts as seen
            build.pop("dryrun_sha", None)
            build.pop("dryrun_instance", None)
    return code, clean(text, session)
