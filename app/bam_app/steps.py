"""The fixed sequence: eight steps, five checkpoints.

advance() does everything that needs no person and returns why it stopped. The caller answers the stop
(answer_round, decide, choose_precedent, sent, a session, a confirmation) and calls advance() again.
Every step function returns None when its step is done, else the Stop.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import backend, openbis, sizing, standard, tasks, validators
from . import profile as profiles
from .catalog import SPECS
from .providers.base import Provider
from .state import GATES, State, is_approval, sha
from .workspace import Workspace

VIEW = {"A": "prd", "B": "struktur", "C": "antrag", "E": "trockenlauf"}
REDO = {"A": "prd", "B": "struktur", "C": "abgleich", "E": "objektliste"}   # task that takes a change request
GATE_STEP = {"A": 2, "B": 4, "C": 6, "D": 6, "E": 8}
# what the result of a step was made from; when one of these files changes later, the step is done again
SOURCES = {4: ("prd.md", "ablauf.md"), 5: ("design.json",), 6: ("design.json", "gap-report.md"), 8: ("design.json", "prd.md")}
PRD_CHANGED = ("Die Anforderungen (in/prd.md, in/ablauf.md, in/requirements.json) wurden nach der letzten Freigabe geändert. "
               "Passen Sie die Struktur an den neuen Stand an und ändern Sie nur, was dafür nötig ist.")
ISSUES = "https://github.com/BAMresearch/bam-masterdata/issues/"
FIRST_ROUND = {"fertig": False, "schritt": "Ablauf in eigenen Worten", "verstanden": "", "fragen": [{
    "id": "ablauf",
    "frage": "Beschreiben Sie Ihren Ablauf in Stichpunkten: Welche Schritte gibt es, in welcher Reihenfolge, "
             "und worum dreht er sich (Probe, Charge, Bauteil …)?"}]}


class NotReady(RuntimeError):
    """The answer cannot be accepted yet; the message says what has to happen first."""


@dataclass
class Stop:
    kind: str                    # fragen | freigabe | vorprojekt | openbis | senden | admin | fehler | fertig
    text: str = ""
    gate: str | None = None
    page: Path | None = None
    data: dict = field(default_factory=dict)


@dataclass
class Flow:
    ctx: tasks.Ctx
    user: str
    session: openbis.Session | None = None
    refresh_standard: Callable[[], standard.Update] | None = None   # None: work with the catalog that is there
    confirm_apply: bool = False
    notes: list[str] = field(default_factory=list)      # for the person since the last stop; the caller shows and clears them
    relogin: str = ""                                   # the action for which a new sign-in was just asked


def _done(s: State, n: int) -> bool:
    return s.data["steps"].get(str(n), {}).get("state") in ("done", "skipped")


def _read(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))     # like the validators: a BOM is tolerated


def _newest(pdir: Path, kind: str) -> dict | None:
    found = sorted((pdir / "reports").glob(f"{kind}_*.json"))
    return _read(found[-1]) if found else None


def open_flow(ws: Workspace, name: str, provider: Provider, user: str, session: openbis.Session | None = None,
              refresh_standard: Callable[[], standard.Update] | None = None) -> Flow:
    pdir = ws.project_dir(name)
    s = State.load(pdir) or State.new(pdir)
    division = ws.load(name)["cfg"].get("division", "")
    ctx = tasks.Ctx(ws=ws, name=name, provider=provider, state=s, profile=profiles.for_division(ws, division),
                    rule=profiles.provider_rule(ws, division))
    # where each step stands inside; projects taken over from variant 2 start from what is already done
    s.data.setdefault("interview", {"round": 0, "pending": False, "done": _done(s, 2)})
    s.data.setdefault("design", {"done": _done(s, 4)})
    s.data.setdefault("request", {"built": _done(s, 6)})
    s.data.setdefault("build", {"structure": (pdir / "structure.json").is_file(), "dryrun": False})
    made = s.data.setdefault("made_from", {})        # see steps.SOURCES
    for step, sources in SOURCES.items():     # done without a record (taken over from variant 2): followed from now on
        done = s.data["steps"].get(str(step), {}).get("state") == "done" or (step == 8 and s.data["build"]["structure"])
        if done and str(step) not in made:
            made[str(step)] = {rel: sha(pdir / rel) for rel in sources if (pdir / rel).is_file()}
    s.data["provider"] = {"id": provider.id}
    return Flow(ctx=ctx, user=user, session=session, refresh_standard=refresh_standard)


def _division(f: Flow) -> str:
    return f.ctx.ws.load(f.ctx.name)["cfg"].get("division", "")


def _task(f: Flow, task_id: str, **kw) -> Stop | None:
    res = tasks.run_task(f.ctx, SPECS[task_id], **kw)
    f.notes += res.notes
    if res.ok:
        return None
    return Stop("fehler", "\n".join(res.errors),
                data={"task": task_id, "provider_error": res.provider_error.value if res.provider_error else None,
                      "setup_problem": res.setup_problem})


def _page(f: Flow, gate: str, text: str) -> Stop:
    try:
        page = backend.render_review(f.ctx.ws.root, f.ctx.name, VIEW[gate])
    except backend.ToolError as e:
        return Stop("fehler", str(e))
    return Stop("freigabe", text, gate=gate, page=page)


def _need_session(f: Flow, action: str, text: str) -> Stop:
    return Stop("openbis", text, data={"action": action, "instance": f.ctx.ws.load(f.ctx.name)["instance"]})


def _openbis(f: Flow, action: str, confirmed: bool = False) -> tuple[int, str] | Stop:
    try:
        res = openbis.run(f.ctx.ws, f.ctx.name, action, f.session, f.ctx.state, confirmed=confirmed)
        f.relogin = ""
        return res
    except openbis.NotAllowed as e:
        return Stop("fehler", str(e))
    except openbis.SessionExpired as e:
        f.session.close()
        f.session = None
        if f.relogin == action:          # a new sign-in did not help: do not ask again and again
            f.relogin = ""
            return Stop("fehler", "openBIS nimmt die Anmeldung für diese Aktion auch nach erneutem Anmelden nicht an. "
                                  "Bitte prüfen Sie Ihr Token und wenden Sie sich sonst an das Data-Store-Team.")
        f.relogin = action
        return _need_session(f, action, str(e))
    except backend.ToolError as e:      # openbis.run has struck the token out of this text
        return Stop("fehler", f"openBIS hat die Aktion nicht ausgeführt. VPN an? Instanz richtig?\n{e}")
    except Exception as e:  # noqa: BLE001 - anything else: only its kind, the text is not ours to show
        return Stop("fehler", f"openBIS ist nicht erreichbar oder hat den Aufruf abgelehnt ({type(e).__name__}). "
                              "VPN an? Instanz richtig?")


# --------------------------------------------------------------------------------------------
# standard: always fresh


def _write_ref(pdir: Path, value: str) -> None:
    path = pdir / "project.yaml"
    text, line = path.read_text(encoding="utf-8"), f"bam_masterdata: {value}"
    new, n = re.subn(r"(?m)^bam_masterdata:.*$", line, text)
    path.write_text(new if n else text.rstrip("\n") + "\n" + line + "\n", encoding="utf-8")


def _standard(f: Flow, force: bool = False) -> Stop | None:
    if f.refresh_standard is None:
        return None
    s, p = f.ctx.state, f.ctx.pdir
    last = s.data.get("standard") or {}
    if not force and last.get("checked_at") and standard.age(last["checked_at"]) < standard.MAX_AGE_CHECK:
        return None
    if not force and last.get("tried_at") and standard.age(last["tried_at"]) < standard.RETRY_AFTER:
        return None                                   # the last attempt just failed: do not hold up every step again
    up = f.refresh_standard()
    catalog = f.ctx.ws.root / "generated" / "catalog.json"
    if not up.fresh:
        s.data["standard"] = {**last, "tried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "problem": up.reason}
        if up.rebuilt:        # no connection, but the catalog was built from the copy that is there: say which state
            s.log(f"Katalog aus der vorhandenen Kopie von bam-masterdata gebaut (Stand {up.sha[:7]} vom {up.date}), "
                  "nicht frisch von GitHub geprüft")
            _write_ref(p, f"{up.ref}@{up.sha[:7]} (nicht frisch geprüft)")
        if not catalog.is_file():
            return Stop("fehler", f"Der Standard (bam-masterdata) liegt noch nicht vor. {up.reason}",
                        data={"standard": up.kind, "detail": up.detail})
        msg = f"Standard nicht aktualisiert: {up.reason} Es gilt der Stand vom {(last.get('checked_at') or 'unbekannt')[:10]}."
        if not s.data["log"] or s.data["log"][-1]["text"] != msg:
            s.log(msg)
        return None
    new_index, index_file = standard.index(_read(catalog)), p / "standard_index.json"
    if index_file.is_file() and last.get("sha") != up.sha:
        hit = standard.touches(standard.diff(_read(index_file), new_index), p)
        if hit["now_in_standard"] or hit["used_changed"]:
            s.data["steps"].pop("5", None)
            s.data["notes"]["standard"] = hit
            s.log("Der Standard hat sich geändert und berührt das Projekt, der Abgleich läuft neu"
                  + (": inzwischen im Standard: " + ", ".join(hit["now_in_standard"]) if hit["now_in_standard"] else ""))
        else:
            s.log(f"Standard aktualisiert auf {up.ref}@{up.sha[:7]}, ohne Auswirkungen auf das Projekt")
    index_file.write_text(json.dumps(new_index, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    s.data["standard"] = {"ref": up.ref, "sha": up.sha, "date": up.date, "checked_at": up.checked_at}
    _write_ref(p, f"{up.ref}@{up.sha[:7]}")
    return None


def _reopen_stale(f: Flow) -> None:
    """An approved file changed: the approval no longer counts and its step is open again."""
    s = f.ctx.state
    for gate in GATES:
        if s.gate(gate) == "veraltet":
            s.log(f"Freigabe {gate} gilt nicht mehr: {', '.join(s.stale_files(gate))} geändert")
            del s.data["gates"][gate]
            s.data["steps"].pop(str(GATE_STEP[gate]), None)
            if gate == "E":
                s.data["build"]["dryrun"] = False


def _made(f: Flow, step: int) -> None:
    """Remember what the result of a step was made from."""
    p = f.ctx.pdir
    f.ctx.state.data["made_from"][str(step)] = {rel: sha(p / rel) for rel in SOURCES[step] if (p / rel).is_file()}


def _follow_sources(f: Flow) -> None:
    """A step whose sources changed since its result was made is done again, with its checkpoints.

    This is what carries a change down the chain: a new PRD gives new requirements and a revised structure, a
    changed structure gives a new comparison, a new request and a new list of objects. Without it, a re-approved
    checkpoint would let the later steps go on with results made from the old state.
    """
    s, p = f.ctx.state, f.ctx.pdir
    made = s.data["made_from"]
    for step in (4, 5, 6, 8):
        was = made.get(str(step))
        if not was:
            continue
        changed = [rel for rel, h in was.items() if not (p / rel).is_file() or sha(p / rel) != h]
        if not changed:
            continue
        del made[str(step)]
        s.log(f"Schritt {step} wird wiederholt: {', '.join(changed)} geändert")
        s.data["steps"].pop(str(step), None)
        if step == 4:
            (p / "requirements.json").unlink(missing_ok=True)      # derived from the PRD, never approved by a person
            size = s.data.pop("size", None)
            if size and size.get("set_by") == "person":
                s.log("Die von Hand gesetzte Projektgröße wird neu gezählt; bei Bedarf bitte erneut verschieben")
            s.data["design"] = {"done": False, "revise": (p / "design.json").is_file()}
            s.data["gates"].pop("B", None)
        elif step == 6:
            s.data["request"] = {"built": False}
            s.data["steps"].pop("7", None)
            for gate in ("C", "D"):
                s.data["gates"].pop(gate, None)
        elif step == 8:
            s.data["build"] = {"structure": False, "dryrun": False}
            s.data["gates"].pop("E", None)


# --------------------------------------------------------------------------------------------
# the eight steps


def _s1(f: Flow) -> Stop | None:
    stop = _standard(f)
    if stop:
        return stop
    s = f.ctx.state
    if not _done(s, 1):
        if not (f.ctx.ws.root / "generated" / "catalog.json").is_file():
            return Stop("fehler", "Im Arbeitsordner fehlt der Katalog des Standards (generated/catalog.json).")
        st = s.data.get("standard") or {}
        s.step_done(1, f"Standard {st['ref']}@{st['sha'][:7]} vom {st['date']}" if st.get("sha") else "Katalog vorhanden")
    return None


def _s2(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 2):
        return None
    if s.gate("A") == "freigegeben":
        s.step_done(2, "prd.md")
        return None
    iv = s.data["interview"]
    if iv["done"]:
        return _page(f, "A", "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?")
    if iv["pending"]:
        return Stop("fragen", data=_read(p / "runde.json"))
    if iv["round"] == 0:
        (p / "runde.json").write_text(json.dumps(FIRST_ROUND, ensure_ascii=False), encoding="utf-8")
        iv.update(round=1, pending=True)
        return Stop("fragen", data=FIRST_ROUND)
    stop = _task(f, "interview_runde")
    if stop:
        return stop
    runde = _read(p / "runde.json")
    if not runde["fertig"]:
        iv.update(round=iv["round"] + 1, pending=True)
        return Stop("fragen", runde.get("verstanden", ""), data=runde)
    stop = _task(f, "prd")
    if stop:
        return stop
    iv["done"] = True
    return _page(f, "A", "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?")


def _inventory_ok(prj: dict) -> bool:
    """The export exists, is at most seven days old and covers the projects named in project.yaml."""
    if not prj["inventory"].is_file():
        return False
    inv = _read(prj["inventory"])
    try:
        collected = datetime.fromisoformat(inv["collected"])
    except (KeyError, ValueError):
        return False
    fresh = datetime.now(timezone.utc) - collected < timedelta(days=7)
    return fresh and {p.upper() for p in inv.get("read_projects", [])} == set(prj["read_projects"])


def _s3(f: Flow) -> Stop | None:
    s = f.ctx.state
    if _done(s, 3):
        return None
    prj = f.ctx.ws.load(f.ctx.name)
    if not _inventory_ok(prj):
        if f.session is None:
            return _need_session(f, "lesen", "Bitte melden Sie sich an openBIS an, damit die App den Stand der Instanz lesen kann. "
                                             "Gelesen werden nur Typen und die Projekte aus den Einstellungen, keine Messdaten.")
        res = _openbis(f, "lesen")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
    stop = _task(f, "inventar_auswertung")
    if stop:
        return stop
    s.step_done(3, prj["inventory"].name)
    return None


def _s4(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 4):
        return None
    if s.gate("B") == "freigegeben":
        s.step_done(4, f"Variante {s.data['gates']['B'].get('variant') or _read(p / 'design.json').get('variant', '')}")
        return None
    question = "Bitte prüfen Sie die Struktur: Würde jemand im Labor die Serientabelle so lesen wollen?"
    if s.data["design"]["done"]:
        return _page(f, "B", question)
    if not (p / "requirements.json").is_file():
        stop = _task(f, "anforderungen")
        if stop:
            return stop
    if not s.data.get("size"):
        s.data["size"] = sizing.measure(_read(p / "requirements.json"))
    if s.data.get("precedent") is None:
        found = profiles.precedents(f.ctx.ws, _division(f), f.ctx.profile, exclude=f.ctx.name)
        if found:
            return Stop("vorprojekt", "Im Fachbereich gibt es Projekte mit freigegebener Struktur. Möchten Sie eine davon "
                                      "übernehmen, anpassen oder neu entwerfen?", data={"precedents": found})
        s.data["precedent"] = {"project": None, "mode": "new", "note": ""}
    pre, extra = s.data["precedent"], {}
    if pre["project"] and pre["mode"] in ("adopt", "adapt"):
        extra["vorprojekt/design.json"] = f.ctx.ws.project_dir(pre["project"]) / "design.json"
        extra["vorprojekt/hinweis.md"] = f"Vorprojekt: {pre['project']}. " + (
            "Die Struktur unverändert auf den neuen Ablauf übertragen." if pre["mode"] == "adopt" else f"Anpassen: {pre['note']}")
    revise = bool(s.data["design"].get("revise")) and (p / "design.json").is_file()
    stop = _task(f, "struktur", extra=extra, revision=PRD_CHANGED if revise else None)   # revise what is there
    if stop:
        return stop
    s.data["design"] = {"done": True}
    _made(f, 4)
    return _page(f, "B", question)


def _s5(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 5):
        return None
    report = p / "gap-report.md"
    before = report.read_text(encoding="utf-8") if report.is_file() else None
    stop = _task(f, "abgleich", extra={"bausteine.json": profiles.building_blocks(f.ctx.ws, _division(f), exclude=f.ctx.name)})
    if stop:
        return stop
    _made(f, 5)
    text = report.read_text(encoding="utf-8")
    if before is not None and text != before:      # a repeated run with another result: the request is built again
        s.data["request"] = {"built": False}
        s.data["made_from"].pop("6", None)
        for key, group in ((("6", "7"), "steps"), (("C", "D"), "gates")):
            for k in key:
                s.data[group].pop(k, None)
    s.step_done(5, ", ".join(f"{k} {v}" for k, v in validators.gap_classes(text).items() if v))
    if not validators.needs_request(text):
        for gate in ("C", "D"):
            s.skip_gate(gate, "nichts zu beantragen")
        for n in (6, 7):
            s.step_done(n, "nichts zu beantragen", skipped=True)
        s.data["made_from"].pop("6", None)          # there is no request any more that could follow its sources
    return None


def _s6(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 6):
        return None
    if not s.data["request"]["built"]:
        stop = _task(f, "datenmodell")
        if stop:
            return stop
        problems = validators.declarative_folder(p / "datamodel")     # these files get loaded: nothing unchecked among them
        if problems:
            return Stop("fehler", "Im Ordner datamodel liegt etwas, das die App nicht laden darf:\n" + "\n".join(problems))
        spec, err = backend.export_spec(p / "datamodel")
        if spec is None:
            return Stop("fehler", f"Die neuen Klassen lassen sich nicht laden: {err}")
        backend.bridge.write_json(p / "spec.json", spec)
        try:
            backend.build_request(f.ctx.ws.root, f.ctx.name)
        except backend.ToolError as e:
            return Stop("fehler", str(e))
        stop = _task(f, "antragstexte")
        if stop:
            return stop
        s.data["request"]["built"] = True
        _made(f, 6)
    if s.gate("C") != "freigegeben":
        return _page(f, "C", "Bitte prüfen Sie den Antrag: Ist jedes neue Element wirklich neu, oder reicht ein vorhandenes?")
    if s.gate("D") != "freigegeben":
        return Stop("senden", "Bitte senden Sie den Antrag selbst: Issue bei bam-masterdata anlegen, dann die Mail an "
                              "datastore@bam.de. Tragen Sie danach den Link des Issues ein.",
                    gate="D", page=p / "review" / "antrag.html",
                    data={"issue": str(p / "request" / "issue.md"), "mail": str(p / "request" / "mail.txt"),
                          "url": ISSUES + "new"})
    s.step_done(6, s.data["gates"]["D"].get("note") or "gesendet")
    return None


def _s7(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 7):
        return None
    if f.session is None:
        return _need_session(f, "pruefen", "Bitte melden Sie sich an openBIS an. Die App prüft, ob alles Beantragte angelegt ist.")
    res = _openbis(f, "pruefen")
    if isinstance(res, Stop):
        return res
    if res[0] == 0:
        s.step_done(7, "bereit")
        return None
    admin = [m for m in (_newest(p, "check") or {"missing": []})["missing"] if m["who"] == "admin"]
    if not admin:
        s.step_done(7, "nur Geräte oder eigene Angaben fehlen")
        return None
    if s.data.get("delivery") != admin or not (p / "request" / "nachfrage.md").is_file():
        stop = _task(f, "nachfrage")
        if stop:
            return stop
        s.data["delivery"] = admin
    return Stop("admin", "Auf der Instanz fehlt noch etwas, das nur das Data-Store-Team anlegen kann. Eine Nachfrage für "
                         "das Issue liegt bereit.", data={"missing": admin, "followup": str(p / "request" / "nachfrage.md")})


def _rights(f: Flow) -> Stop | None:
    """Before the dry run: may the person create this at all? Skipped when the roles cannot be read."""
    def note(text: str) -> None:
        if text not in f.notes:
            f.notes.append(text)

    role_list = openbis.roles(f.session)
    if role_list is None:
        note("Ihre Rechte auf der Instanz ließen sich nicht vorab prüfen. openBIS prüft sie beim Anlegen selbst.")
        return None
    structure = _read(f.ctx.pdir / "structure.json")
    space = structure["space"].upper()
    project = f"/{space}/{structure['project']['code']}".upper()
    may = openbis.can(role_list, space, project)
    prj = f.ctx.ws.load(f.ctx.name)
    exists = project in (_read(prj["inventory"]).get("projects", []) if prj["inventory"].is_file() else [])
    if not exists and not may["create_project"]:
        return Stop("fehler", f"Sie dürfen im Space {space} kein Projekt anlegen. Das können dort nur Data Store Steward "
                              "oder Fachbereichsleitung. Im eigenen Home Space dürfen Sie es selbst.", data={"rights": may})
    if not may["create_objects"]:
        return Stop("fehler", f"Sie haben in {project} kein Schreibrecht. Bitte wenden Sie sich an Ihren Data Store Steward.",
                    data={"rights": may})
    if may["only_by_instance_role"]:
        note("Auf dieser Instanz dürfen Sie das nur, weil Sie dort eine Rolle für die ganze Instanz haben (Test-Instanz). "
             "Auf der Haupt-Instanz des Data Store gelten nur die Rechte in Ihrem eigenen Space.")
    return None


def _s8(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 8):
        return None
    b = s.data["build"]
    if not b["structure"]:
        stop = _task(f, "objektliste")
        if stop:
            return stop
        b.update(structure=True, dryrun=False)
        _made(f, 8)
    if b["structure"] and not (p / "structure.json").is_file():
        b.update(structure=False, dryrun=False)  # the list is gone: it is written again
        s.data["gates"].pop("E", None)
        return _s8(f)
    if b["dryrun"] and not openbis.dry_run_current(f.ctx.ws, f.ctx.name, s):
        b["dryrun"] = False                      # list, attached file or instance changed: the person must see the new plan
        s.data["gates"].pop("E", None)
    if not b["dryrun"]:
        if f.session is None:
            return _need_session(f, "trockenlauf", "Bitte melden Sie sich an openBIS an. Der Trockenlauf zeigt, was angelegt würde, und ändert nichts.")
        stop = _rights(f)
        if stop:
            return stop
        res = _openbis(f, "trockenlauf")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
        b["dryrun"] = True
    if s.gate("E") != "freigegeben":
        return _page(f, "E", "Bitte prüfen Sie den Trockenlauf: richtige Instanz, richtiger Space, genau das Erwartete?")
    if f.session is None:
        return _need_session(f, "anlegen", "Bitte melden Sie sich an openBIS an, um die Struktur anzulegen.")
    stop = _rights(f)                            # again: the person may have signed in anew, as someone else
    if stop:
        return stop
    if not f.confirm_apply:
        plan, prj = _newest(p, "dryrun") or {"created": []}, f.ctx.ws.load(f.ctx.name)
        where = f"/{prj['cfg']['space']}/{prj['cfg']['project']}".upper()
        return Stop("openbis", f"{len(plan['created'])} Einträge auf {prj['instance']} in {where} anlegen? Angelegt wird "
                               "nur, was fehlt; nichts wird geändert oder gelöscht.",
                    data={"action": "anlegen", "confirm": True, "instance": prj["instance"], "space": prj["cfg"]["space"],
                          "project": where, "count": len(plan["created"])})
    f.confirm_apply = False
    res = _openbis(f, "anlegen", confirmed=True)
    if isinstance(res, Stop):
        return res
    if res[0] != 0:
        return Stop("fehler", res[1])
    s.step_done(8, "angelegt")
    return None


def advance(f: Flow) -> Stop:
    _reopen_stale(f)
    _follow_sources(f)
    stop = None
    for step in (_s1, _s2, _s3, _s4, _s5, _s6, _s7, _s8):
        stop = step(f)
        if stop is not None:
            break
    f.ctx.state.save()
    return stop or Stop("fertig", "Alle Schritte sind erledigt. Die Struktur steht auf der Instanz.")


# --------------------------------------------------------------------------------------------
# answers to a stop


def _cell(text: str) -> str:
    return " ".join((text or "").split()).replace("|", "/")


def answer_round(f: Flow, answers: dict[str, str]) -> None:
    """Append the round to interview.md. The app keeps the record, not the AI provider."""
    s, p = f.ctx.state, f.ctx.pdir
    iv, runde = s.data["interview"], _read(p / "runde.json")
    lines = ["", f"## Runde {iv['round']}: {runde.get('schritt', '')} ({date.today().isoformat()})", "",
             "| Frage | Antwort | Quelle |", "|---|---|---|"]
    for q in runde["fragen"]:
        a = _cell(answers.get(q["id"], ""))
        lines.append(f"| {_cell(q['frage'])} | {a or 'offen'} | {'Person' if a else '–'} |")
    lines += ["", f"**Verstanden:** {runde.get('verstanden', '')}", ""]
    with open(p / "interview.md", "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    iv["pending"] = False
    s.save()


def choose_precedent(f: Flow, project: str | None, mode: str, note: str = "") -> None:
    """mode: adopt (take the structure over), adapt (take it over with changes, note says which), new."""
    if mode not in ("adopt", "adapt", "new") or (mode != "new" and not project):
        raise ValueError(mode)
    s = f.ctx.state
    if mode == "new":
        offered = profiles.precedents(f.ctx.ws, _division(f), f.ctx.profile, exclude=f.ctx.name)
        if offered:
            s.deviate("vorprojekt", offered[0]["project"], "neu entwerfen", note or "ohne Angabe")
        project = None
    s.data["precedent"] = {"project": project, "mode": mode, "note": note}
    s.save()


def decide(f: Flow, gate: str, text: str) -> Stop | None:
    """Answer to a checkpoint. An approval is recorded; anything else is a change request and goes back to the AI.

    Returns a Stop only when the revision failed.
    """
    s, p = f.ctx.state, f.ctx.pdir
    wanted = re.search(r"\((?:Variante|variant)\s+([A-Za-z0-9]+)\)", text or "")
    if is_approval(gate, text):
        if gate == "B" and wanted and wanted.group(1) != _read(p / "design.json").get("variant"):
            text = f"Bitte Variante {wanted.group(1)} ausarbeiten."   # approved a variant that is not worked out yet
        else:
            if gate == "E" and not (_newest(p, "check") or {}).get("ready"):
                raise NotReady("Der Trockenlauf meldet noch Lücken. Eine Freigabe ist erst möglich, wenn nichts mehr fehlt.")
            s.approve(gate, by=f.user, text=text, variant=wanted.group(1) if wanted else None)
            s.log(f"◆ {gate}: {text.strip()}")
            s.save()
            return None
    extra = {"bausteine.json": profiles.building_blocks(f.ctx.ws, _division(f), exclude=f.ctx.name)} if gate == "C" else None
    stop = _task(f, REDO[gate], feedback=text, extra=extra)
    if stop:
        return stop
    if gate == "C":
        s.data["request"] = {"built": False}
    if gate == "E":
        s.data["build"]["dryrun"] = False
    s.log(f"◆ {gate}: Änderung verlangt, {REDO[gate]} überarbeitet")
    s.save()
    return None


def sent(f: Flow, link: str) -> None:
    """Checkpoint D: the person has sent the request and gives the link of the issue."""
    s, p = f.ctx.state, f.ctx.pdir
    link = (link or "").strip()
    if not link.startswith(ISSUES) or not link[len(ISSUES):].strip("/").isdigit():
        raise ValueError(f"Das ist kein Link auf ein Issue bei bam-masterdata (erwartet: {ISSUES}<Nummer>).")
    if s.gate("C") != "freigegeben":
        raise NotReady("Prüfpunkt C ist noch nicht freigegeben.")
    if f.refresh_standard is not None:
        stop = _standard(f, force=True)
        st = s.data.get("standard") or {}
        if stop or not st.get("checked_at") or standard.age(st["checked_at"]) > standard.MAX_AGE_SEND:
            raise NotReady("Vor dem Senden muss der Standard frisch von GitHub geprüft sein (höchstens 24 Stunden alt), "
                           "damit Sie nichts beantragen, das es inzwischen gibt. "
                           + (st.get("problem") or "Bitte Verbindung prüfen und erneut versuchen."))
        if not _done(s, 5):
            s.save()
            raise NotReady("Der Standard hat sich inzwischen geändert und berührt Ihren Antrag. Der Abgleich läuft neu; "
                           "bitte prüfen Sie danach erneut.")
    mail = p / "request" / "mail.txt"
    mail.write_text(mail.read_text(encoding="utf-8").replace("<Issue-Link>", link), encoding="utf-8")
    s.approve("D", by=f.user, text="D freigegeben", note=f"gesendet: {link}")
    s.log(f"◆ D: Antrag gesendet, {link}")
    s.save()
