"""The protection of the local server (spec 15.4): who may talk to it, and what its answers may do in a browser.

Everything here is one ASGI middleware with an explicit list of open paths. A route that a later task adds is protected
without doing anything; there is no per-route switch that could be forgotten.

What it defends against: another web page in the person's browser that sends requests to http://127.0.0.1:<port>
(foreign Host or Origin, cross-site form posts, framing), another process of the same machine that knows the port but not
the launch key, and content produced by an AI model (see sandboxed_document).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import time
import traceback
import urllib.parse
from typing import Callable

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response
from .. import i18n, settings

SESSION_COOKIE = "bam_session"
TICKET_SECONDS = 60
MAX_BODY = 256 * 1024
MAX_FIELDS = 200
MAX_TICKETS = 20
MAX_SESSIONS = 20
OPEN_PATHS = frozenset({"/enter", "/launch"})       # everything else is a session page, below the server's random prefix
MAX_NONCES = 1000
LAUNCH_WINDOW = 60          # seconds a launch proof may differ from our time
OPEN_PREFIXES = ("/static/",)
# model-influenced review pages (review_docs.py): open, GET/HEAD only, and every answer there in the sandbox policy
REVIEW_PREFIX = "/r/"
REVIEW_PATH = re.compile(r"/r/[A-Za-z0-9_-]{20,100}")
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
SANDBOX_MARK = "x-bam-sandboxed"      # set by sandboxed_document, removed by the middleware before the answer leaves

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; frame-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
SANDBOX_CSP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
               "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")
BODY_TIMEOUT = 10.0          # seconds to wait for each piece of a request body
COMMON_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
}


def launch_client_proof(key: str, nonce: str, stamp: int | str) -> str:
    """HMAC(key, "c" + nonce + "|" + time): the proof is bound to the time (seconds since 1970) the client names."""
    return hmac.new(key.encode("utf-8"), f"c{nonce}|{stamp}".encode("utf-8"), hashlib.sha256).hexdigest()


def launch_server_proof(key: str, nonce: str, ticket: str) -> str:
    """What the real server answers: only the holder of the key can compute it, so a program on the old port cannot."""
    return hmac.new(key.encode("utf-8"), b"s" + nonce.encode("utf-8") + ticket.encode("utf-8"), hashlib.sha256).hexdigest()


class SecretMask(logging.Filter):
    """Masks secrets in what is logged: the values currently in the key store (8 or more characters) and anything that
    looks like key=..., token=..., password=... . Used on the handler of the server log (exception messages are verbatim)."""

    NAMES = ("REQUESTY_API_KEY", "MISTRAL_API_KEY", "ANTHROPIC_API_KEY", "BAM_APP_CUSTOM_API_KEY", "VIBE_MISTRAL_API_KEY")
    LIMIT = 16 * 1024            # every text is cut to this before any pattern runs: the cost cannot grow with hostile input
    TTL = 60.0
    # a name before a separator: a whole word (a letter or digit or _ or - before it is not allowed), at most 64 characters,
    # optionally in quotes ('api_key': ..., "api_key": ...). Each start position costs at most 64 steps: linear overall.
    PAIR = re.compile(r"""(?<![\w-])([\w-]{1,64})(["']?)[ \t]*[=:][ \t]*""")
    SCHEME = re.compile(r"(?i)(?:bearer|basic)[ \t]+")
    BEARER = re.compile(r"(?i)(?<![\w-])bearer[ \t]+[\w.~+/=-]{8,}")
    SECRET_WORDS = frozenset({"key", "token", "password", "passwd", "pwd", "secret", "authorization", "bearer", "credential",
                              "credentials", "apikey"})
    STOP = " \t\r\n,;&)}]"

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        super().__init__()
        self._clock, self._values, self._until = clock, [], -1.0

    def _secrets(self) -> list[str]:
        if self._clock() >= self._until:
            names = list(self.NAMES)
            try:
                from .. import settings
                cfg = settings.load()
                for section in ("api_openai", "api_anthropic"):
                    env = (cfg.get(section) or {}).get("key_env")
                    if isinstance(env, str):
                        names.append(env)
                values = [settings.api_key(n) for n in dict.fromkeys(names)]
            except Exception:           # noqa: BLE001 - logging must never fail because of this
                values = []
            self._values = sorted({v for v in values if isinstance(v, str) and len(v) >= 8}, key=len, reverse=True)
            self._until = self._clock() + self.TTL
        return self._values

    @classmethod
    def secret_name(cls, name: str) -> bool:
        """api_key, API-KEY, apiKey, OPENAI_API_KEY, token, password, authorization ...: the LAST word of the name is a secret
        word. KeyError, monkey, key_error, token_count are not."""
        parts = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).replace("-", "_").lower().split("_")
        return parts[-1] in cls.SECRET_WORDS

    def _pairs(self, text: str) -> str:
        out, pos, n = [], 0, len(text)
        while True:
            m = self.PAIR.search(text, pos)
            if m is None:
                break
            if not self.secret_name(m.group(1)):
                out.append(text[pos:m.end()])
                pos = m.end()
                continue
            start = m.end()
            scheme = self.SCHEME.match(text, start)
            body = scheme.end() if scheme else start
            if body < n and text[body] in "\"'":
                close = text.find(text[body], body + 1)
                end = n if close < 0 else close + 1
            else:
                end = body
                while end < n and text[end] not in self.STOP and text[end] not in "\"'":
                    end += 1
            out.append(text[pos:start])
            if end > start:
                out.append("***")
            pos = max(end, start)
        out.append(text[pos:])
        return "".join(out)

    def mask(self, text: str) -> str:
        for value in self._secrets():
            text = text.replace(value, "***")        # linear; on the whole text, so a key at the cut is not left half visible
        if len(text) > self.LIMIT:
            text = text[:self.LIMIT] + " …(gekürzt)"
        return self.BEARER.sub("Bearer ***", self._pairs(text))

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg, record.args = self.mask(record.getMessage()), None
            if record.exc_info and not record.exc_text:
                record.exc_text = "".join(traceback.format_exception(*record.exc_info))
            if record.exc_text:
                record.exc_text = self.mask(record.exc_text)
            if record.stack_info:
                record.stack_info = self.mask(record.stack_info)
        except Exception:               # noqa: BLE001
            record.msg, record.args = "(Eintrag nicht lesbar)", None
        return True


