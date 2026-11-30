"""The language of a project (design 2026-11-30): `language: de|en` in project.yaml, chosen when the project is made.

A project without the key, or with a value the app does not know, is German. The language of what is being done right
now (a page of a project, a step of its flow) sits in a context variable, so that t() of the interface and msg() of the
core need no extra argument; use(lang) sets it for a block. Names stay bilingual in both languages (P8).

MESSAGES holds the texts of the core that the person sees in the flow (questions, checkpoints, sign-in requests).
Error texts stay German for now.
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
