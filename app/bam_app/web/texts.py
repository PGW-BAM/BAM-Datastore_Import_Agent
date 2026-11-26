"""The German texts of the interface, looked up by key (spec 9, plan rule 4). English can follow by a second dictionary.

t("key", name=value) fills {name} placeholders. A missing key shows the key in brackets, and a test fails for every key
that a template or a module of this package uses without having it here.
"""

from __future__ import annotations

TEXTS: dict[str, str] = {
    "app.name": "BAM Data Store",
    "app.tagline": "Vom Laborablauf zur openBIS-Struktur",
    "nav.label": "Hauptmenü",
    "nav.start": "Start",
    "nav.ai": "KI verbinden",
    "nav.setup": "Einrichtung",
    "header.none": "Kein Projekt geöffnet",
    "footer.quit": "Beenden",
    "footer.quit_hint": "Beendet die App auf diesem Rechner.",
    "start.title": "Start",
    "start.heading": "Willkommen",
    "start.workspace": "Arbeitsordner: {path}",
    "start.no_workspace": "Es ist noch kein Arbeitsordner gewählt. Das holen Sie in der Einrichtung nach.",
    "start.placeholder": "Die Projekte erscheinen hier, sobald die Seiten dafür fertig sind.",
    "quit.title": "App beendet",
    "quit.message": "Die App ist beendet. Sie können dieses Fenster schließen.",
    "error.title": "Hinweis",
    "error.code": "Fehler {code}",
    "error.back": "Zur Startseite",
    "error.400": "Die Anfrage konnte nicht gelesen werden.",
    "error.401": "Bitte starten Sie die App über die Startdatei neu.",
    "error.403": "Diese Anfrage wurde nicht angenommen. Bitte laden Sie die Seite neu und versuchen Sie es noch einmal.",
    "error.404": "Diese Seite gibt es nicht.",
    "error.405": "Diese Anfrage ist hier nicht möglich.",
    "error.413": "Die Eingabe ist zu groß.",
    "error.421": "Diese Adresse ist für die App nicht vorgesehen. Bitte öffnen Sie sie über die Startdatei.",
    "error.500": "Es ist ein unerwarteter Fehler aufgetreten. Die Einzelheiten stehen in der Protokolldatei der App.",
    "error.other": "Die Anfrage war nicht erfolgreich.",
    "error.id": "Fehler {id}",
}


def t(key: str, **values) -> str:
    text = TEXTS.get(key)
    if text is None:
        return f"[{key}]"
    try:
        return text.format(**values) if values else text
    except (KeyError, IndexError, ValueError):
        return text