class Gate:
    """Launch key, one-time tickets, sessions and form tokens of one server. Time comes from the injected clock."""

    def __init__(self, launch_key: str, server_secret: bytes, clock: Callable[[], float]):
        self.launch_key = launch_key
        self._secret = server_secret
        self._clock = clock
        self._tickets: list[tuple[str, float]] = []
        self._sessions: list[str] = []
        self._nonces: list[tuple[str, float]] = []        # (nonce, forget at this wall-clock time), oldest first
        self.wall: Callable[[], float] = time.time        # real time: the other end of /launch is another process

    def check_launch(self, nonce: str | None, stamp: str | None, proof: str | None) -> bool:
        """A second start proves it knows the launch key without sending it: proof = HMAC(key, "c" + nonce + "|" + time).
        The time must be within 60 seconds of ours, and a nonce counts once; nonces are kept for 120 seconds (twice the
        window), so a recorded request cannot come back by pushing it out of the memory with many others."""
        if not (isinstance(nonce, str) and 16 <= len(nonce) <= 128 and isinstance(proof, str)
                and isinstance(stamp, str) and stamp.isascii() and stamp.isdigit() and len(stamp) <= 12):
            return False
        now = self.wall()
        if abs(now - int(stamp)) > LAUNCH_WINDOW:
            return False
        self._nonces = [(n, t) for n, t in self._nonces if t > now]
        ok = hmac.compare_digest(proof.encode("utf-8"), launch_client_proof(self.launch_key, nonce, stamp).encode("utf-8"))
        seen = False
        for n, _ in self._nonces:
            seen |= hmac.compare_digest(n.encode("utf-8"), nonce.encode("utf-8"))
        if ok and not seen and len(self._nonces) < MAX_NONCES:     # a full memory refuses (only the key's holder can fill it)
            self._nonces.append((nonce, now + 2 * LAUNCH_WINDOW))
            return True
        return False

    def server_proof(self, nonce: str, ticket: str) -> str:
        return launch_server_proof(self.launch_key, nonce, ticket)

    def new_ticket(self) -> str:
        now = self._clock()
        self._tickets = [(t, e) for t, e in self._tickets if e > now][-(MAX_TICKETS - 1):]
        ticket = secrets.token_urlsafe(32)
        self._tickets.append((ticket, now + TICKET_SECONDS))
        return ticket

    def redeem(self, ticket: str | None) -> str | None:
        """Exchange a ticket for a new session id. The ticket is gone afterwards, whatever the outcome for others."""
        if not isinstance(ticket, str):
            return None
        now, found, rest = self._clock(), None, []
        for t, expires in self._tickets:
            if hmac.compare_digest(t.encode("utf-8"), ticket.encode("utf-8")):
                found = expires
            else:
                rest.append((t, expires))
        self._tickets = rest
        if found is None or found <= now:
            return None
        session = secrets.token_urlsafe(32)
        self._sessions = (self._sessions + [session])[-MAX_SESSIONS:]
        return session

    def valid_session(self, session: str | None) -> bool:
        if not session:
            return False
        ok = False
        for s in self._sessions:
            ok |= hmac.compare_digest(s.encode("utf-8"), session.encode("utf-8"))
        return ok

    def find_session(self, candidates: list[str]) -> str | None:
        """The valid one among several cookie values (other local apps may send values of the same name), or None."""
        found = None
        for value in candidates:
            if self.valid_session(value):          # every candidate is compared against every session
                found = found or value
        return found

    def csrf_for(self, session: str) -> str:
        return hmac.new(self._secret, session.encode("utf-8"), hashlib.sha256).hexdigest()

    def valid_csrf(self, session: str, given: str | None) -> bool:
        return isinstance(given, str) and hmac.compare_digest(given.encode("utf-8"), self.csrf_for(session).encode("utf-8"))


