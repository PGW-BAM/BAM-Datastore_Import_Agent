"""python -m bam_app --workspace <Ordner> new <name> ... | run <name>"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path
from typing import Callable

from . import cli, openbis, sizing, standard, steps
from . import profile as profiles
from .providers.fake import FakeProvider, replay
from .state import State
from .workspace import Locked, Workspace


def _login(instance: str) -> openbis.Session:
    if os.environ.get("OPENBIS_TOKEN", "").strip():
        return openbis.login(instance)
    token = getpass.getpass(f"openBIS-Token für {instance} (leer = Benutzername und Passwort): ").strip()
    if token:
        return openbis.login(instance, token=token)
    return openbis.login(instance, user=input("Benutzername: "), password=getpass.getpass("Passwort: "))


WORKSPACE_IGNORE = ".work/\n.lock\nstatus.json.bak\nstatus.json.tmp\n*.restore\n*.alt\n*.neu\nprojects/.neu-*\n"


def ensure_ignore(root: Path) -> None:
    """A workspace that is a git clone must not commit work folders, locks and leftovers. An existing file is kept."""
    path = Path(root) / ".gitignore"
    if not path.exists():
        path.write_text(WORKSPACE_IGNORE, encoding="utf-8")


def _who(e: Locked) -> tuple[str, str, str]:
    who = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
    return who.get("user") or "unbekannt", who.get("host") or "unbekannt", who.get("since") or "unbekannt"


def _busy(e: Locked, name: str) -> int:
    user, host, since = _who(e)
    print(f"Das Projekt wird gerade bearbeitet (von {user} auf {host} seit {since}). Bitte später erneut versuchen. "
          f"Läuft sicher kein anderes Fenster der App mehr, können Sie die Datei projects/{name}/.lock löschen.")
    return 3


def _locked(ws: Workspace, name: str, ask: Callable[[str], str], work: Callable[[], int]) -> int:
    """Run work(); when the project is locked by a run that no longer exists, the person may lift the lock once."""
    try:
        return work()
    except Locked as e:
        if not ws.lock_is_stale(name):
            return _busy(e, name)
        user, host, since = _who(e)
        print(f"Das Projekt ist noch gesperrt, aber der Lauf dazu (von {user} auf {host} seit {since}) ist auf diesem Rechner nicht mehr aktiv.")
        if ask("Sperre aufheben und fortfahren? (ja/nein)\n> ").strip().lower() != "ja":
            return 3
        ws.clear_lock(name)
    try:
        return work()
    except Locked as e:
        return _busy(e, name)


def _size(ws: Workspace, name: str, direction: str, reason: str) -> int:
    """The person moves the measured size class by one (spec 5.1). Recorded as a deviation."""
    with ws.lock(name, getpass.getuser()):
        s = State.load(ws.project_dir(name))
        if s is None or not s.data.get("size"):
            print("Die Projektgröße wird erst in Schritt 4 gezählt. Vorher lässt sie sich nicht verschieben.")
            return 2
        old = s.data["size"]
        try:
            new = sizing.adjust(old, -1 if direction == "kleiner" else 1)
        except ValueError as e:
            print(str(e))
            return 2
        s.data["size"] = new
        s.deviate("Projektgröße", old["measured"], new["class"], reason)
        s.log(f"Projektgröße von {old['class']} auf {new['class']} gesetzt: {reason}")
        s.save()
    print(f"Projektgröße: {new['class']} (gezählt: {new['measured']})")
    return 0


def _run(ws: Workspace, a, refresh, ask, provider) -> int:
    user, flow = getpass.getuser(), None
    try:
        with ws.lock(a.name, user):       # the state is read inside the lock: nobody else can save in between
            flow = steps.open_flow(ws, a.name, provider, user=user, refresh_standard=refresh)
            return cli.loop(flow, ask=ask, login=_login)
    finally:
        if flow is not None and flow.session is not None:
            flow.session.close()


def main(argv=None, ask=input) -> int:
    for stream in (sys.stdout, sys.stderr):   # Windows consoles: never crash on a character they cannot show
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="bam_app", description="Vom Laborablauf zur openBIS-Struktur")
    ap.add_argument("--workspace", type=Path, default=Path.cwd(), help="Arbeitsordner mit projects/ und profiles/")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new", help="neues Projekt anlegen")
    n.add_argument("name")
    for flag in ("--title", "--title-en", "--division", "--instance", "--space", "--project"):
        n.add_argument(flag, required=True)
    n.add_argument("--inventory", action="append", default=[], help="Inventar-Projekt, mehrfach möglich")
    r = sub.add_parser("run", help="ein Projekt Schritt für Schritt durchführen")
    r.add_argument("name")
    r.add_argument("--replay", type=Path, help="fertige Ergebnisse aus diesem Ordner abspielen statt einer KI (Vorführung)")
    r.add_argument("--offline", action="store_true", help="den Standard nicht von GitHub holen")
    z = sub.add_parser("size", help="die gezählte Projektgröße um eine Klasse verschieben")
    z.add_argument("name")
    z.add_argument("direction", choices=["kleiner", "größer"])
    z.add_argument("--reason", required=True, help="warum (wird als Abweichung festgehalten)")
    a = ap.parse_args(argv)
    ws = Workspace(a.workspace)

    if a.cmd == "new":
        pdir = ws.create_project(a.name, title=a.title, title_en=a.title_en, division=a.division, instance=a.instance,
                                 space=a.space, project=a.project, inventory_projects=a.inventory)
        ensure_ignore(ws.root)
        print(f"Projekt angelegt: {pdir}\nWeiter mit: python -m bam_app --workspace {a.workspace} run {a.name}")
        return 0

    if a.name not in ws.project_names():
        print(f"Das Projekt „{a.name}“ gibt es in diesem Arbeitsordner nicht. Vorhanden: {', '.join(ws.project_names()) or 'keines'}.")
        return 2

    if a.cmd == "size":
        try:
            return _locked(ws, a.name, ask, lambda: _size(ws, a.name, a.direction, a.reason))
        except (KeyboardInterrupt, EOFError):
            print("\nAbgebrochen.")
            return 130

    if a.replay is None:
        print("Echte KI-Anbieter kommen mit Plan 1c. Bis dahin: --replay <Ordner mit fertigen Ergebnissen>.")
        return 2
    refresh = None
    if not a.offline:
        division = ws.load(a.name)["cfg"].get("division", "")
        prof = profiles.for_division(ws, division)
        ref = ((prof.data.get("standard") or {}).get("ref") if prof else None) or "main"

        def refresh():
            print("Der Standard (bam-masterdata) wird geprüft …", flush=True)
            return standard.update(ws.root, ref=ref)
    ensure_ignore(ws.root)
    try:
        provider = FakeProvider(replay(a.replay))
        return _locked(ws, a.name, ask, lambda: _run(ws, a, refresh, ask, provider))
    except (KeyboardInterrupt, EOFError):       # Ctrl+C or a closed input: a sentence, not a traceback
        print("\nAbgebrochen. Der Stand des Projekts ist gespeichert; weiter mit: "
              f"python -m bam_app --workspace {a.workspace} run {a.name}")
        return 130


if __name__ == "__main__":
    sys.exit(main())
