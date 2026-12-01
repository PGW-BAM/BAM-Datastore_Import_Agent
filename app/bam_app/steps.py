"""The fixed sequence: eight steps, five checkpoints.

advance() does everything that needs no person and returns why it stopped. The caller answers the stop
(answer_round, decide, choose_precedent, sent, a session, a confirmation) and calls advance() again.
Every step function returns None when its step is done, else the Stop.

Three rules hold for every answer:
- A checkpoint can only be decided for what the person was shown: the page of a checkpoint records the state of its
  files (state key "shown"), and decide() refuses when there is no such record or the files changed since.
- The confirmation before creating counts for the very next advance() only.
- advance() never raises for a broken file or a failing tool: it returns a "fehler" stop that says what it is, and
  the state is saved in every case, so the flow goes on after the repair.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import backend, inventar, openbis, settings, sizing, standard, tasks, tiers, validators
from . import profile as profiles
from .catalog import SPECS
from .providers.base import Provider
from .state import GATE_FILES, GATES, NothingToApprove, State, is_approval, sha
from .workspace import Workspace, code_problems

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
# After this many rounds the interview ends without asking the AI again; what is still open goes into the PRD as open.
# (First real start, 2026-11-27: the AI never said "fertig" and began again with step 01 after 28 rounds.)
MAX_ROUNDS = 30
OVERVIEW = "interview_stand.md"      # written by the app before each round: which topics were asked how often
ROUND_HEADING = re.compile(r"^## Runde (\d+): (.*?)(?: \((\d{4}-\d{2}-\d{2})\))?\s*$")


class NotReady(RuntimeError):
    """The answer cannot be accepted yet; the message says what has to happen first."""


class Unreadable(NotReady):
    """A file of the project that the flow needs cannot be read. The message names it."""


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
    confirm_apply: str | bool = False                   # the token of the plan from the confirmation stop; True is never enough
    notes: list[str] = field(default_factory=list)      # for the person since the last stop; the caller shows and clears them
    relogin: str = ""                                   # the action for which a new sign-in was just asked


def _done(s: State, n: int) -> bool:
    return s.data["steps"].get(str(n), {}).get("state") in ("done", "skipped")


def _read(path: Path):
    """A JSON file of the project (a BOM is tolerated, like in the validators). Raises Unreadable with a German text."""
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise Unreadable(f"Die Datei {path.name} lässt sich nicht lesen ({e.strerror or type(e).__name__}).") from None
    except ValueError as e:
        raise Unreadable(f"Die Datei {path.name} ist kein gültiges JSON ({e}).") from None


def _newest(pdir: Path, kind: str) -> dict | None:
    found = sorted((pdir / "reports").glob(f"{kind}_*.json"))
    return _read(found[-1]) if found else None


def open_flow(ws: Workspace, name: str, provider: Provider, user: str, session: openbis.Session | None = None,
              refresh_standard: Callable[[], standard.Update] | None = None, model_choice: str | None = None) -> Flow:
    pdir = ws.project_dir(name)
    s = State.load(pdir) or State.new(pdir)
    division = ws.load(name)["cfg"].get("division", "")
    ctx = tasks.Ctx(ws=ws, name=name, provider=provider, state=s, profile=profiles.for_division(ws, division),
                    rule=profiles.provider_rule(ws, division),
                    model_choice=model_choice or settings.load().get("model_choice") or tiers.BY_TASK)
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
    shown = s.data.get("shown")
    if not isinstance(shown, dict) or shown.get("_dir") != str(pdir.resolve()):
        s.data["shown"] = {"_dir": str(pdir.resolve())}      # a copied project folder carries no record of this one
        s.data.pop("asked", None)
    s.data["provider"] = {"id": provider.id}
    return Flow(ctx=ctx, user=user, session=session, refresh_standard=refresh_standard)


def _division(f: Flow) -> str:
    return f.ctx.ws.load(f.ctx.name)["cfg"].get("division", "")


def _task(f: Flow, task_id: str, **kw) -> Stop | None:
    res = tasks.run_task(f.ctx, SPECS[task_id], **kw)
    f.notes += res.notes
    if res.runs > 0 and f.ctx.provider.id != "fake" and (res.cost > 0 or res.cost_unknown):   # the replay provider has no costs
        f.notes.append(f"Kosten dieser Aufgabe ({task_id}): {res.cost:.2f} USD"
                       + (" (unvollständig: für mindestens einen Lauf ist der Preis unbekannt)" if res.cost_unknown else "")
                       + (" (zum Teil laut Anbieter)" if res.cost_by_provider else ""))
    if res.ok:
        return None
    return Stop("fehler", "\n".join(res.errors),
                data={"task": task_id, "provider_error": res.provider_error.value if res.provider_error else None,
                      "setup_problem": res.setup_problem})


def _seen(f: Flow, gate: str) -> dict:
    """The state of what a checkpoint is about: its files, and for E also the plan of the dry run."""
    p = f.ctx.pdir
    seen = {rel: (sha(p / rel) if (p / rel).is_file() else None) for rel in GATE_FILES[gate]}
    if gate == "E":
        build = f.ctx.state.data["build"]
        seen["plan"] = f"{build.get('dryrun_sha')}@{build.get('dryrun_instance')}"
    return seen


def _page(f: Flow, gate: str, text: str) -> Stop:
    try:
        page = backend.render_review(f.ctx.ws.root, f.ctx.name, VIEW[gate])
    except backend.ToolError as e:
        return Stop("fehler", str(e))
    record = _seen(f, gate)
    shown = f.ctx.state.data.setdefault("shown", {})
    shown["_dir"] = str(f.ctx.pdir.resolve())
    shown[gate] = record                                                # decide() accepts an answer only for this
    return Stop("freigabe", text, gate=gate, page=page, data={"shown": json.loads(json.dumps(record))})


def _unshow(f: Flow, *gates: str) -> None:
    for gate in gates:
        f.ctx.state.data.setdefault("shown", {}).pop(gate, None)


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
        return Stop("fehler", f"Die Aktion „{action}“ ist gescheitert:\n{e}\nBei Verbindungsproblemen: VPN an? Instanz richtig?")
    except (OSError, ValueError, KeyError) as e:      # a file of the project, not the connection
        return Stop("fehler", f"Die Aktion „{action}“ ist an einer Datei des Projekts gescheitert "
                              f"({type(e).__name__}: {openbis.clean(str(e), f.session)}).")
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
    # the clone is shared by all workspaces of the person: when another window moved it, the catalog of this
    # workspace and the code the tools load are from different commits, and the check is due at once
    moved = standard.clone_commit()
    differs = bool(moved) and moved != standard.catalog_commit(f.ctx.ws.root)      # overrides the hourly limit only
    if not force and not differs and last.get("checked_at") and standard.age(last["checked_at"]) < standard.MAX_AGE_CHECK:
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
    old_index = None
    if index_file.is_file():
        try:
            old_index = _read(index_file)
        except Unreadable:
            old_index = None
    if last.get("sha") and last.get("sha") != up.sha and old_index is None:
        # the comparison with the old state cannot be made: to be safe, the comparison is done again
        if _done(s, 5):
            s.data["steps"].pop("5", None)
            s.log("Der Vergleichsstand des Standards fehlte oder war nicht lesbar; der Abgleich läuft zur Sicherheit neu")
    elif old_index is not None and last.get("sha") != up.sha:
        hit = standard.touches(standard.diff(old_index, new_index), p)
        if hit["now_in_standard"] or hit["used_changed"]:
            s.data["steps"].pop("5", None)
            s.data["notes"]["standard"] = hit
            s.log("Der Standard hat sich geändert und berührt das Projekt, der Abgleich läuft neu"
                  + (": inzwischen im Standard: " + ", ".join(hit["now_in_standard"]) if hit["now_in_standard"] else ""))
        else:
            s.log(f"Standard aktualisiert auf {up.ref}@{up.sha[:7]}, ohne Auswirkungen auf das Projekt")
    # in this order: if a write fails, the state still names the old commit or the index is still the old one, and
    # the next check compares again. The other way round a change of the standard could be lost.
    _write_ref(p, f"{up.ref}@{up.sha[:7]}")
    s.data["standard"] = {"ref": up.ref, "sha": up.sha, "date": up.date, "checked_at": up.checked_at}
    index_file.write_text(json.dumps(new_index, ensure_ascii=False, sort_keys=True), encoding="utf-8")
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
        # all resets in memory first, then the file operation, and the record of the step last: a pass that fails in
        # between is repeated whole at the next advance
        s.log(f"Schritt {step} wird wiederholt: {', '.join(changed)} geändert")
        s.data["steps"].pop(str(step), None)
        if step == 4:
            size = s.data.pop("size", None)
            if size and size.get("set_by") == "person":
                s.log("Die von Hand gesetzte Projektgröße wird neu gezählt; bei Bedarf bitte erneut verschieben")
            s.data["design"] = {"done": False, "revise": (p / "design.json").is_file()}
            s.data["gates"].pop("B", None)
            _unshow(f, "B")
            (p / "requirements.json").unlink(missing_ok=True)      # derived from the PRD, never approved by a person
        elif step == 6:
            s.data["request"] = {"built": False}
            s.data["steps"].pop("7", None)
            for gate in ("C", "D"):
                s.data["gates"].pop(gate, None)
            _unshow(f, "C")
        elif step == 8:
            s.data["build"] = {"structure": False, "dryrun": False}
            s.data["gates"].pop("E", None)
            _unshow(f, "E")
        del made[str(step)]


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
    if iv["done"] and not all((p / rel).is_file() for rel in GATE_FILES["A"]):
        iv["done"] = False                           # the PRD or the flow is gone: both are written again from the interview
        _unshow(f, "A")
    if iv["done"]:
        return _page(f, "A", "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?")
    if not (p / "ablauf.md").is_file():              # an input of the tasks of this step: the starter file again
        starter = (backend.REPO / "templates" / "ablauf.md").read_text(encoding="utf-8")
        (p / "ablauf.md").write_text(starter.replace("<name>", f.ctx.name), encoding="utf-8")
    if iv["pending"]:
        try:
            return Stop("fragen", data=_plain_round(_read(p / "runde.json")))
        except Unreadable:                           # the questions are gone: they are asked again, never an error to repair
            if iv["round"] <= 1:
                (p / "runde.json").write_text(json.dumps(FIRST_ROUND, ensure_ascii=False), encoding="utf-8")
                iv.update(round=1, pending=True)
                return Stop("fragen", data=FIRST_ROUND)
            iv.update(round=iv["round"] - 1, pending=False)       # the AI is asked for this round again
    if iv["round"] == 0:
        (p / "runde.json").write_text(json.dumps(FIRST_ROUND, ensure_ascii=False), encoding="utf-8")
        iv.update(round=1, pending=True)
        return Stop("fragen", data=FIRST_ROUND)
    if not iv.get("ready") and iv["round"] >= MAX_ROUNDS:
        iv["ready"] = True
        f.notes.append(f"Das Interview endet nach {MAX_ROUNDS} Runden. Was noch offen ist, steht in den Anforderungen "
                       "unter „Offen“.")
    if not iv.get("ready"):                          # ready: the interview is complete, only the PRD is missing
        write_overview(p, iv["round"])
        stop = _task(f, "interview_runde")
        if stop:
            return stop
        runde = _read(p / "runde.json")
        if not runde.get("fertig"):
            iv.update(round=iv["round"] + 1, pending=True)
            return Stop("fragen", runde.get("verstanden", ""), data=_plain_round(runde))
        iv["ready"] = True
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
    if not openbis.same_instance(inv.get("instance") or "", prj["instance"]):
        return False                 # an export of another instance says nothing about this one
    return fresh and {p.upper() for p in inv.get("read_projects", [])} == set(prj["read_projects"])


def _digest(f: Flow, prj: dict) -> Stop | None:
    """inventar_kurz.md from the export and the catalog. An inventory project that the instance does not have is an
    error here: openBIS answers it with nothing, and the structure would be designed without any device."""
    inv = _read(prj["inventory"])
    cfg = prj["cfg"]
    own = f"/{cfg['space']}/{cfg['project']}".upper()
    gone = [p for p in inventar.missing_projects(inv) if p.upper() != own]
    if gone:
        rows = []
        for p in gone:
            near = inventar.similar_projects(p, inv)
            rows.append(f"- {p}" + (f": gemeint vielleicht {' oder '.join(near)}?" if near else ""))
        return Stop("fehler", "Diese Inventar-Projekte gibt es auf der Instanz nicht:\n" + "\n".join(rows)
                    + f"\nBitte unter inventory_projects in {f.ctx.pdir / 'project.yaml'} korrigieren und dann "
                      "weiterarbeiten (die App liest die Instanz dann neu).")
    catalog = _read(f.ctx.ws.root / "generated" / "catalog.json")
    (f.ctx.pdir / "inventar_kurz.md").write_text(inventar.digest(inv, catalog, own), encoding="utf-8")
    return None


def _s3(f: Flow) -> Stop | None:
    s = f.ctx.state
    if _done(s, 3):
        return None
    prj = f.ctx.ws.load(f.ctx.name)
    if not _inventory_ok(prj):
        problems = code_problems(prj["cfg"])
        if problems:                 # before the sign-in: openBIS would refuse the read anyway
            return Stop("fehler", "Die Einstellungen des Projekts passen nicht zu openBIS:\n" + "\n".join(problems)
                        + f"\nBitte in {f.ctx.pdir / 'project.yaml'} korrigieren und dann weiterarbeiten.")
        if f.session is None:
            return _need_session(f, "lesen", "Bitte melden Sie sich an openBIS an, damit die App den Stand der Instanz lesen kann. "
                                             "Gelesen werden nur Typen und die Projekte aus den Einstellungen, keine Messdaten.")
        res = _openbis(f, "lesen")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
    stop = _digest(f, prj)
    if stop:
        return stop
    stop = _task(f, "inventar_auswertung")
    if stop:
        return stop
    s.step_done(3, prj["inventory"].name)
    return None


def _precedent_extra(f: Flow) -> dict | None:
    """The chosen model project as inputs for the structure task; {} without one; None when it no longer exists.
    The model is only ever an input for the AI: what comes out still goes through checkpoint B."""
    pre = f.ctx.state.data.get("precedent") or {}
    if not pre.get("project") or pre.get("mode") not in ("adopt", "adapt"):
        return {}
    try:
        design = f.ctx.ws.project_dir(pre["project"]) / "design.json"
    except ValueError:
        return None
    if not design.is_file():
        return None
    hint = "Die Struktur unverändert auf den neuen Ablauf übertragen." if pre["mode"] == "adopt" else f"Anpassen: {pre['note']}"
    return {"vorprojekt/design.json": design, "vorprojekt/hinweis.md": f"Vorprojekt: {pre['project']}. {hint}"}


def _s4(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 4):
        return None
    if s.gate("B") == "freigegeben":
        s.step_done(4, f"Variante {s.data['gates']['B'].get('variant') or _read(p / 'design.json').get('variant', '')}")
        return None
    question = "Bitte prüfen Sie die Struktur: Würde jemand im Labor die Serientabelle so lesen wollen?"
    if s.data["design"]["done"] and not (p / "design.json").is_file():
        s.data["design"] = {"done": False}           # the structure is gone: it is designed again
        _unshow(f, "B")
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
    extra = _precedent_extra(f)
    if extra is None:                                # the model project is gone: offer the choice again
        s.data["precedent"] = None
        return _s4(f)
    revise = bool(s.data["design"].get("revise")) and (p / "design.json").is_file()
    stop = _task(f, "struktur", extra=extra, revision=PRD_CHANGED if revise else None)   # revise what is there
    if stop:
        return stop
    _made(f, 4)
    s.data["design"] = {"done": True}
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
    _gap_outcome(f, before)
    return None


def _gap_outcome(f: Flow, before: str | None) -> None:
    """After the comparison was written or revised: record it, and settle whether there is anything to request."""
    s, report = f.ctx.state, f.ctx.pdir / "gap-report.md"
    _made(f, 5)
    text = report.read_text(encoding="utf-8")
    if before is not None and text != before:      # another result than before: the request is built again
        s.data["request"] = {"built": False}
        s.data["made_from"].pop("6", None)
        for key, group in ((("6", "7"), "steps"), (("C", "D"), "gates")):
            for k in key:
                s.data[group].pop(k, None)
        _unshow(f, "C")
    s.step_done(5, ", ".join(f"{k} {v}" for k, v in validators.gap_classes(text).items() if v))
    if not validators.needs_request(text):
        for gate in ("C", "D"):
            s.skip_gate(gate, "nichts zu beantragen")
        for n in (6, 7):
            s.step_done(n, "nichts zu beantragen", skipped=True)
        s.data["made_from"].pop("6", None)          # there is no request any more that could follow its sources


def _s6(f: Flow) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 6):
        return None
    if s.data["request"]["built"] and not all((p / rel).is_file() for rel in ("spec.json", "request/issue.md", "request/mail.txt")):
        s.data["request"] = {"built": False}         # a file of the request is gone: it is built again
        _unshow(f, "C")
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
        _made(f, 6)
        s.data["request"]["built"] = True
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
        own = [str(m.get("what", "")) for m in (_newest(p, "check") or {"missing": []})["missing"]]
        if own:
            f.notes.append("Auf der Instanz fehlt noch etwas, das Sie oder Ihr Fachbereich selbst eintragen (das "
                           "Data-Store-Team ist dafür nicht nötig): " + "; ".join(own[:8]) + (" …" if len(own) > 8 else ""))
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


def _s8(f: Flow, confirmed: str | bool = False) -> Stop | None:
    s, p = f.ctx.state, f.ctx.pdir
    if _done(s, 8):
        return None
    b = s.data["build"]
    if not b["structure"]:
        stop = _task(f, "objektliste")
        if stop:
            return stop
        _made(f, 8)
        b.update(structure=True, dryrun=False)
    if b["structure"] and not (p / "structure.json").is_file():
        b.update(structure=False, dryrun=False)  # the list is gone: it is written again
        s.data["gates"].pop("E", None)
        _unshow(f, "E")
        return _s8(f)
    if b["dryrun"] and (b.get("dryrun_count") is None or not openbis.dry_run_current(f.ctx.ws, f.ctx.name, s)):
        b["dryrun"] = False                      # list, attached file or instance changed: the person must see the new plan
    if not b["dryrun"]:
        _read(p / "structure.json")              # a broken list is named here; the bridge's own text does not say which file
        if f.session is None:
            return _need_session(f, "trockenlauf", "Bitte melden Sie sich an openBIS an. Der Trockenlauf zeigt, was angelegt würde, und ändert nichts.")
        stop = _rights(f)
        if stop:
            return stop
        s.data["gates"].pop("E", None)           # an approval never outlives the dry run it was given for
        _unshow(f, "E")
        res = _openbis(f, "trockenlauf")
        if isinstance(res, Stop):
            return res
        if res[0] != 0:
            return Stop("fehler", res[1])
        report = _newest(p, "dryrun")
        if report is None:
            return Stop("fehler", "Der Trockenlauf hat keinen Bericht hinterlassen (reports/dryrun_*.json).")
        b["dryrun_count"] = len(report["created"])
        s.data.pop("asked", None)
        b["dryrun"] = True
    if s.gate("E") != "freigegeben":
        return _page(f, "E", "Bitte prüfen Sie den Trockenlauf: richtige Instanz, richtiger Space, genau das Erwartete?")
    if f.session is None:
        return _need_session(f, "anlegen", "Bitte melden Sie sich an openBIS an, um die Struktur anzulegen.")
    stop = _rights(f)                            # again: the person may have signed in anew, as someone else
    if stop:
        return stop
    plan = _seen(f, "E")["plan"]
    if not (confirmed == plan and s.data.get("asked") == plan):   # only the answer to a question that was asked for this plan
        prj = f.ctx.ws.load(f.ctx.name)
        where = f"/{prj['cfg']['space']}/{prj['cfg']['project']}".upper()
        s.data["asked"] = plan
        return Stop("openbis", f"{b['dryrun_count']} Einträge auf {prj['instance']} in {where} anlegen? Angelegt wird "
                               "nur, was fehlt; nichts wird geändert oder gelöscht.",
                    data={"action": "anlegen", "confirm": True, "instance": prj["instance"], "space": prj["cfg"]["space"],
                          "project": where, "count": b["dryrun_count"], "plan": plan})
    s.data.pop("asked", None)
    res = _openbis(f, "anlegen", confirmed=True)
    if isinstance(res, Stop):
        return res
    if res[0] != 0:
        return Stop("fehler", res[1])
    s.step_done(8, "angelegt")
    return None


def advance(f: Flow) -> Stop:
    """Go on until a person is needed. Never raises for what can go wrong with files and tools; saves in every case."""
    # the confirmation before creating counts for this pass only: if the pass stops earlier, it has to be given again
    confirmed, f.confirm_apply = f.confirm_apply, False
    stop = None
    try:
        _reopen_stale(f)
        _follow_sources(f)
        for step in (_s1, _s2, _s3, _s4, _s5, _s6, _s7):
            stop = step(f)
            if stop is not None:
                break
        else:
            stop = _s8(f, confirmed)
    except Unreadable as e:
        stop = Stop("fehler", f"{e} Bitte die Datei reparieren oder löschen; danach geht es an dieser Stelle weiter.")
    except backend.ToolError as e:
        stop = Stop("fehler", openbis.clean(str(e), f.session))
    except OSError as e:     # an everyday problem with a file (open in another program, no rights), not a defect of the app
        name = Path(str(e.filename)).name if e.filename else "?"
        stop = Stop("fehler", f"Eine Datei des Projekts ließ sich nicht lesen oder schreiben ({name}: "
                              f"{e.strerror or type(e).__name__}). Ist sie in einem anderen Programm geöffnet?")
    except Exception as e:  # noqa: BLE001 - a defect or a broken file must not end the session without a word
        stop = Stop("fehler", "Der Ablauf ist an einem unerwarteten Fehler gescheitert "
                              f"({type(e).__name__}: {openbis.clean(str(e), f.session)}). Der Stand des Projekts ist gespeichert.",
                    data={"unexpected": True})
    finally:
        try:
            f.ctx.state.save()
        except OSError:
            if stop is not None and stop.kind == "freigabe":
                _unshow(f, stop.gate)                # the person is not shown this page: no answer to it counts
            if stop is None or stop.kind != "fehler":
                stop = Stop("fehler", "Der Stand des Projekts (status.json) ließ sich nicht speichern. Ist die Datei in "
                                      "einem anderen Programm geöffnet?")
    return stop or Stop("fertig", "Alle Schritte sind erledigt. Die Struktur steht auf der Instanz.")


# --------------------------------------------------------------------------------------------
# answers to a stop


def _cell(text: str) -> str:
    return " ".join((text or "").split()).replace("|", "/")


SUGGESTION_PREFIX = re.compile(r"^\s*(?:vorschlag|suggestion)\s*:\s*", re.IGNORECASE)


def plain_suggestion(text: str) -> str:
    """A suggestion without a leading "Vorschlag:". Taken over, it is the person's answer, and later tasks must not
    read it as something nobody confirmed."""
    return SUGGESTION_PREFIX.sub("", text or "", count=1)


def _plain_round(runde: dict) -> dict:
    """The round as it is asked: every suggestion without a leading "Vorschlag:"."""
    fragen = [dict(q, vorschlag=plain_suggestion(q["vorschlag"])) if isinstance(q, dict) and isinstance(q.get("vorschlag"), str)
              else q for q in runde.get("fragen") or []]
    return {**runde, "fragen": fragen} if "fragen" in runde else runde


def rounds(text: str) -> list[dict]:
    """The rounds recorded in interview.md: number, topic and how many of its questions were answered. The examples of
    the starter file (a date of "<Datum>") are no rounds."""
    found, current = [], None
    for line in text.splitlines():
        m = ROUND_HEADING.match(line)
        if line.startswith("## "):
            current = None
            if m and m.group(3):
                current = {"round": int(m.group(1)), "topic": m.group(2).strip(), "asked": 0, "answered": 0}
                found.append(current)
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")] if line.startswith("| ") else []
        if current is None or len(cells) < 3 or cells[0] in ("Frage", "") or set(cells[0]) <= set("-"):
            continue
        current["asked"] += 1
        current["answered"] += cells[1] not in ("", "offen")
    return found


def write_overview(p: Path, done_rounds: int) -> None:
    """interview_stand.md: the rounds so far, topic by topic, and how many are left. The AI reads it to see what was
    asked already; a long record alone did not keep it from asking the same steps again."""
    try:
        text = (p / "interview.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    found = rounds(text)
    left = max(MAX_ROUNDS - done_rounds, 0)
    lines = ["# Stand des Interviews", "", f"Bisher {len(found)} Runden. Höchstens noch {left} Runden, dann endet das "
             "Interview von selbst.", ""]
    if left <= 2:
        lines += ["**Das sind die letzten Runden: Fragen Sie nur noch, was für die Struktur unverzichtbar ist, oder setzen "
                  "Sie `fertig: true`.**", ""]
    topics: dict[str, list[int]] = {}
    for r in found:
        topics.setdefault(r["topic"], []).append(r["round"])
    lines += ["## Themen", "", "| Thema | Runden | beantwortet |", "|---|---|---|"]
    for topic, numbers in topics.items():
        asked = sum(r["asked"] for r in found if r["topic"] == topic)
        answered = sum(r["answered"] for r in found if r["topic"] == topic)
        lines.append(f"| {_cell(topic)} | {', '.join(map(str, numbers))} | {answered} von {asked} |")
    (p / OVERVIEW).write_text("\n".join(lines) + "\n", encoding="utf-8")


def answer_round(f: Flow, answers: dict[str, str], end: bool = False) -> None:
    """Append the round to interview.md. The app keeps the record, not the AI provider.
    end: the person says that enough was asked; the next pass writes the PRD from what is there."""
    s, p = f.ctx.state, f.ctx.pdir
    iv, runde = s.data["interview"], _read(p / "runde.json")
    lines = ["", f"## Runde {iv['round']}: {runde.get('schritt', '')} ({date.today().isoformat()})", "",
             "| Frage | Antwort | Quelle |", "|---|---|---|"]
    for q in runde["fragen"]:
        a = _cell(plain_suggestion(answers.get(q["id"], "")))
        lines.append(f"| {_cell(q['frage'])} | {a or 'offen'} | {'Person' if a else '–'} |")
    lines += ["", f"**Verstanden:** {runde.get('verstanden', '')}", ""]
    if end:
        lines += ["**Ende:** Die Person hat das Interview hier beendet. Was noch fehlt, gehört in den Anforderungen unter "
                  "„Offen“.", ""]
        iv["ready"] = True
    with open(p / "interview.md", "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    iv["pending"] = False
    s.save()


def choose_precedent(f: Flow, project: str | None, mode: str, note: str = "") -> None:
    """mode: adopt (take the structure over), adapt (take it over with changes, note says which), new."""
    if mode not in ("adopt", "adapt", "new") or (mode != "new" and not project):
        raise ValueError(mode)
    s = f.ctx.state
    offered = profiles.precedents(f.ctx.ws, _division(f), f.ctx.profile, exclude=f.ctx.name)
    if mode != "new" and project not in {x["project"] for x in offered}:
        raise ValueError(f"Das Projekt „{project}“ steht nicht zur Auswahl. Wählbar sind nur Projekte des Fachbereichs "
                         "mit freigegebener Struktur.")
    if mode == "new":
        if offered:
            s.deviate("vorprojekt", offered[0]["project"], "neu entwerfen", note or "ohne Angabe")
        project = None
    s.data["precedent"] = {"project": project, "mode": mode, "note": note}
    s.save()


def decide(f: Flow, gate: str, text: str, shown: dict | None = None) -> Stop | None:
    """Answer to a checkpoint. An approval is recorded; anything else is a change request and goes back to the AI.

    Returns a Stop only when the revision failed.
    """
    s, p = f.ctx.state, f.ctx.pdir
    if gate not in VIEW:        # D is answered with sent(): the person sends the request and gives the link
        raise ValueError(f"Prüfpunkt {gate} hat keine Prüfseite und lässt sich so nicht beantworten.")
    record = s.data.setdefault("shown", {}).get(gate)
    if record is None or record != _seen(f, gate) or (shown is not None and shown != record):
        raise NotReady(f"Zu Prüfpunkt {gate} liegt keine aktuelle Prüfseite vor: Seit der letzten Anzeige hat sich etwas "
                       "geändert, oder es wurde noch nichts gezeigt. Bitte gehen Sie einen Schritt weiter und prüfen Sie die "
                       "Seite, die dann erscheint.")
    wanted = re.search(r"\((?:Variante|variant)\s+([A-Za-z0-9]+)\)", text or "")
    if is_approval(gate, text):
        if gate == "B" and wanted and wanted.group(1) != _read(p / "design.json").get("variant"):
            text = f"Bitte Variante {wanted.group(1)} ausarbeiten."   # approved a variant that is not worked out yet
        else:
            if gate == "E":
                check = _newest(p, "check") or {}
                if not check.get("ready"):
                    # the person may fix the gap on the instance: the next pass makes a new dry run and looks again
                    s.data["build"]["dryrun"] = False
                    _unshow(f, "E")
                    s.save()
                    gaps = "; ".join(str(m.get("what", "")) for m in (check.get("missing") or [])[:5])
                    raise NotReady("Der Trockenlauf meldet noch Lücken" + (f" ({gaps})" if gaps else "") + ". Eine Freigabe "
                                   "ist erst möglich, wenn nichts mehr fehlt. Sobald die Lücken behoben sind, gehen Sie "
                                   "einen Schritt weiter: Die App wiederholt dann den Trockenlauf.")
            try:
                s.approve(gate, by=f.user, text=text, variant=wanted.group(1) if wanted else None)
            except NothingToApprove as e:
                raise NotReady(str(e)) from None
            if gate == "E":
                s.data["gates"]["E"]["plan"] = _seen(f, "E")["plan"]      # the approval is for this dry run only
            s.log(f"◆ {gate}: {text.strip()}")
            s.save()
            return None
    extra = None
    if gate == "B":
        extra = _precedent_extra(f) or None           # the model project stays an input when the structure is revised
    if gate == "C":
        extra = {"bausteine.json": profiles.building_blocks(f.ctx.ws, _division(f), exclude=f.ctx.name)}
    report = p / "gap-report.md"
    before = report.read_text(encoding="utf-8") if gate == "C" and report.is_file() else None
    stop = _task(f, REDO[gate], feedback=text, extra=extra)
    if stop:
        return stop
    _unshow(f, gate)                                  # the revised result has to be shown before it can be approved
    if gate == "B":
        _made(f, 4)
    if gate == "C":
        s.data["request"] = {"built": False}
        _gap_outcome(f, before)                       # the revised comparison may leave nothing to request
    if gate == "E":
        s.data["build"]["dryrun"] = False
        _made(f, 8)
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
    stop = _standard(f, force=True) if f.refresh_standard is not None else None
    st = s.data.get("standard") or {}
    if stop or standard.age(st.get("checked_at") or "") > standard.MAX_AGE_SEND:      # also without a refresh function
        why = st.get("problem") or ("Bitte Verbindung prüfen und erneut versuchen." if f.refresh_standard is not None else
                                    "Die App läuft ohne Verbindung zum Standard (--offline); bitte ohne diese Angabe starten.")
        s.save()
        raise NotReady("Vor dem Senden muss der Standard frisch von GitHub geprüft sein (höchstens 24 Stunden alt), "
                       f"damit Sie nichts beantragen, das es inzwischen gibt. {why}")
    if not _done(s, 5):
        s.save()
        raise NotReady("Der Standard hat sich inzwischen geändert und berührt Ihren Antrag. Der Abgleich läuft neu; "
                       "bitte prüfen Sie danach erneut.")
    mail = p / "request" / "mail.txt"
    if not mail.is_file():
        raise NotReady("Die Mail zum Antrag (request/mail.txt) fehlt. Bitte gehen Sie einen Schritt weiter: Die App baut "
                       "den Antrag dann neu.")
    mail.write_text(mail.read_text(encoding="utf-8").replace("<Issue-Link>", link), encoding="utf-8")
    s.approve("D", by=f.user, text="D freigegeben", note=f"gesendet: {link}")
    s.log(f"◆ D: Antrag gesendet, {link}")
    s.save()


NOT_SENT = "nicht gesendet (Vorführung ohne Issue)"


def not_sent(f: Flow) -> None:
    """Checkpoint D without an issue: for showing the app. Nothing goes to the Data Store team, and the record says
    so; step 7 then finds on the instance only what is already there."""
    s = f.ctx.state
    if s.gate("C") != "freigegeben":
        raise NotReady("Prüfpunkt C ist noch nicht freigegeben.")
    s.approve("D", by=f.user, text="D freigegeben", note=NOT_SENT)
    s.log(f"◆ D: {NOT_SENT}")
    s.save()
