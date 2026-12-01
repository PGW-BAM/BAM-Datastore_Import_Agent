"""The language of a project (design 2026-11-30): `language: de|en` in project.yaml, chosen when the project is made.

A project without the key, or with a value the app does not know, is German. The language of what is being done right
now (a page of a project, a step of its flow) sits in a context variable, so that t() of the interface and msg() of the
core need no extra argument; use(lang) sets it for a block. Names stay bilingual in both languages (P8).

MESSAGES holds the texts of the core that the person sees in the flow (questions, checkpoints, sign-in requests) and,
from ERRORS, its error texts and notes. Texts from elsewhere (the AI provider, the tools of variant 2, openBIS, the
checks whose findings go back to the AI) and the log of the project stay as they are.
"""

from __future__ import annotations

import contextlib
import contextvars
from typing import Iterator

LANGUAGES = ("de", "en")
DEFAULT = "de"
_CURRENT: contextvars.ContextVar[str] = contextvars.ContextVar("bam_language", default=DEFAULT)


def normalize(value) -> str:
    """'de' or 'en'; anything else (missing, unknown, not a text) is German."""
    if isinstance(value, str) and value.strip().lower() in LANGUAGES:
        return value.strip().lower()
    return DEFAULT


def current() -> str:
    return _CURRENT.get()


def set_current(lang) -> None:
    """For the rest of this request or thread context (a view sets the language of its project)."""
    _CURRENT.set(normalize(lang))


@contextlib.contextmanager
def use(lang) -> Iterator[str]:
    token = _CURRENT.set(normalize(lang))
    try:
        yield _CURRENT.get()
    finally:
        _CURRENT.reset(token)


def of_cfg(cfg) -> str:
    return normalize(cfg.get("language") if isinstance(cfg, dict) else None)


def project_language(ws, name: str) -> str:
    """The language of a project; German when its project.yaml cannot be read."""
    try:
        return of_cfg(ws.load(name)["cfg"])
    except Exception:  # noqa: BLE001 - a broken or missing project.yaml: the page shows that elsewhere
        return DEFAULT


MESSAGES: dict[str, dict[str, str]] = {
    "de": {
        "first.topic": "Ablauf in eigenen Worten",
        "first.question": "Beschreiben Sie Ihren Ablauf in Stichpunkten: Welche Schritte gibt es, in welcher Reihenfolge, "
                          "und worum dreht er sich (Probe, Charge, Bauteil …)?",
        "gate.A": "Bitte prüfen Sie die Anforderungen: Stimmt der Ablauf, fehlt etwas?",
        "gate.B": "Bitte prüfen Sie die Struktur: Würde jemand im Labor die Serientabelle so lesen wollen?",
        "gate.C": "Bitte prüfen Sie den Antrag: Ist jedes neue Element wirklich neu, oder reicht ein vorhandenes?",
        "gate.E": "Bitte prüfen Sie den Trockenlauf: richtige Instanz, richtiger Space, genau das Erwartete?",
        "interview.max": "Das Interview endet nach {n} Runden. Was noch offen ist, steht in den Anforderungen unter „Offen“.",
        "login.read": "Bitte melden Sie sich an openBIS an, damit die App den Stand der Instanz lesen kann. "
                      "Gelesen werden nur Typen und die Projekte aus den Einstellungen, keine Messdaten.",
        "login.check": "Bitte melden Sie sich an openBIS an. Die App prüft, ob alles Beantragte angelegt ist.",
        "login.dryrun": "Bitte melden Sie sich an openBIS an. Der Trockenlauf zeigt, was angelegt würde, und ändert nichts.",
        "login.create": "Bitte melden Sie sich an openBIS an, um die Struktur anzulegen.",
        "precedent": "Im Fachbereich gibt es Projekte mit freigegebener Struktur. Möchten Sie eine davon übernehmen, anpassen "
                     "oder neu entwerfen?",
        "send": "Bitte senden Sie den Antrag selbst: Issue bei bam-masterdata anlegen, dann die Mail an datastore@bam.de. "
                "Tragen Sie danach den Link des Issues ein.",
        "admin": "Auf der Instanz fehlt noch etwas, das nur das Data-Store-Team anlegen kann. Eine Nachfrage für das Issue "
                 "liegt bereit.",
        "confirm": "{count} Einträge auf {instance} in {where} anlegen? Angelegt wird nur, was fehlt; nichts wird geändert "
                   "oder gelöscht.",
        "done": "Alle Schritte sind erledigt. Die Struktur steht auf der Instanz.",
    },
    "en": {
        "first.topic": "Workflow in your own words",
        "first.question": "Describe your workflow in bullet points: which steps are there, in which order, and what is it "
                          "about (sample, batch, component …)?",
        "gate.A": "Please check the requirements: is the workflow right, is anything missing?",
        "gate.B": "Please check the structure: would someone in the lab want to read the series table like this?",
        "gate.C": "Please check the request: is every new element really new, or would an existing one do?",
        "gate.E": "Please check the dry run: right instance, right space, exactly what you expect?",
        "interview.max": "The interview ends after {n} rounds. What is still open is listed in the requirements under “Open”.",
        "login.read": "Please sign in to openBIS so that the app can read the state of the instance. Only types and the "
                      "projects from the settings are read, no measurement data.",
        "login.check": "Please sign in to openBIS. The app checks whether everything requested has been created.",
        "login.dryrun": "Please sign in to openBIS. The dry run shows what would be created and changes nothing.",
        "login.create": "Please sign in to openBIS to create the structure.",
        "precedent": "Your division has projects with an approved structure. Would you like to take one over, adapt it, or "
                     "design a new one?",
        "send": "Please send the request yourself: open an issue at bam-masterdata, then send the mail to datastore@bam.de. "
                "Afterwards enter the link of the issue.",
        "admin": "Something is still missing on the instance that only the Data Store team can create. A follow-up for the "
                 "issue is ready.",
        "confirm": "Create {count} entries on {instance} in {where}? Only what is missing is created; nothing is changed or "
                   "deleted.",
        "done": "All steps are done. The structure is on the instance.",
    },
}


