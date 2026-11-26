"""Messages for the next page of a session, kept on the server (never in a query string or a cookie).

A view that handles a POST puts what the next GET should say: a short code (whose text is t("flash.<code>")), plus
sentences (from settings.save and the like, never a secret), the field they belong to and the values of non-secret
fields to show again. The GET takes them (once).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

MAX_PER_SESSION = 20
MAX_SESSIONS = 40


@dataclass
class Note:
    code: str
    kind: str = "hinweis"                  # hinweis | vorsicht | fehler | erfolg
    sentences: list[str] = field(default_factory=list)
    target: str = ""                       # a field name or a card id the note belongs to
    values: dict[str, str] = field(default_factory=dict)


class Store:
    def __init__(self):
        self._lock = threading.Lock()
        self._notes: dict[str, list[Note]] = {}

    def put(self, session: str, note: Note) -> None:
        with self._lock:
            notes = self._notes.setdefault(session, [])
            notes.append(note)
            del notes[:-MAX_PER_SESSION]
            while len(self._notes) > MAX_SESSIONS:
                self._notes.pop(next(iter(self._notes)))

    def take(self, session: str) -> list[Note]:
        with self._lock:
            return self._notes.pop(session, [])


def _session(request) -> str:
    return (request.scope.get("state") or {}).get("session") or ""


def put(request, code: str, kind: str = "hinweis", sentences=(), target: str = "", values: dict | None = None) -> None:
    request.app.state.flash.put(_session(request), Note(code, kind, [str(s) for s in sentences], target, dict(values or {})))


def take(request) -> list[Note]:
    return request.app.state.flash.take(_session(request))