def parse_form(body: bytes) -> dict[str, str]:
    """url-encoded fields, the last value of a repeated name wins. UnicodeDecodeError or ValueError for bad input."""
    text = body.decode("utf-8")           # strict
    return dict(urllib.parse.parse_qsl(text, keep_blank_values=True, max_num_fields=MAX_FIELDS, errors="strict"))


async def form(request) -> dict[str, str]:
    """The posted form of a request, without the form token. Bad UTF-8 or too many fields: 400 (an error page)."""
    from starlette.exceptions import HTTPException
    try:
        fields = parse_form(await request.body())
    except (UnicodeDecodeError, ValueError):
        raise HTTPException(400) from None
    fields.pop("_csrf", None)
    return fields


def sandboxed_document(html: str) -> Response:
    """HTML that a model had a hand in (the generated review pages). It runs in an opaque origin: it cannot read the app's
    cookie or call its routes, and it may only be framed by the app itself. It talks to the app by postMessage only."""
    response = Response(html, media_type="text/html; charset=utf-8")
    response.headers["content-security-policy"] = SANDBOX_CSP
    response.headers["x-frame-options"] = "SAMEORIGIN"
    response.headers["cache-control"] = "no-store"
    response.headers[SANDBOX_MARK] = "1"
    return response


def origin_allowed(origin: str | None, site: str | None, own_origin: str) -> bool:
    """May a request that changes something come from here? What a real browser sends (measured with Chromium):
      form POST that navigates (the app answers with no-referrer): Origin "null", Sec-Fetch-Site same-origin
      fetch() of a script of the app:                              Origin = own origin, Sec-Fetch-Site same-origin
    "null" is accepted only together with Sec-Fetch-Site: same-origin, which a page cannot forge: a sandboxed frame, a file:
    page or a data: URL send "null" with cross-site, another local port sends it with same-site. No Origin at all
    (a program, not a browser): allowed unless Sec-Fetch-Site says otherwise; then session cookie and form token decide."""
    if origin == "null":
        return site == "same-origin"
    if origin is not None and origin != own_origin:
        return False
    return site is None or site in ("same-origin", "none")


def own_host(port: int) -> str:
    """The only host name of the app. localhost is not accepted: a browser may resolve it to [::1], where another process
    can hold the same port."""
    return f"127.0.0.1:{port}"


def _cookies(headers: Headers, name: str) -> list[str]:
    """Every value of the cookie `name`, read leniently: other local apps share the cookie jar of 127.0.0.1 and may send
    cookies that no strict parser accepts. Our own value needs no unquoting."""
    values = []
    for raw in headers.getlist("cookie"):
        for part in raw.split(";"):
            key, sep, value = part.partition("=")
            if sep and key.strip() == name:
                values.append(value.strip())
    return values


class Replay:
    """receive() that hands out an already read body once and then passes on whatever the server still has to say."""

    def __init__(self, body: bytes, receive):
        self._body, self._receive, self._sent = body, receive, False

    async def __call__(self):
        if not self._sent:
            self._sent = True
            return {"type": "http.request", "body": self._body, "more_body": False}
        return await self._receive()


class TooLarge(Exception):
    pass


class TimedOut(Exception):
    pass


async def read_body(headers: Headers, receive) -> bytes:
    length = headers.get("content-length")
    if length is not None:
        try:
            if int(length) > MAX_BODY:
                raise TooLarge
        except ValueError:
            raise TooLarge from None
    chunks, size = [], 0
    while True:
        try:
            message = await asyncio.wait_for(receive(), BODY_TIMEOUT)
        except asyncio.TimeoutError:
            raise TimedOut from None
        if message["type"] == "http.disconnect":
            raise TooLarge
        size += len(message.get("body", b""))
        if size > MAX_BODY:
            raise TooLarge
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            return b"".join(chunks)