ERRORS: dict[str, dict[str, str]] = {
    "de": {
        # steps: notes and stops of the flow
        "note.cost": "Kosten dieser Aufgabe ({task}): {cost} USD",
        "note.cost_unknown": "(unvollständig: für mindestens einen Lauf ist der Preis unbekannt)",
        "note.cost_by_provider": "(zum Teil laut Anbieter)",
        "note.own_missing": "Auf der Instanz fehlt noch etwas, das Sie oder Ihr Fachbereich selbst eintragen (das "
                            "Data-Store-Team ist dafür nicht nötig): {items}",
        "note.rights_unknown": "Ihre Rechte auf der Instanz ließen sich nicht vorab prüfen. openBIS prüft sie beim Anlegen "
                               "selbst.",
        "note.instance_role": "Auf dieser Instanz dürfen Sie das nur, weil Sie dort eine Rolle für die ganze Instanz haben "
                              "(Test-Instanz). Auf der Haupt-Instanz des Data Store gelten nur die Rechte in Ihrem eigenen "
                              "Space.",
        "err.relogin": "openBIS nimmt die Anmeldung für diese Aktion auch nach erneutem Anmelden nicht an. Bitte prüfen Sie "
                       "Ihr Token und wenden Sie sich sonst an das Data-Store-Team.",
        "err.action_failed": "Die Aktion „{action}“ ist gescheitert:\n{error}\nBei Verbindungsproblemen: VPN an? Instanz "
                             "richtig?",
        "err.action_file": "Die Aktion „{action}“ ist an einer Datei des Projekts gescheitert ({kind}: {error}).",
        "err.unreachable": "openBIS ist nicht erreichbar oder hat den Aufruf abgelehnt ({kind}). VPN an? Instanz richtig?",
        "err.no_standard": "Der Standard (bam-masterdata) liegt noch nicht vor. {reason}",
        "err.no_catalog": "Im Arbeitsordner fehlt der Katalog des Standards (generated/catalog.json).",
        "err.inventory_missing": "Diese Inventar-Projekte gibt es auf der Instanz nicht:",
        "err.inventory_near": "gemeint vielleicht {near}?",
        "err.or": "oder",
        "err.inventory_fix": "Bitte unter inventory_projects in {path} korrigieren und dann weiterarbeiten (die App liest "
                             "die Instanz dann neu).",
        "err.settings": "Die Einstellungen des Projekts passen nicht zu openBIS:",
        "err.settings_fix": "Bitte in {path} korrigieren und dann weiterarbeiten.",
        "err.datamodel_files": "Im Ordner datamodel liegt etwas, das die App nicht laden darf:",
        "err.classes": "Die neuen Klassen lassen sich nicht laden: {error}",
        "err.no_create_project": "Sie dürfen im Space {space} kein Projekt anlegen. Das können dort nur Data Store Steward "
                                 "oder Fachbereichsleitung. Im eigenen Home Space dürfen Sie es selbst.",
        "err.no_write": "Sie haben in {project} kein Schreibrecht. Bitte wenden Sie sich an Ihren Data Store Steward.",
        "err.no_dryrun_report": "Der Trockenlauf hat keinen Bericht hinterlassen (reports/dryrun_*.json).",
        "err.file_unreadable": "Die Datei {name} lässt sich nicht lesen ({why}).",
        "err.file_json": "Die Datei {name} ist kein gültiges JSON ({error}).",
        "err.unreadable": "{error} Bitte die Datei reparieren oder löschen; danach geht es an dieser Stelle weiter.",
        "err.file_io": "Eine Datei des Projekts ließ sich nicht lesen oder schreiben ({name}: {why}). Ist sie in einem "
                       "anderen Programm geöffnet?",
        "err.unexpected": "Der Ablauf ist an einem unerwarteten Fehler gescheitert ({kind}: {error}). Der Stand des "
                          "Projekts ist gespeichert.",
        "err.status_save": "Der Stand des Projekts (status.json) ließ sich nicht speichern. Ist die Datei in einem anderen "
                           "Programm geöffnet?",
        # steps: answers of the person that cannot be taken
        "err.precedent_choice": "Das Projekt „{project}“ steht nicht zur Auswahl. Wählbar sind nur Projekte des "
                                "Fachbereichs mit freigegebener Struktur.",
        "err.no_page_gate": "Prüfpunkt {gate} hat keine Prüfseite und lässt sich so nicht beantworten.",
        "err.stale_page": "Zu Prüfpunkt {gate} liegt keine aktuelle Prüfseite vor: Seit der letzten Anzeige hat sich etwas "
                          "geändert, oder es wurde noch nichts gezeigt. Bitte gehen Sie einen Schritt weiter und prüfen "
                          "Sie die Seite, die dann erscheint.",
        "err.gaps": "Der Trockenlauf meldet noch Lücken{gaps}. Eine Freigabe ist erst möglich, wenn nichts mehr fehlt. "
                    "Sobald die Lücken behoben sind, gehen Sie einen Schritt weiter: Die App wiederholt dann den "
                    "Trockenlauf.",
        "err.issue_link": "Das ist kein Link auf ein Issue bei bam-masterdata (erwartet: {issues}<Nummer>).",
        "err.c_not_approved": "Prüfpunkt C ist noch nicht freigegeben.",
        "err.change_gate": "Ändern lässt sich nur ein freigegebener Prüfpunkt (A, B, C oder E); {gate} ist es nicht.",
        "err.change_empty": "Bitte beschreiben Sie, was sich ändern soll.",
        "err.space_created": "Auf der Instanz ist schon angelegt, im bisherigen Space. Ein anderer Space würde eine "
                             "zweite Struktur anlegen; der Space lässt sich deshalb nicht mehr ändern.",
        "err.change_pending": "Für Prüfpunkt {gate} ist schon eine Änderung vorgemerkt. Sie wird beim nächsten "
                              "„Weiterarbeiten“ ausgeführt.",
        "err.reconnect": "Bitte Verbindung prüfen und erneut versuchen.",
        "err.offline": "Die App läuft ohne Verbindung zum Standard (--offline); bitte ohne diese Angabe starten.",
        "err.standard_stale": "Vor dem Senden muss der Standard frisch von GitHub geprüft sein (höchstens 24 Stunden alt), "
                              "damit Sie nichts beantragen, das es inzwischen gibt. {why}",
        "err.standard_changed": "Der Standard hat sich inzwischen geändert und berührt Ihren Antrag. Der Abgleich läuft "
                                "neu; bitte prüfen Sie danach erneut.",
        "err.mail_missing": "Die Mail zum Antrag (request/mail.txt) fehlt. Bitte gehen Sie einen Schritt weiter: Die App "
                            "baut den Antrag dann neu.",
        # tasks: one AI task
        "err.unchanged": "Am Projekt wurde nichts geändert.",
        "err.input_missing": "Für die Aufgabe „{task}“ fehlt eine Eingabe: {path}",
        "err.provider_folder": "Der KI-Anbieter hat seinen Arbeitsordner entfernt oder durch eine Verknüpfung ersetzt.",
        "err.provider_unfinished": "Der KI-Anbieter hat die Aufgabe nicht beendet ({kind}).",
        "err.workdir": "Dateifehler im Arbeitsordner des Projekts: {error}. {unchanged}",
        "err.internal": "Interner Fehler der App bei der Aufgabe „{task}“ ({kind}: {error}). {unchanged}",
        "err.provider_not_allowed": "Der Fachbereich lässt den KI-Anbieter „{provider}“ nicht zu.",
        "err.takeover": "Das Ergebnis ließ sich nicht ins Projekt übernehmen ({why}). Ist eine der Dateien in einem "
                        "anderen Programm geöffnet? {unchanged}",
        "err.takeover_rollback": "Das Ergebnis ließ sich nicht ins Projekt übernehmen ({why}), und das Zurücksetzen ist "
                                 "nicht vollständig gelungen. Bitte prüfen Sie diese Dateien, bevor Sie die Aufgabe "
                                 "wiederholen: {files}.",
        "note.takeover_left": "Das Ergebnis ist übernommen. Der Stand davor ließ sich aber nicht löschen: {files}. Bitte "
                              "löschen Sie diese Dateien von Hand; vorher lässt sich die Aufgabe nicht wiederholen.",
        "note.open_findings": "Die Gegenprüfung hat Bedenken gemeldet, die die Korrektur nicht ausräumen konnte. Das "
                              "geprüfte Ergebnis ist übernommen; die Bedenken stehen bei den Hinweisen. Bitte sehen Sie sie "
                              "vor der Freigabe an.",
        # openbis: sign-in and the guards before an action
        "err.login_needs": "Zur Anmeldung braucht die App ein Token oder Benutzername und Passwort.",
        "err.login_secret_in_url": "Die Adresse der Instanz darf keine Zugangsdaten enthalten.",
        "err.instance_incomplete": "Die Adresse der Instanz ist unvollständig (erwartet wird https://…).",
        "err.login_failed": "Anmeldung an {instance} ging nicht ({kind}). VPN an? Adresse richtig? Token oder Passwort "
                            "richtig?",
        "err.login_unconfirmed": "Die Instanz {instance} hat die Anmeldung nicht bestätigt. Ist das Token noch gültig?",
        "err.structure_file": "In project.yaml steht eine andere Datei als structure.json des Projekts. Die App legt nur aus "
                              "{name} im Projektordner an; bitte den Eintrag „structure“ entfernen.",
        "err.target": "Die Objektliste nennt {target} als Ziel, das Projekt gehört aber nach {own}. Die App legt nur im "
                      "eigenen Projekt an.",
        "err.elsewhere": "Die Objektliste will Objekte außerhalb des eigenen Projekts anlegen ({projects}). Die App legt nur "
                         "im eigenen Projekt an; fehlt etwas im Inventar, trägt es der Fachbereich dort ein.",
        "err.other_instance": "Sie sind an {session} angemeldet, das Projekt gehört zur Instanz {instance}.",
        "err.e_not_approved": "Anlegen ist erst nach freigegebenem Prüfpunkt E möglich.",
        "err.dryrun_changed": "Die Objektliste, eine angehängte Datei oder die Instanz wurde seit dem Trockenlauf geändert. "
                              "Bitte den Trockenlauf wiederholen und Prüfpunkt E neu freigeben.",
        "err.e_other_dryrun": "Prüfpunkt E wurde für einen anderen Trockenlauf freigegeben. Bitte den aktuellen Trockenlauf "
                              "prüfen und neu freigeben.",
        "err.not_confirmed": "Das Anlegen wurde nicht bestätigt.",
        "err.no_message": "ohne Meldung",
        "err.session_expired": "Die Anmeldung an openBIS ist abgelaufen. Bitte melden Sie sich erneut an.",
    },
    "en": {
        "note.cost": "Cost of this task ({task}): {cost} USD",
        "note.cost_unknown": "(incomplete: the price of at least one run is unknown)",
        "note.cost_by_provider": "(partly as reported by the provider)",
        "note.own_missing": "Something is still missing on the instance that you or your division enter yourselves (the "
                            "Data Store team is not needed for it): {items}",
        "note.rights_unknown": "Your rights on the instance could not be checked in advance. openBIS checks them itself "
                               "when creating.",
        "note.instance_role": "On this instance you may do this only because you have a role for the whole instance there "
                              "(test instance). On the main instance of the Data Store only the rights in your own space "
                              "count.",
        "err.relogin": "openBIS does not accept the sign-in for this action, even after signing in again. Please check your "
                       "token and otherwise contact the Data Store team.",
        "err.action_failed": "The action “{action}” failed:\n{error}\nIf it is a connection problem: VPN on? Right "
                             "instance?",
        "err.action_file": "The action “{action}” failed on a file of the project ({kind}: {error}).",
        "err.unreachable": "openBIS cannot be reached or refused the call ({kind}). VPN on? Right instance?",
        "err.no_standard": "The standard (bam-masterdata) is not available yet. {reason}",
        "err.no_catalog": "The catalog of the standard (generated/catalog.json) is missing in the workspace.",
        "err.inventory_missing": "These inventory projects do not exist on the instance:",
        "err.inventory_near": "did you mean {near}?",
        "err.or": "or",
        "err.inventory_fix": "Please correct them under inventory_projects in {path} and then carry on (the app then reads "
                             "the instance again).",
        "err.settings": "The settings of the project do not fit openBIS:",
        "err.settings_fix": "Please correct them in {path} and then carry on.",
        "err.datamodel_files": "The datamodel folder contains something the app must not load:",
        "err.classes": "The new classes cannot be loaded: {error}",
        "err.no_create_project": "You may not create a project in the space {space}. Only Data Store Stewards or the head of "
                                 "the division can do that there. In your own home space you may do it yourself.",
        "err.no_write": "You have no write access in {project}. Please contact your Data Store Steward.",
        "err.no_dryrun_report": "The dry run left no report (reports/dryrun_*.json).",
        "err.file_unreadable": "The file {name} cannot be read ({why}).",
        "err.file_json": "The file {name} is not valid JSON ({error}).",
        "err.unreadable": "{error} Please repair or delete the file; then the flow carries on from here.",
        "err.file_io": "A file of the project could not be read or written ({name}: {why}). Is it open in another "
                       "program?",
        "err.unexpected": "The flow failed with an unexpected error ({kind}: {error}). The state of the project is saved.",
        "err.status_save": "The state of the project (status.json) could not be saved. Is the file open in another "
                           "program?",
        "err.precedent_choice": "The project “{project}” is not one of the choices. Only projects of the division with an "
                                "approved structure can be chosen.",
        "err.no_page_gate": "Checkpoint {gate} has no review page and cannot be answered this way.",
        "err.stale_page": "There is no current review page for checkpoint {gate}: something has changed since it was last "
                          "shown, or nothing has been shown yet. Please go one step further and check the page that then "
                          "appears.",
        "err.gaps": "The dry run still reports gaps{gaps}. An approval is possible only when nothing is missing any more. "
                    "As soon as the gaps are closed, go one step further: the app then repeats the dry run.",
        "err.issue_link": "This is not a link to an issue at bam-masterdata (expected: {issues}<number>).",
        "err.c_not_approved": "Checkpoint C is not approved yet.",
        "err.change_gate": "Only an approved checkpoint (A, B, C or E) can be changed; {gate} is not.",
        "err.change_empty": "Please describe what should change.",
        "err.space_created": "Objects have already been created on the instance, in the previous space. Another space "
                             "would create a second structure; the space can therefore no longer change.",
        "err.change_pending": "A change is already noted for checkpoint {gate}. It is carried out at the next "
                              "“Continue”.",
        "err.reconnect": "Please check the connection and try again.",
        "err.offline": "The app runs without a connection to the standard (--offline); please start it without that option.",
        "err.standard_stale": "Before sending, the standard must have been checked on GitHub recently (at most 24 hours "
                              "ago), so that you do not request anything that exists by now. {why}",
        "err.standard_changed": "The standard has changed in the meantime and touches your request. The comparison runs "
                                "again; please check it afterwards.",
        "err.mail_missing": "The mail for the request (request/mail.txt) is missing. Please go one step further: the app "
                            "then builds the request again.",
        "err.unchanged": "Nothing in the project was changed.",
        "err.input_missing": "An input for the task “{task}” is missing: {path}",
        "err.provider_folder": "The AI provider removed its work folder or replaced it with a link.",
        "err.provider_unfinished": "The AI provider did not finish the task ({kind}).",
        "err.workdir": "File error in the work folder of the project: {error}. {unchanged}",
        "err.internal": "Internal error of the app in the task “{task}” ({kind}: {error}). {unchanged}",
        "err.provider_not_allowed": "Your division does not allow the AI provider “{provider}”.",
        "err.takeover": "The result could not be taken over into the project ({why}). Is one of the files open in another "
                        "program? {unchanged}",
        "err.takeover_rollback": "The result could not be taken over into the project ({why}), and resetting did not fully "
                                 "succeed. Please check these files before you repeat the task: {files}.",
        "note.takeover_left": "The result has been taken over. The previous state could not be deleted, though: {files}. "
                              "Please delete these files by hand; until then the task cannot be repeated.",
        "note.open_findings": "The second review raised concerns that the correction could not clear. The checked result "
                              "has been taken over; the concerns are listed with the hints. Please look at them before you "
                              "approve.",
        "err.login_needs": "To sign in, the app needs a token or a user name and password.",
        "err.login_secret_in_url": "The address of the instance must not contain credentials.",
        "err.instance_incomplete": "The address of the instance is incomplete (expected: https://…).",
        "err.login_failed": "Signing in to {instance} did not work ({kind}). VPN on? Right address? Right token or "
                            "password?",
        "err.login_unconfirmed": "The instance {instance} did not confirm the sign-in. Is the token still valid?",
        "err.structure_file": "project.yaml names a file other than the structure.json of the project. The app creates only "
                              "from {name} in the project folder; please remove the entry “structure”.",
        "err.target": "The object list names {target} as its target, but the project belongs to {own}. The app creates "
                      "only in its own project.",
        "err.elsewhere": "The object list wants to create objects outside its own project ({projects}). The app creates only "
                         "in its own project; if something is missing in the inventory, the division enters it there.",
        "err.other_instance": "You are signed in to {session}, but the project belongs to the instance {instance}.",
        "err.e_not_approved": "Creating is possible only after checkpoint E has been approved.",
        "err.dryrun_changed": "The object list, an attached file or the instance has changed since the dry run. Please "
                              "repeat the dry run and approve checkpoint E again.",
        "err.e_other_dryrun": "Checkpoint E was approved for a different dry run. Please check the current dry run and "
                              "approve it again.",
        "err.not_confirmed": "Creating was not confirmed.",
        "err.no_message": "no message",
        "err.session_expired": "The sign-in to openBIS has expired. Please sign in again.",
    },
}
# STATUS.md and what the app writes into the history of status.json, in the language of the project at the time of
# writing. Quotes of the person (approval texts, reasons) stay as they were typed.
STATUS: dict[str, dict[str, str]] = {
    "de": {
        "status.written": "Geschrieben von der App aus `status.json`. Bitte nicht von Hand ändern.",
        "status.header": "| # | Schritt | Stand | Datum | Ergebnis / Notiz |",
        "status.done": "erledigt", "status.skipped": "entfällt", "status.open": "offen",
        "status.gate.offen": "offen", "status.gate.freigegeben": "freigegeben", "status.gate.veraltet": "veraltet",
        "status.gate.entfällt": "entfällt",
        "status.step.1": "Standard laden", "status.step.2": "Interview → PRD", "status.step.3": "Ist-Stand der Instanz",
        "status.step.4": "Struktur entwerfen", "status.step.5": "Abgleich", "status.step.6": "Antrag gebaut",
        "status.step.7": "Lieferung geprüft", "status.step.8": "Struktur anlegen",
        "status.gate_title.A": "PRD freigegeben", "status.gate_title.B": "Struktur bestätigt",
        "status.gate_title.C": "NEU geprüft", "status.gate_title.D": "Antrag gesendet",
        "status.gate_title.E": "Trockenlauf freigegeben",
        "status.deviations": "Abweichungen von Empfehlungen des Fachbereichs",
        "status.deviation": "{date}: {setting}: empfohlen {recommended}, gewählt {chosen}. {reason}",
        "status.history": "Verlauf",
        "log.restored": "Stand aus der Sicherung wiederhergestellt; die letzte Änderung ging verloren",
        "log.adopted": "Projekt aus Variante 2 übernommen",
        "log.adopted_old": "Projekt aus Variante 2 übernommen; der bisherige Stand liegt in STATUS.variante2.md",
        "log.adopted_note": "übernommen aus Variante 2",
        "log.approved": "{gate} freigegeben",
        "log.catalog_copy": "Katalog aus der vorhandenen Kopie von bam-masterdata gebaut (Stand {sha} vom {date}), nicht "
                            "frisch von GitHub geprüft",
        "log.standard_kept": "Standard nicht aktualisiert: {reason} Es gilt der Stand vom {date}.",
        "log.unknown": "unbekannt",
        "log.compare_missing": "Der Vergleichsstand des Standards fehlte oder war nicht lesbar; der Abgleich läuft zur "
                               "Sicherheit neu",
        "log.standard_touches": "Der Standard hat sich geändert und berührt das Projekt, der Abgleich läuft neu",
        "log.now_in_standard": "inzwischen im Standard: {items}",
        "log.standard_updated": "Standard aktualisiert auf {ref}, ohne Auswirkungen auf das Projekt",
        "log.stale": "Freigabe {gate} gilt nicht mehr: {files} geändert",
        "log.repeat": "Schritt {step} wird wiederholt: {files} geändert",
        "log.size_recount": "Die von Hand gesetzte Projektgröße wird neu gezählt; bei Bedarf bitte erneut verschieben",
        "log.change_requested": "◆ {gate}: Änderung verlangt, {task} überarbeitet",
        "log.change_after": "◆ {gate}: Änderung nach der Freigabe bestätigt: {text}",
        "log.change_done": "◆ {gate}: Freigabe zurückgenommen, {task} überarbeitet",
        "log.settings_changed": "Projekteinstellungen geändert (Space oder Inventar-Projekte); der Ist-Stand wird neu gelesen",
        "log.not_sent": "◆ D: nicht gesendet (Vorführung ohne Issue)",
        "done.not_sent": "nicht gesendet (Vorführung ohne Issue)",
        "log.request_sent": "◆ D: Antrag gesendet, {link}",
        "log.sent_note": "gesendet: {link}",
        "log.taken_over": "{task}: übernommen nach {runs} Lauf",
        "log.taken_over_n": "{task}: übernommen nach {runs} Läufen",
        "log.takeover_aborted": "{task}: Übernahme abgebrochen, nicht zurückgesetzt: {files}",
        "log.takeover_left": "{task}: Stand vor der Übernahme nicht gelöscht: {files}",
        "log.size_set": "Projektgröße von {old} auf {new} gesetzt: {reason}",
        "dev.size": "Projektgröße", "dev.precedent": "vorprojekt", "dev.new_design": "neu entwerfen",
        "dev.no_reason": "ohne Angabe",
        "done.standard": "Standard {ref} vom {date}", "done.catalog": "Katalog vorhanden", "done.variant": "Variante {v}",
        "done.nothing": "nichts zu beantragen", "done.sent": "gesendet", "done.ready": "bereit",
        "done.own_missing": "nur Geräte oder eigene Angaben fehlen", "done.created": "angelegt",
    },
    "en": {
        "status.written": "Written by the app from `status.json`. Please do not edit by hand.",
        "status.header": "| # | Step | State | Date | Result / note |",
        "status.done": "done", "status.skipped": "not needed", "status.open": "open",
        "status.gate.offen": "open", "status.gate.freigegeben": "approved", "status.gate.veraltet": "outdated",
        "status.gate.entfällt": "not needed",
        "status.step.1": "Load the standard", "status.step.2": "Interview → PRD", "status.step.3": "State of the instance",
        "status.step.4": "Design the structure", "status.step.5": "Comparison", "status.step.6": "Request built",
        "status.step.7": "Delivery checked", "status.step.8": "Create the structure",
        "status.gate_title.A": "PRD approved", "status.gate_title.B": "Structure confirmed",
        "status.gate_title.C": "NEW checked", "status.gate_title.D": "Request sent",
        "status.gate_title.E": "Dry run approved",
        "status.deviations": "Deviations from recommendations of the division",
        "status.deviation": "{date}: {setting}: recommended {recommended}, chosen {chosen}. {reason}",
        "status.history": "History",
        "log.restored": "State restored from the backup; the last change was lost",
        "log.adopted": "Project taken over from variant 2",
        "log.adopted_old": "Project taken over from variant 2; the previous state is in STATUS.variante2.md",
        "log.adopted_note": "taken over from variant 2",
        "log.approved": "{gate} approved",
        "log.catalog_copy": "Catalog built from the existing copy of bam-masterdata (state {sha} of {date}), not freshly "
                            "checked on GitHub",
        "log.standard_kept": "Standard not updated: {reason} The state of {date} applies.",
        "log.unknown": "unknown",
        "log.compare_missing": "The previous state of the standard was missing or unreadable; the comparison runs again to "
                               "be safe",
        "log.standard_touches": "The standard has changed and touches the project, the comparison runs again",
        "log.now_in_standard": "now in the standard: {items}",
        "log.standard_updated": "Standard updated to {ref}, without effect on the project",
        "log.stale": "Approval {gate} no longer holds: {files} changed",
        "log.repeat": "Step {step} is repeated: {files} changed",
        "log.size_recount": "The project size set by hand is counted again; if needed, please move it again",
        "log.change_requested": "◆ {gate}: change requested, {task} revised",
        "log.change_after": "◆ {gate}: change after the approval confirmed: {text}",
        "log.change_done": "◆ {gate}: approval withdrawn, {task} revised",
        "log.settings_changed": "Project settings changed (space or inventory projects); the state of the instance is read again",
        "log.not_sent": "◆ D: not sent (demonstration without an issue)",
        "done.not_sent": "not sent (demonstration without an issue)",
        "log.request_sent": "◆ D: request sent, {link}",
        "log.sent_note": "sent: {link}",
        "log.taken_over": "{task}: taken over after {runs} run",
        "log.taken_over_n": "{task}: taken over after {runs} runs",
        "log.takeover_aborted": "{task}: takeover aborted, not reset: {files}",
        "log.takeover_left": "{task}: state before the takeover not deleted: {files}",
        "log.size_set": "Project size set from {old} to {new}: {reason}",
        "dev.size": "Project size", "dev.precedent": "earlier project", "dev.new_design": "design anew",
        "dev.no_reason": "no reason given",
        "done.standard": "Standard {ref} of {date}", "done.catalog": "Catalog available", "done.variant": "Variant {v}",
        "done.nothing": "nothing to request", "done.sent": "sent", "done.ready": "ready",
        "done.own_missing": "only instruments or own entries are missing", "done.created": "created",
    },
}

for _lang in LANGUAGES:
    MESSAGES[_lang].update(ERRORS[_lang])
    MESSAGES[_lang].update(STATUS[_lang])
del _lang


def msg(key: str, lang: str | None = None, **values) -> str:
    """A text of the core in the given language (default: the current one); German when the key has no translation."""
    table = MESSAGES[normalize(lang) if lang is not None else current()]
    text = table.get(key) or MESSAGES[DEFAULT].get(key)
    if text is None:
        return f"[{key}]"
    try:
        return text.format(**values) if values else text
    except (KeyError, IndexError, ValueError):
        return text
