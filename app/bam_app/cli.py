"""The workflow in a terminal. The same stops and answers the browser interface will use."""

from __future__ import annotations

from typing import Callable

from . import openbis, steps

TRIES = 3      # how often a mistyped answer is asked for again


def loop(f: steps.Flow, ask: Callable[[str], str] = input, say: Callable[[str], None] = print,
         login: Callable[[str], object] | None = None) -> int:
    """Run until done (0), an error or a refused answer (1), or waiting for the Data Store team (2)."""
    while True:
        stop = steps.advance(f)
        for note in f.notes:
            say(f"\n[hinweis] {note}")
        f.notes.clear()
        say(f"\n[{stop.kind}] {stop.text}".rstrip())
        if stop.kind == "fertig":
            return 0
        if stop.kind == "fehler":
            if stop.data.get("unexpected"):
                say("Das ist ein Fehler der App, nicht Ihrer Eingaben. Bitte melden Sie ihn mit dieser Meldung; "
                    "der Stand des Projekts ist gespeichert.")
            return 1
        if stop.kind == "admin":
            say(f"Nachfrage zum Kopieren ins Issue: {stop.data['followup']}")
            return 2
        if stop.kind == "fragen":
            answers = {}
            for q in stop.data["fragen"]:
                hint = f" (Vorschlag: {q['vorschlag']})" if q.get("vorschlag") else ""
                answers[q["id"]] = ask(f"{q['frage']}{hint}\n> ")
            try:
                steps.answer_round(f, answers)
            except steps.NotReady as e:      # the round's file cannot be read
                say(str(e))
                return 1
        elif stop.kind == "freigabe":
            say(f"Prüfseite: {stop.page}")
            text = ask(f"„{stop.gate} freigegeben“ oder Ihre Änderungen:\n> ")
            try:
                failed = steps.decide(f, stop.gate, text, shown=stop.data.get("shown"))
            except steps.NotReady as e:
                say(str(e))
                return 1
            if failed is not None:
                say(failed.text)
                return 1
        elif stop.kind == "vorprojekt":
            found = stop.data["precedents"]
            for i, p in enumerate(found, 1):
                say(f"  {i}. {p['title']}: {p['name_de']}")
            for _ in range(TRIES):
                pick = ask("Nummer zum Übernehmen oder „n“ für neu entwerfen:\n> ").strip().lower()
                if pick == "n" or (pick.isdigit() and 1 <= int(pick) <= len(found)):
                    break
                say("Bitte eine Nummer aus der Liste oder „n“ eingeben.")
            else:
                return 1
            if pick.isdigit():
                note = ask("Was soll anders sein? (leer = unverändert übernehmen)\n> ").strip()
                choice = (found[int(pick) - 1]["project"], "adapt" if note else "adopt", note)
            else:
                choice = (None, "new", ask("Kurze Begründung:\n> ").strip())
            try:
                steps.choose_precedent(f, *choice)
            except ValueError as e:          # the project is no longer on offer
                say(str(e))
                return 1
        elif stop.kind == "senden":
            say(f"Issue-Text: {stop.data['issue']}\nMail: {stop.data['mail']}\nNeues Issue: {stop.data['url']}")
            for _ in range(TRIES):
                try:
                    steps.sent(f, ask("Link des Issues:\n> "))
                    break
                except ValueError as e:      # a typo in the link: ask again
                    say(str(e))
                except steps.NotReady as e:
                    say(str(e))
                    return 1
            else:
                return 1
        elif stop.kind == "openbis":
            if f.session is None:
                if login is None:
                    say("Für diesen Schritt ist eine Anmeldung an openBIS nötig; dieser Aufruf hat keine Möglichkeit dazu.")
                    return 1
                try:
                    f.session = login(stop.data["instance"])
                except openbis.LoginError as e:
                    say(str(e))
                    return 1
            elif stop.data.get("confirm"):
                if ask(f"{stop.text} (ja/nein)\n> ").strip().lower() != "ja":
                    say("Abgebrochen, nichts angelegt.")
                    return 1
                f.confirm_apply = stop.data["plan"]      # the confirmation is for exactly this plan
            else:                            # nothing to answer and nothing to change: never go round again
                return 1
        else:                                # a kind this loop does not know: never go round without asking
            say(f"Unbekannter Halt „{stop.kind}“.")
            return 1