class SecurityMiddleware:
    """Host, session, origin and form token for every request; the same headers on every response."""

    def __init__(self, app, *, pages):
        self.app = app
        self.pages = pages              # pages.error_response(scope_app, status, ...) -> Response; avoids an import cycle

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":                         # no websockets in this app
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return
        # the pages that belong to no project speak the language of the settings; a project page sets its own
        i18n.set_current(settings.load().get("language"))
        state = {"started": False}
        path = scope["path"]
        head = scope["method"] == "HEAD"
        if head:                            # HEAD answers like GET, without the body
            scope = dict(scope, method="GET")

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                state["started"] = True
                self.finish_headers(message, path)
            elif head and message["type"] == "http.response.body":
                message = {"type": "http.response.body", "body": b"", "more_body": False}
            await send(message)

        try:
            await self.handle(scope, receive, guarded_send, state)
        except Exception as e:      # noqa: BLE001 - whatever a route raises: an id for the person, the traceback for the log
            if state["started"]:
                self.pages.log_unexpected(scope["app"], e)
                return
            response = self.pages.unexpected_error(scope["app"], scope, e)
            await response(scope, receive, guarded_send)

    @staticmethod
    def finish_headers(message: dict, path: str) -> None:
        headers = MutableHeaders(raw=message["headers"])
        if SANDBOX_MARK in headers or path.startswith(REVIEW_PREFIX):
            # whatever the route set: the marker, and every answer under /r/, means the strict sandbox policy, nothing else
            if SANDBOX_MARK in headers:
                del headers[SANDBOX_MARK]
            headers["content-security-policy"] = SANDBOX_CSP
            headers["x-frame-options"] = "SAMEORIGIN"
            headers["cache-control"] = "no-store"
        else:
            headers["content-security-policy"] = CSP
            headers["x-frame-options"] = "DENY"
            if not path.startswith(OPEN_PREFIXES):
                headers["cache-control"] = "no-store"
        for name, value in COMMON_HEADERS.items():
            headers[name] = value

    async def refuse(self, scope, receive, send, status: int, **extra) -> None:
        await self.pages.error_response(scope["app"], scope, status, **extra)(scope, receive, send)

    async def handle(self, scope, receive, send, state) -> None:
        app, path, method = scope["app"], scope["path"], scope["method"]
        headers = Headers(scope=scope)
        port = app.state.config.port
        gate: Gate = app.state.gate

        if headers.get("host") != own_host(port):                                        # DNS rebinding
            return await self.refuse(scope, receive, send, 421)

        safe = method in SAFE_METHODS
        if not safe:
            if not origin_allowed(headers.get("origin"), headers.get("sec-fetch-site"), f"http://{own_host(port)}"):
                return await self.refuse(scope, receive, send, 403)

        if path.startswith(REVIEW_PREFIX):
            # a review page: no session, no body, never the page frame of the app (it could name the prefix)
            if method not in ("GET",):          # HEAD arrives here as GET
                await Response("", status_code=405, headers={"allow": "GET, HEAD"})(scope, receive, send)
                return
            if not REVIEW_PATH.fullmatch(path):
                await Response("", status_code=404)(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        is_open = path in OPEN_PATHS or path.startswith(OPEN_PREFIXES)
        session = None
        if not is_open:                     # the session first: nobody without one makes the server read a body
            if not path.startswith(app.state.prefix + "/"):        # outside the random prefix: like any unknown path, even with a cookie
                return await self.refuse(scope, receive, send, 401)
            session = gate.find_session(_cookies(headers, SESSION_COOKIE))
            if session is None:
                return await self.refuse(scope, receive, send, 401)
            scope.setdefault("state", {})["csrf"] = gate.csrf_for(session)
            scope["state"]["session"] = session

        body = b""
        if not safe:
            try:
                body = await read_body(headers, receive)
            except TooLarge:
                return await self.refuse(scope, receive, send, 413)
            except TimedOut:                # a client that stops sending: 408
                return await self.refuse(scope, receive, send, 408)
            receive = Replay(body, receive)

        if session is not None and not safe:
            given = headers.get("x-csrf")
            if given is None:
                try:
                    given = parse_form(body).get("_csrf") if body else None
                except (UnicodeDecodeError, ValueError):
                    given = None
            if not gate.valid_csrf(session, given):
                return await self.refuse(scope, receive, send, 403)
        await self.app(scope, receive, send)
