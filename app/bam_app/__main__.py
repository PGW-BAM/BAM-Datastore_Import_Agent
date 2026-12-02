"""python -m bam_app --workspace <Ordner> new <name> ... | run <name>"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable

from . import cli, i18n, openbis, settings, sizing, standard, steps
from . import profile as profiles
from .providers import registry
from .providers.base import Task, remove_tree
from .providers.fake import FakeProvider, replay
from .state import State, StateError
from .workspace import Locked, Workspace


def _login(instance: str) -> openbis.Session:
    if os.environ.get("OPENBIS_TOKEN", "").strip():
        return openbis.login(instance)
    token = getpass.getpass(f"openBIS-Token für {instance} (leer = Benutzername und Passwort): ").strip()
    if token:
        return openbis.login(instance, token=token)
    return openbis.login(instance, user=input("Benutzername: "), password=getpass.getpass("Passwort: "))


CLI_NOTICE = ("Hinweis: Was dieses Programm außerhalb des Arbeitsordners lesen kann, ist noch nicht geprüft. "
              "Bitte vorerst nicht für vertrauliche Inhalte verwenden.")


def _doctor(try_id: str | None) -> int:
    """The state of the AI providers on this machine (not of a project). With try_id: one tiny task with that provider."""
    try:
        cfg = settings.load()
        if try_id is None:
            print(f"KI-Anbieter (gewählt: {cfg['provider']})\n")
            for pid, p in registry.probe_all(cfg).items():
                print(f"  {pid:14} {p.state:18} {p.version:9} {p.detail}")
            for problem in settings.problems():
                print(f"\nEinstellungen: {problem}")
            print("\nProbelauf mit einer kleinen Aufgabe: python -m bam_app doctor --try <anbieter>")
            return 0
        return _try(try_id, cfg)
    except (KeyboardInterrupt, EOFError):
        print("\nAbgebrochen.")
        return 130


def _try(try_id: str, cfg: dict) -> int:
    try:
        provider = registry.make(try_id, cfg, personal_models=True)      # no project, so no division rule: the person's own models
        state = provider.probe()
    except Exception as e:             # noqa: BLE001 - only the class: its text might name a secret
        print(f"{try_id}: konnte nicht gestartet werden ({type(e).__name__}).")
        return 1
    if not state.ready:
        print(f"{try_id}: nicht bereit: {state.state}. {state.detail}")
        return 1
    if try_id in registry.CLI_IDS:
        print(CLI_NOTICE)
    try:
        work = Path(tempfile.mkdtemp(prefix="bam_probe_"))
    except OSError:
        print(f"{try_id}: Der Probelauf braucht einen temporären Ordner, und der ließ sich nicht anlegen. "
              "Bitte prüfen, ob auf dem Laufwerk für temporäre Dateien noch Platz ist.")
        return 1
    try:
        (work / "in").mkdir()
        (work / "out").mkdir()
        (work / "in" / "eingabe.txt").write_text("hallo\n", encoding="utf-8")
        (work / "AUFGABE.md").write_text("# Aufgabe: Probelauf\n\nLesen Sie in/eingabe.txt und schreiben Sie die Datei "
                                         "out/wort.txt mit genau dem Inhalt: ok\n", encoding="utf-8")
        task = Task(id="probe", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("wort.txt",),
                    tier="leicht", max_turns=8, max_cost=0.5, time_limit=180)
        r = provider.run(task)
        wrote = (work / "out" / "wort.txt").is_file()
    except OSError:
        print(f"{try_id}: Der Probelauf konnte seine Dateien im temporären Ordner nicht anlegen.")
        return 1
    finally:
        remove_tree(work)
    if not r.ok:
        print(f"{try_id}: Probelauf gescheitert ({r.error.value if r.error else 'ohne Angabe'}). {r.message}")
        return 1
    if not wrote:
        print(f"{try_id}: der Lauf endete ohne Fehler, aber out/wort.txt wurde nicht geschrieben.")
        return 1
    cost = "Kosten unbekannt" if r.cost is None else f"Kosten etwa {r.cost:.2f} USD" + (" laut Anbieter" if r.cost_by_provider else "")
    print(f"{try_id}: besteht den Probelauf ({cost})")
    return 0


def _provider(ws: Workspace, a, division: str, prof) -> tuple[object | None, int]:
    """The provider of a real run, or (None, exit code) after saying why there is none."""
    cfg = settings.load()
    llm = prof.data.get("llm") if prof else None          # a profile is edited by hand: "llm" may be anything
    wanted = a.provider or (llm.get("default") if isinstance(llm, dict) else None) or cfg["provider"]
    provider_id = wanted.strip().casefold() if isinstance(wanted, str) else ""
    rule = profiles.provider_rule(ws, division)           # before anything is built or probed
    if rule.problem:
        print(rule.problem)
        return None, 2
    if provider_id not in registry.IDS:
        print(f"Unbekannter KI-Anbieter „{wanted}“. Möglich: {', '.join(registry.IDS)}")
        return None, 2
    if not rule.permits(provider_id):
        allowed = [pid for pid in registry.IDS if rule.permits(pid)]
        print(f"Der Fachbereich lässt den KI-Anbieter „{provider_id}“ nicht zu."
              + (f" Erlaubt: {', '.join(allowed)}." if allowed else " Es ist keiner der hier bekannten Anbieter erlaubt."))
        return None, 2
    url, problem = registry.endpoint(provider_id, cfg, prof, binding=rule.allowed is not None,
                                     rule=profiles.endpoint_rule(ws, division))
    if problem:
        print(problem)
        return None, 2
    try:       # the person's own models per tier only where the division's list is not binding: the model decides where data goes
        provider = registry.make(provider_id, cfg, profiles.model_overrides(prof), personal_models=rule.allowed is None,
                                 **({"base_url": url} if url else {}))
    except ValueError as e:            # the registry's own refusals are German sentences without a secret
        print(str(e))
        return None, 2
    except Exception as e:             # noqa: BLE001 - only the class: its text might name a secret
        print(f"Der KI-Anbieter {provider_id} ließ sich nicht starten ({type(e).__name__}).\n"
              "Alle Anbieter prüfen: python -m bam_app doctor")
        return None, 2
    try:
        state = provider.probe()
    except Exception as e:             # noqa: BLE001 - only the class: its text might name a secret
        print(f"Der KI-Anbieter {provider_id} ließ sich nicht starten ({type(e).__name__}).\n"
              "Alle Anbieter prüfen: python -m bam_app doctor")
        return None, 2
    if not state.ready:
        print(f"Der KI-Anbieter {provider_id} ist nicht bereit: {state.state}. {state.detail}\n"
              "Alle Anbieter prüfen: python -m bam_app doctor")
        return None, 2
    if provider_id in registry.CLI_IDS:
        print(CLI_NOTICE)
    return provider, 0


WORKSPACE_IGNORE =".work/\n.lock\nreview/embedded/\nstatus.json.bak\nstatus.json.tmp\n*.restore\n*.alt\n*.neu\nprojects/.neu-*\n"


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
        # hours can pass in the web between the offer and the answer: only the very lock that was offered is lifted
        offered = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
        now = ws.locked_by(name)
        if now is not None:                 # gone in the meantime: nothing to lift, the work goes on
            if not ws.lock_is_stale(name) or any(now.get(k) != offered.get(k) for k in ("pid", "host", "since", "token")):
                print("Das Projekt wird inzwischen von jemand anderem bearbeitet. Bitte später erneut versuchen.")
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
        s.deviate(i18n.msg("dev.size", s.language), old["measured"], new["class"], reason)
        s.log(i18n.msg("log.size_set", s.language, old=old["class"], new=new["class"], reason=reason))
        s.save()
    print(f"Projektgröße: {new['class']} (gezählt: {new['measured']})")
    return 0


LOCAL = "über das auf diesem Rechner installierte Programm"


def _disclose(ws: Workspace, name: str, provider, ask) -> int | None:
    """Once per project, provider and endpoint: say what goes to the provider and let the person agree. None: go on."""
    url = None if provider.id in registry.CLI_IDS else (getattr(provider, "effective_url", None) or getattr(provider, "base_url", None))
    where = registry.shown(url) if url else (None if provider.id in registry.CLI_IDS else "unbekannt")
    key = f"{provider.id}@{registry.address(url) if url else 'lokal'}"      # the path counts: another path, another gateway
    pdir = ws.project_dir(name)
    try:
        state = State.load(pdir) or State.new(pdir)
    except StateError as e:
        print(str(e))
        return 1
    seen = state.data.get("disclosed")
    if isinstance(seen, list) and key in seen:
        return None
    print(f"Diese Angaben gehen bei der Arbeit an den KI-Anbieter {provider.id} ({where or LOCAL}): Ihre Antworten aus dem "
          "Interview, die Anforderungen (PRD), der Ablauf, der Export der openBIS-Instanz (Typen und die Namen der gelesenen "
          "Objekte), der Katalog des Standards und die Entwürfe der Struktur. Der Arbeitsordner einer Aufgabe kann außerdem "
          "die freigegebenen Strukturen früherer Projekte des Fachbereichs mit ihren Typlisten sowie die Empfehlungen und das "
          "Glossar des Fachbereichsprofils enthalten. Nicht übertragen werden Zugangsdaten zu openBIS.")
    if provider.id in registry.CLI_IDS:
        usual = "Anthropic" if provider.id == "claude_cli" else "Mistral"
        print(f"Dieses Programm spricht üblicherweise mit {usual}. Wohin es tatsächlich sendet, bestimmt die eigene "
              "Konfiguration des Programms auf diesem Rechner; das kann die App nicht sehen.")
    if ask("Einverstanden? (ja/nein)\n> ").strip().lower() != "ja":
        print("Abgebrochen. Es wurde nichts übertragen.")
        return 1
    state.data["disclosed"] = (seen if isinstance(seen, list) else []) + [key]
    state.save()
    return None


def _run(ws: Workspace, a, refresh, ask, provider) -> int:
    user, flow = getpass.getuser(), None
    try:
        with ws.lock(a.name, user):       # the state is read inside the lock: nobody else can save in between
            if a.replay is None:
                code = _disclose(ws, a.name, provider, ask)
                if code is not None:
                    return code
            flow =steps.open_flow(ws, a.name, provider, user=user, refresh_standard=refresh)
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
    r.add_argument("--provider", choices=registry.IDS, help="KI-Anbieter (Standard: aus dem Profil, sonst ~/.bam_app/config.toml)")
    r.add_argument("--offline", action="store_true", help="den Standard nicht von GitHub holen")
    d = sub.add_parser("doctor", help="KI-Anbieter prüfen (unabhängig von einem Projekt)")
    d.add_argument("--try", dest="try_id", choices=registry.IDS, help="Probelauf mit einer kleinen Aufgabe")
    z = sub.add_parser("size", help="die gezählte Projektgröße um eine Klasse verschieben")
    z.add_argument("name")
    z.add_argument("direction", choices=["kleiner", "größer"])
    z.add_argument("--reason", required=True, help="warum (wird als Abweichung festgehalten)")
    v = sub.add_parser("serve", help="die Oberfläche im Browser starten (lokaler Server)")
    v.add_argument("--workspace", dest="serve_workspace", type=Path, default=None,
                   help="Arbeitsordner (sonst der gespeicherte aus den Einstellungen)")
    v.add_argument("--no-browser", action="store_true", help="keinen Browser öffnen, die Adresse ausgeben")
    # for demonstrations and tests only, not shown in the help: every run plays these results instead of asking an AI
    v.add_argument("--replay", dest="serve_replay", type=Path, default=None, help=argparse.SUPPRESS)
    v.add_argument("--offline", dest="serve_offline", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.cmd == "doctor":
        return _doctor(a.try_id)
    if a.cmd == "serve":
        try:
            from .web import server
        except ImportError:
            print("Für die Oberfläche fehlen Pakete. Bitte installieren: pip install \"bam-app[web]\"")
            return 2
        try:
            return server.serve(a.serve_workspace, open_browser=not a.no_browser, replay=a.serve_replay,
                                offline=a.serve_offline)
        except KeyboardInterrupt:
            return 130
    ws = Workspace(a.workspace)

    if a.cmd == "new":
        try:
            pdir = ws.create_project(a.name, title=a.title, title_en=a.title_en, division=a.division, instance=a.instance,
                                     space=a.space, project=a.project, inventory_projects=a.inventory)
        except (ValueError, OSError) as e:      # a name that is not accepted, a project that exists, a folder that cannot be written
            print(f"Das Projekt wurde nicht angelegt. {e}")
            return 2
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

    division = ws.load(a.name)["cfg"].get("division", "")
    prof = profiles.for_division(ws, division)
    try:
        if a.replay is not None:        # not a provider of the list: stays possible whatever the division allows
            provider = FakeProvider(replay(a.replay))
        else:
            provider, code = _provider(ws, a, division, prof)
            if provider is None:
                return code
    except (KeyboardInterrupt, EOFError):
        print("\nAbgebrochen.")
        return 130
    refresh = None
    if not a.offline:
        ref =((prof.data.get("standard") or {}).get("ref") if prof else None) or "main"

        def refresh():
            print("Der Standard (bam-masterdata) wird geprüft …", flush=True)
            return standard.update(ws.root, ref=ref)
    ensure_ignore(ws.root)
    try:
        return _locked(ws, a.name, ask, lambda: _run(ws, a, refresh, ask, provider))
    except (KeyboardInterrupt, EOFError):       # Ctrl+C or a closed input: a sentence, not a traceback
        print("\nAbgebrochen. Der Stand des Projekts ist gespeichert; weiter mit: "
              f"python -m bam_app --workspace {a.workspace} run {a.name}")
        return 130


if __name__ == "__main__":
    sys.exit(main())
