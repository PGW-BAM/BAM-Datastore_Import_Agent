"""The review pages for the frame, kept in memory under a random token and served at /r/<token>.

A review page holds content a model had a hand in. It never gets an address under the session prefix: a document can
read its own address, and the prefix is what keeps the session cookie away from other programs on this machine. So the
project page puts the bytes of the page here and gives its frame src="/r/<token>"; /r/ is an open path to which the
browser never sends the cookie (it is scoped to the prefix), and every answer there carries the sandbox policy
(security.py).

A token lives 15 minutes, or until the stop it belongs to is no longer open (the caller checks that on every fetch and
drops the project's tokens after an answer); at most 20 documents are kept, the oldest go first. The same token can be
fetched again while it lives (a reload of the frame).
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

LIFE = 15 * 60.0
MAX_DOCS = 20


@dataclass
class Doc:
    token: str
    project: str
    seq: int
    body: str
    created: float


class Store:
    def __init__(self, clock: Callable[[], float] = time.monotonic, life: float = LIFE, limit: int = MAX_DOCS):
        self._clock, self._life, self._limit = clock, life, limit
        self._docs: dict[str, Doc] = {}
        self._lock = threading.Lock()

    def _expire(self) -> None:
        now = self._clock()
        for token in [k for k, d in self._docs.items() if now - d.created >= self._life]:
            del self._docs[token]

    def put(self, project: str, seq: int, body: str) -> str:
        """The token for the page of this stop: the one already given while it lives, else a new one."""
        with self._lock:
            self._expire()
            for doc in self._docs.values():
                if doc.project == project and doc.seq == seq and doc.body == body:
                    return doc.token
            token = secrets.token_urlsafe(32)
            self._docs[token] = Doc(token, project, seq, body, self._clock())
            while len(self._docs) > self._limit:
                oldest = min(self._docs.values(), key=lambda d: d.created)
                del self._docs[oldest.token]
            return token

    def get(self, token: str) -> Doc | None:
        if not isinstance(token, str):
            return None
        with self._lock:
            self._expire()
            return self._docs.get(token)

    def drop(self, project: str, keep_seq: int | None = None) -> None:
        """Forget the pages of a project (all, or all but the one of the stop that is still open)."""
        with self._lock:
            for token in [k for k, d in self._docs.items() if d.project == project and d.seq != keep_seq]:
                del self._docs[token]

    def __len__(self) -> int:
        with self._lock:
            return len(self._docs)
