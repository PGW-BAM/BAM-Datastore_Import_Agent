"""The worker of the web interface: the loop over messages (in the process) and the real process around it."""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import kit
import pytest
from test_second_project import fake_instance, make_repo

from bam_app import backend, cli, openbis, steps
from bam_app.state import State
from bam_app.web import worker

APP = Path(__file__).resolve().parents[1]
TOKEN = "MARKER-TOKEN-4711"
USER, PASSWORD = "marker-user-4711", "MARKER-PASSWORD-4711"


class Person:
    """The server side of a test: records what the worker sends and answers the last stop the way a content person would."""

    def __init__(self, answers=None):
        self.sent: list[dict] = []
        self.answers = answers or {}          # kind -> function(stop message, number of times asked) -> answer dict
        self.asked: dict[str, int] = {}

    def send(self, message: dict) -> None:
        json.dumps(message)                   # what is sent must be JSON
        self.sent.append(copy.deepcopy(message))

    def stops(self, kind=None) -> list[dict]:
        return [m for m in self.sent if m["type"] == "stop" and (kind is None or m["kind"] == kind)]

    def recv(self) -> dict | None:
        stop = self.stops()[-1]
        key = stop["kind"] + ("/confirm" if stop["data"].get("confirm") else "")
        self.asked[key] = self.asked.get(key, 0) + 1
        make = self.answers.get(key) or DEFAULT[key]
        return {"type": "answer", "seq": stop["seq"], **make(stop, self.asked[key])}

    @property
    def end(self) -> dict:
        assert self.sent[-1]["type"] == "end", self.sent[-1]
        return self.sent[-1]


DEFAULT = {
    "fragen": lambda stop, n: {"answers": {q["id"]: "Antwort" for q in stop["data"]["fragen"]}},
    "freigabe": lambda stop, n: {"text": f"{stop['gate']} freigegeben"},
    "vorprojekt": lambda stop, n: {"pick": None, "mode": "new", "note": "anderer Ablauf"},
    "senden": lambda stop, n: {"link": steps.ISSUES + "42"},
    "openbis": lambda stop, n: {"token": TOKEN},
    "openbis/confirm": lambda stop, n: {"confirm": True, "plan": stop["data"]["plan"]},
}


def advancing(monkeypatch, *stops):
    seen = iter(stops)
    monkeypatch.setattr(steps, "advance", lambda f: next(seen))


def run_loop(flow, person, login=None):
    return worker.loop(flow, person.recv, person.send, login=login or (lambda instance, **cred: pytest.fail("no sign-in")))


# --------------------------------------------------------------------------------------------
# the two loops must not drift apart


def normalized(root: Path) -> dict:
    pdir = root / "projects" / kit.NEW
    data = State.load(pdir).data
    files = sorted(str(p.relative_to(pdir)).replace("\\", "/") for p in pdir.rglob("*")
                   if p.is_file() and p.name not in (".lock",) and not p.name.startswith("status.json")
                   and "embedded" not in p.parts and "__pycache__" not in p.parts)
    return {"steps": {k: v.get("state") for k, v in data["steps"].items()},
            "gates": {k: v.get("state") for k, v in data["gates"].items()},
            "interview": data["interview"], "precedent": data.get("precedent"), "design": data["design"],
            "request": data["request"], "build": {k: v for k, v in data["build"].items() if k in ("structure", "dryrun")},
            "disclosed": data.get("disclosed"), "files": files}


def console_answers():
    """ask() of the console for the same answers as DEFAULT."""
    def ask(prompt):
        if "freigegeben“ oder" in prompt:
            return f"{prompt.split('„')[1][0]} freigegeben"
        if "Link des Issues" in prompt:
            return steps.ISSUES + "42"
        if "Nummer zum Übernehmen" in prompt:
            return "n"
        if "Kurze Begründung" in prompt:
            return "anderer Ablauf"
        if "(ja/nein)" in prompt:
            return "ja"
        return "Antwort"
    return ask


def test_the_worker_loop_ends_in_the_same_state_as_the_console_loop(root, openbis, monkeypatch, tmp_path):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root)
    assert cli.loop(flow, ask=console_answers(), say=lambda line: None, login=lambda instance: kit.session(root, openbis)) == 0
    expected = normalized(root)

    root2 = make_repo(tmp_path / "ws2")
    openbis2 = fake_instance(root2)
    kit.spec_stub(monkeypatch, root2)
    flow2 = kit.make_flow(root2)
    person = Person()
    assert run_loop(flow2, person, login=lambda instance, **cred: kit.session(root2, openbis2)) == 0
    assert normalized(root2) == expected
    assert expected["gates"]["E"] == "approved" and "/TEST_SPACE/AG_NANO/AG-01" in openbis2.samples
    assert person.end["code"] == 0 and person.sent[0] == {"type": "working"}
    kinds = {m["kind"] for m in person.stops()}
    assert {"fragen", "freigabe", "senden", "openbis", "fertig"} <= kinds     # every kind of stop was met
    assert [m for m in person.sent if m["type"] == "end"] == [person.end]       # "end" is the only one and the last


def test_a_stop_message_has_the_agreed_shape_and_json_safe_data(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()
    advancing(monkeypatch, steps.Stop("senden", "Senden.", page=Path("a") / "b.html",
                                      data={"issue": Path("x"), "mail": "m", "url": "u", "n": {1, 2}}),
              steps.Stop("fertig", "Fertig."))
    monkeypatch.setattr(steps, "sent", lambda f, link: None)
    assert run_loop(flow, person) == 0
    stop = person.stops("senden")[0]
    assert set(stop) == {"type", "seq", "kind", "text", "gate", "page", "embedded_page", "data", "error"} and stop["seq"] == 1
    assert stop["page"] == str(Path("a") / "b.html") and stop["data"]["issue"] == "x" and stop["data"]["n"] == [1, 2]
    assert stop["error"] is None and stop["gate"] is None and stop["embedded_page"] is None


def test_notes_are_said_like_the_console_prints_them(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()

    def advance(f):
        f.notes.append("Kosten dieser Aufgabe: 0.10 USD")
        return steps.Stop("fertig", "Fertig.")

    monkeypatch.setattr(steps, "advance", advance)
    assert run_loop(flow, person) == 0 and flow.notes == []
    assert {"type": "say", "text": "[hinweis] Kosten dieser Aufgabe: 0.10 USD"} in person.sent


def test_provider_events_are_sent_cut_to_300_characters(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()

    def advance(f):
        f.ctx.on_event("x" * 1000)
        return steps.Stop("fertig", "Fertig.")

    monkeypatch.setattr(steps, "advance", advance)
    run_loop(flow, person)
    events = [m for m in person.sent if m["type"] == "event"]
    assert len(events) == 1 and events[0]["text"] == "x" * 300


def test_the_end_codes_of_the_console(root, monkeypatch):
    flow = kit.make_flow(root)
    cases = ((steps.Stop("fehler", "kaputt"), 1), (steps.Stop("admin", "Warten.", data={"followup": "Nachfrage"}), 2),
             (steps.Stop("fehler", "Defekt.", data={"unexpected": True}), 1), (steps.Stop("sonst", "?"), 1),
             (steps.Stop("openbis", "Nichts zu tun.", data={"action": "pruefen"}), 1))
    for stop, code in cases:
        person = Person()
        advancing(monkeypatch, stop)
        flow.session = openbis.Session(instance="https://x", call=lambda *a: {}) if stop.kind == "openbis" else None
        assert run_loop(flow, person) == code and person.end["code"] == code
        if stop.kind == "admin":
            assert "Nachfrage" in person.end["text"] and person.stops("admin")[0]["data"]["followup"] == "Nachfrage"
        if stop.data.get("unexpected"):
            assert any(m["type"] == "say" and "Fehler der App" in m["text"] for m in person.sent)


def test_an_unexpected_error_of_the_app_ends_with_70_and_a_sentence_with_the_class_only(root, monkeypatch, capsys):
    flow = kit.make_flow(root)
    person = Person()

    def advance(f):
        raise KeyError("geheimer Text " + TOKEN)

    monkeypatch.setattr(steps, "advance", advance)
    assert run_loop(flow, person) == 70
    end = person.end
    assert end["code"] == 70 and "KeyError" in end["text"] and TOKEN not in json.dumps(person.sent)
    assert "Traceback" in capsys.readouterr().err               # the traceback goes to stderr


@pytest.mark.parametrize("when", [0, 1, 2])
def test_a_closed_input_ends_the_run_with_130_at_any_point(root, monkeypatch, when):
    flow = kit.make_flow(root)
    person = Person()
    calls = []

    def recv():
        calls.append(1)
        return person.recv() if len(calls) <= when else None

    advancing(monkeypatch, *(steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"}),) * 3)
    monkeypatch.setattr(steps, "sent", lambda f, link: None)
    assert worker.loop(flow, recv, person.send) == 130
    assert person.end["code"] == 130 and "Abgebrochen" in person.end["text"]


def test_a_cancel_during_a_step_ends_with_130(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()

    def advance(f):
        raise KeyboardInterrupt                                 # what the input thread does to a working step

    monkeypatch.setattr(steps, "advance", advance)
    assert run_loop(flow, person) == 130 and person.end["code"] == 130


# --------------------------------------------------------------------------------------------
# refused answers


def test_a_refused_link_is_sent_again_with_an_error_then_goes_on(root, monkeypatch):
    flow = kit.make_flow(root)
    links = iter(["kein link", steps.ISSUES + "7"])
    person = Person({"senden": lambda stop, n: {"link": next(links)}})
    advancing(monkeypatch, steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"}), steps.Stop("fertig", "Fertig."))
    sent = []
    real = steps.sent
    monkeypatch.setattr(steps, "sent", lambda f, link: real(f, link) if "7" not in link else sent.append(link))
    assert run_loop(flow, person) == 0
    stops = person.stops("senden")
    assert [s["error"] is None for s in stops] == [True, False] and "kein Link" in stops[1]["error"]
    assert sent == [steps.ISSUES + "7"]


def test_three_refused_answers_end_the_run_with_1(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person({"senden": lambda stop, n: {"link": "kein link"}})
    advancing(monkeypatch, steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"}))
    assert run_loop(flow, person) == 1
    stops = person.stops("senden")
    assert len(stops) == 3 and [s["error"] is None for s in stops] == [True, False, False]
    assert person.end["code"] == 1 and "kein Link" in person.end["text"]


MALFORMED = {
    "fragen": [{"answers": "text"}, {"foo": 1}, {"answers": {"gibt-es-nicht": "x"}}, {"answers": {"ablauf": 5}}, {},
               {"answers": {"ablauf": "x" * 20_001}}],
    "freigabe": [{"text": 5}, {"text": ""}, {"text": "  "}, {"text": "A freigegeben", "mehr": 1}, {}],
    "vorprojekt": [{"mode": "x"}, {"mode": "adopt", "pick": "gibt-es-nicht"}, {"mode": "adopt"}, {"mode": 5}, {"pick": "synthese"},
                   {"mode": "new", "note": 5}, {"mode": "new", "extra": 1}],
    "senden": [{"link": 5}, {"link": ""}, {"url": "x"}, {}],
    "openbis": [{"token": 5}, {"token": ""}, {"user": "a"}, {"user": "a", "password": ""}, {"token": "t", "user": "a"}, {}],
}


@pytest.mark.parametrize("kind", list(MALFORMED))
def test_malformed_answers_are_refused_with_an_error_and_end_after_three(root, monkeypatch, kind):
    flow = kit.make_flow(root)
    data = {"fragen": {"fragen": [{"id": "ablauf", "frage": "?"}]}, "freigabe": {"shown": {}},
            "vorprojekt": {"precedents": [{"project": "synthese", "title": "T", "name_de": "N"}]},
            "senden": {"issue": "i", "mail": "m", "url": "u"}, "openbis": {"action": "lesen", "instance": "https://x"}}[kind]
    stop = steps.Stop(kind, "Frage.", gate="A" if kind == "freigabe" else None, data=data)
    for bad in MALFORMED[kind]:
        person = Person({kind: lambda s, n, bad=bad: bad})
        advancing(monkeypatch, stop)
        monkeypatch.setattr(worker, "_embedded_page", lambda f, s, say=None: None)
        assert run_loop(flow, person, login=lambda instance, **cred: pytest.fail("signed in with a malformed answer")) == 1, bad
        stops = person.stops(kind)
        assert len(stops) == 3 and stops[0]["error"] is None and all(s["error"] for s in stops[1:]), bad
        assert person.end["code"] == 1


def test_a_failed_sign_in_asks_again_with_an_error(root, monkeypatch):
    flow = kit.make_flow(root)
    tokens = iter(["falsch", "richtig"])
    person = Person({"openbis": lambda stop, n: {"token": next(tokens)}})
    advancing(monkeypatch, steps.Stop("openbis", "Bitte anmelden.", data={"action": "lesen", "instance": "https://x"}),
              steps.Stop("fertig", "Fertig."))

    def login(instance, token=None, **cred):
        if token == "falsch":
            raise openbis.LoginError("Anmeldung ging nicht (ConnectionError). VPN an?")
        return kit.session(root, lambda *a: {})

    assert run_loop(flow, person, login=login) == 0 and flow.session is not None
    stops = person.stops("openbis")
    assert stops[0]["error"] is None and "Anmeldung ging nicht" in stops[1]["error"]


def test_three_failed_sign_ins_end_with_1_and_the_error_is_a_sentence(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person({"openbis": lambda stop, n: {"user": USER, "password": PASSWORD}})
    advancing(monkeypatch, steps.Stop("openbis", "Bitte anmelden.", data={"action": "lesen", "instance": "https://x"}))

    def login(instance, **cred):                 # a library that is careless with the text of its error
        raise ConnectionError(f"Verbindung zu {instance} mit {cred['password']} gescheitert")

    assert run_loop(flow, person, login=login) == 1
    assert len(person.stops("openbis")) == 3 and flow.session is None
    text = json.dumps(person.sent)
    assert PASSWORD not in text and USER not in text and "ConnectionError" in text


# --------------------------------------------------------------------------------------------
# secrets


def test_no_token_or_password_appears_in_anything_the_worker_sends(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    for credentials in ({"token": TOKEN}, {"user": USER, "password": PASSWORD}):
        shutil.rmtree(root / "projects" / kit.NEW, ignore_errors=True)
        flow = kit.make_flow(root)
        person = Person({"openbis": lambda stop, n, c=credentials: dict(c)})
        got = []

        def login(instance, **cred):
            got.append(dict(cred))
            return kit.session(root, openbis)

        assert run_loop(flow, person, login=login) == 0
        assert got == [credentials]                              # the sign-in did get them
        everything = json.dumps(person.sent, ensure_ascii=False)
        for secret in (TOKEN, USER, PASSWORD):
            assert secret not in everything
        assert "openbis" in {m["kind"] for m in person.stops()}


def test_every_text_goes_through_clean_once_a_session_exists(root, monkeypatch):
    flow = kit.make_flow(root)
    flow.session = openbis.Session(instance="https://x", call=lambda *a: {}, secret=TOKEN)
    person = Person()
    advancing(monkeypatch, steps.Stop("fehler", f"Es ging nicht: {TOKEN}", data={"detail": [f"x {TOKEN}"]}))

    def advance_with_note(f):
        f.notes.append(f"Hinweis {TOKEN}")
        f.ctx.on_event(f"Ereignis {TOKEN}")
        return steps.Stop("fehler", f"Es ging nicht: {TOKEN}", data={"detail": [f"x {TOKEN}"]}, page=Path(f"/p/{TOKEN}"))

    monkeypatch.setattr(steps, "advance", advance_with_note)
    run_loop(flow, person)
    text = json.dumps(person.sent)
    assert TOKEN not in text and text.count("***") >= 5


# --------------------------------------------------------------------------------------------
# the review page of a checkpoint


def test_a_checkpoint_stop_names_the_plain_and_the_embedded_page(root):
    flow = kit.make_flow(root)
    person = Person()
    original = person.recv

    def recv():
        return None if person.stops()[-1]["kind"] == "freigabe" else original()      # the input closes at the first checkpoint

    assert worker.loop(flow, recv, person.send) == 130
    stop = person.stops("freigabe")[0]
    plain, embedded = Path(stop["page"]), Path(stop["embedded_page"])
    assert plain.name == "prd.html" and embedded == flow.ctx.pdir / "review" / "embedded" / "prd.html"
    assert plain.is_file() and embedded.is_file()
    assert "bam-review" in embedded.read_text(encoding="utf-8") and "bam-review" not in plain.read_text(encoding="utf-8")
    assert stop["data"]["shown"] and stop["gate"] == "A"


def test_the_backend_renders_the_embedded_page_to_a_file_and_leaves_the_default_alone(root, tmp_path):
    plain = backend.render_review(root, "synthese", "prd")
    before = plain.read_bytes()
    out = tmp_path / "irgendwo" / "prd.html"
    page = backend.render_review(root, "synthese", "prd", embedded=True, out=out)
    assert page == out and "bam-review" in out.read_text(encoding="utf-8")
    assert plain.read_bytes() == before and b"bam-review" not in before
    assert backend.render_review(root, "synthese", "prd") == plain and plain.read_bytes() == before


# --------------------------------------------------------------------------------------------
# what the core prints


def test_printing_becomes_say_messages_line_by_line():
    messages = []
    out = worker._SayOut(messages.append)
    out.write("Erste Zeile\nZweite")
    out.write(" Zeile\r\n\n")
    out.buffer.write("Über\n".encode("utf-8"))
    print("Dritte", flush=True, file=out)
    out.write("ohne Ende")
    out.finish()
    assert [m["text"] for m in messages] == ["Erste Zeile", "Zweite Zeile", "Über", "Dritte", "ohne Ende"]
    assert all(m["type"] == "say" for m in messages)


def test_printed_lines_are_held_during_the_preparation_and_taken_along_by_a_question():
    messages = []
    out = worker._SayOut(messages.append)
    out.hold()
    print("Das Projekt ist gesperrt.", file=out)
    assert messages == [] and out.take() == ["Das Projekt ist gesperrt."] and out.take() == []
    print("noch eine", file=out)
    out.release()
    assert [m["text"] for m in messages] == ["noch eine"]
    print("danach", file=out)
    assert [m["text"] for m in messages] == ["noch eine", "danach"]


# --------------------------------------------------------------------------------------------
# the real process


def environment(tmp_path: Path, extra_path: str = "") -> dict:
    """An environment in which the worker neither reads the person's settings nor their key store."""
    env = dict(os.environ)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env.update(USERPROFILE=str(home), HOME=str(home), PYTHONPATH=os.pathsep.join(p for p in (str(APP), extra_path) if p),
               PYTHONUTF8="1")
    for key in [k for k in env if "TOKEN" in k.upper() or "API_KEY" in k.upper()]:
        env.pop(key)
    return env


def replay_folder(root: Path, tmp_path: Path) -> Path:
    """Finished results for the tasks, as test_cli's replay folders: the interview is complete after the first question."""
    folder = tmp_path / "replay"
    shutil.copytree(root / "projects" / "synthese", folder, ignore=shutil.ignore_patterns("__pycache__", "status.json*", ".lock"))
    (folder / "ablauf.md").write_text("# Ablauf\n\n| Nr. | Schritt | Was passiert |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n",
                                      encoding="utf-8")
    (folder / "runde.json").write_text(json.dumps({"fertig": True, "schritt": "x", "verstanden": "y", "fragen": []}), encoding="utf-8")
    return folder


class Process:
    def __init__(self, args, env, cwd=None):
        from bam_app.web.runs import venv_direct        # started as the server starts it: the worker's pid is ours
        python, env = venv_direct(sys.executable, env)
        self.proc = subprocess.Popen([python, "-X", "utf8", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, cwd=cwd)
        self.lines: list[dict] = []

    def read(self, until=None) -> dict:
        """Read messages up to the first one of that type (or kind of stop)."""
        while True:
            raw = self.proc.stdout.readline()
            assert raw, "the worker ended without the message " + str(until)
            message = json.loads(raw.decode("utf-8"))               # every line of stdout is a JSON object
            assert isinstance(message, dict)
            self.lines.append(message)
            if until is None or message["type"] == until or message.get("kind") == until:
                return message

    def write(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message).encode("utf-8") + b"\n")
        self.proc.stdin.flush()


def test_the_real_worker_keeps_the_protocol_clean_when_the_core_prints(root, tmp_path):
    kit.new_project(root)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(APP)!r})\n"
        "from bam_app import steps\n"
        "from bam_app.web import worker\n"
        "orig = steps.advance\n"
        "def advance(f):\n"
        "    print('Hallo vom Kern: äöü')\n"
        "    sys.stdout.write('Zeile ohne Ende\\n{\"type\": \"end\"}\\n')\n"      # a print that looks like a protocol line
        "    sys.stdout.flush()\n"
        "    return orig(f)\n"
        "steps.advance = advance\n"
        "sys.exit(worker.main(sys.argv[1:]))\n", encoding="utf-8")
    replay = replay_folder(root, tmp_path)
    p = Process([str(wrapper), "--workspace", str(root), "--replay", str(replay), "--offline", kit.NEW], environment(tmp_path))
    try:
        assert p.read("hello") == {"type": "hello", "project": kit.NEW, "pid": p.proc.pid}
        stop = p.read("stop")
        assert stop["kind"] == "fragen" and stop["data"]["fragen"][0]["id"] == "ablauf"
        says = [m["text"] for m in p.lines if m["type"] == "say"]
        assert "Hallo vom Kern: äöü" in says and "Zeile ohne Ende" in says and '{"type": "end"}' in says
        assert not any(m["type"] == "end" for m in p.lines)
        assert (root / "projects" / kit.NEW / ".lock").is_file()            # the worker holds the lock while it waits
        p.proc.stdin.close()                                                 # the server dies or cancels
        last = p.read("end")
        assert last["code"] == 130 and p.proc.stdout.read() == b""
        assert p.proc.wait(timeout=30) == 130
        assert not (root / "projects" / kit.NEW / ".lock").exists()
    finally:
        p.proc.kill()
        p.proc.stderr.close()


def test_the_real_worker_goes_on_after_an_answer_and_offers_the_review_page(root, tmp_path):
    kit.new_project(root)
    replay = replay_folder(root, tmp_path)
    p = Process(["-m", "bam_app.web.worker", "--workspace", str(root), "--replay", str(replay), "--offline", kit.NEW],
                environment(tmp_path))
    try:
        p.read("fragen")
        p.write({"type": "answer", "seq": 1, "answers": {"ablauf": "Wir wiegen und rühren."}})
        stop = p.read("freigabe")
        assert stop["gate"] == "A" and Path(stop["embedded_page"]).is_file() and Path(stop["page"]).is_file()
        p.write({"type": "answer", "seq": stop["seq"], "text": 5})                             # refused: the same stop again, with an error
        again = p.read("freigabe")
        assert again["error"] and again["gate"] == "A"
        p.proc.stdin.close()
        assert p.read("end")["code"] == 130
    finally:
        p.proc.kill()
        p.proc.stderr.close()


def test_the_real_worker_answers_a_sign_in_while_it_reads_its_input(root, tmp_path):
    """Windows: a DLL that is loaded while the reader thread waits in a read of the stdin pipe waited for that read, for
    ever: the sign-in imports pybis (numpy, pandas) and the run stood at "arbeitet". A sign-in to a port where nothing
    listens has to come back refused within seconds."""
    kit.new_project(root)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(APP)!r})\n"
        "from bam_app import steps\n"
        "from bam_app.web import worker\n"
        "assert 'numpy' not in sys.modules\n"
        "steps.advance = lambda f: steps.Stop('openbis', 'Bitte anmelden', data={'action': 'lesen', "
        "'instance': 'https://127.0.0.1:9'})\n"
        "sys.exit(worker.main(sys.argv[1:]))\n", encoding="utf-8")
    replay = replay_folder(root, tmp_path)
    p = Process([str(wrapper), "--workspace", str(root), "--replay", str(replay), "--offline", kit.NEW], environment(tmp_path))
    watchdog = threading.Timer(120, p.proc.kill)
    watchdog.start()
    try:
        stop = p.read("openbis")
        p.write({"type": "answer", "seq": stop["seq"], "token": "kein-echtes-token"})
        again = p.read("openbis")
        assert again["error"] and "kein-echtes-token" not in json.dumps(again)
        p.proc.stdin.close()
        assert p.read("end")["code"] == 130
    finally:
        watchdog.cancel()
        p.proc.kill()
        p.proc.stderr.close()


def test_the_search_of_the_file_tools_works_while_the_worker_reads_its_input(tmp_path):
    """The search runs in a child process. A child that inherited the stdin pipe on which the reader waits did not
    start: every search of an API model ran into its time limit, and the task ended after 15 rounds without a file."""
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "inventory.json").write_text('{"code": "TESTING_MACHINE"}\n', encoding="utf-8")
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        "import json, sys, threading, time\n"
        f"sys.path.insert(0, {str(APP)!r})\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "from bam_app.providers import file_tools\n"
        "from bam_app.web import worker\n"
        "if __name__ == '__main__':\n"
        "    stream = worker._private_input()\n"
        "    threading.Thread(target=stream.readline, daemon=True).start()\n"
        "    time.sleep(0.5)\n"
        f"    task = SimpleNamespace(workdir=Path({str(tmp_path)!r}))\n"
        "    text, error = file_tools.execute(task, 'suche', {'muster': 'TESTING_MACHINE'})\n"
        "    print(json.dumps([text, error]), flush=True)\n", encoding="utf-8")
    p = subprocess.Popen([sys.executable, "-X", "utf8", str(wrapper)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=environment(tmp_path))
    try:
        text, error = json.loads(p.stdout.readline())      # the pipe stays open: the reader waits the whole time
        assert not error and "TESTING_MACHINE" in text, text
    finally:
        p.kill()
        p.stdin.close()
        p.stderr.close()


def test_the_real_worker_refuses_a_project_that_does_not_exist(root, tmp_path):
    p = Process(["-m", "bam_app.web.worker", "--workspace", str(root), "--replay", str(tmp_path), "--offline", "gibt_es_nicht"],
                environment(tmp_path))
    try:
        assert p.read("hello")["project"] == "gibt_es_nicht"
        end = p.read("end")
        assert end["code"] == 2 and "gibt_es_nicht" in end["text"] and p.proc.wait(timeout=30) == 2
    finally:
        p.proc.kill()
        p.proc.stderr.close()


def test_the_real_worker_asks_before_it_lifts_a_stale_lock(root, tmp_path):
    from test_cli import ended_pid, write_lock

    kit.new_project(root)
    lock = write_lock(root, kit.NEW, ended_pid())
    replay = replay_folder(root, tmp_path)
    p = Process(["-m", "bam_app.web.worker", "--workspace", str(root), "--replay", str(replay), "--offline", kit.NEW],
                environment(tmp_path))
    try:
        ask = p.read("confirm")
        assert ask["id"] == "unlock" and "nicht mehr aktiv" in ask["text"] and ask["text"].rstrip().endswith("(ja/nein)")
        p.write({"type": "confirm", "seq": ask["seq"], "id": "unlock", "ok": False})
        end = p.read("end")
        assert end["code"] == 3 and lock.exists() and p.proc.wait(timeout=30) == 3
    finally:
        p.proc.kill()
        p.proc.stderr.close()


# --------------------------------------------------------------------------------------------
# an answer belongs to the stop it was given for


def senden_stop():
    return steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"})


def test_every_stop_and_confirm_has_a_number_counting_up_from_one(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person({"senden": lambda stop, n: {"link": "kein link"} if n < 2 else {"link": steps.ISSUES + "7"}})
    advancing(monkeypatch, senden_stop(), steps.Stop("fertig", "Fertig."))
    real = steps.sent
    monkeypatch.setattr(steps, "sent", lambda f, link: real(f, link) if "7" not in link else None)
    assert run_loop(flow, person) == 0
    assert [m["seq"] for m in person.sent if m["type"] == "stop"] == [1, 2, 3]       # a re-sent stop is a new message


def test_an_answer_with_another_seq_is_ignored_and_the_worker_keeps_waiting(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()
    advancing(monkeypatch, senden_stop(), steps.Stop("fertig", "Fertig."))
    sent = []
    monkeypatch.setattr(steps, "sent", lambda f, link: sent.append(link))
    queued = [{"type": "answer", "seq": 99, "link": steps.ISSUES + "1"}, {"type": "answer", "link": steps.ISSUES + "2"},
              {"type": "answer", "seq": "1", "link": steps.ISSUES + "3"}, {"type": "answer", "seq": True, "link": steps.ISSUES + "4"},
              {"type": "answer", "seq": 0, "link": steps.ISSUES + "5"}, {"type": "answer", "seq": 1, "link": steps.ISSUES + "7"}]
    assert worker.loop(flow, lambda: queued.pop(0) if queued else None, person.send) == 0
    assert sent == [steps.ISSUES + "7"]                       # only the one with the right seq counts
    assert len(person.stops("senden")) == 1 and person.stops("senden")[0]["error"] is None     # no refused try, no error


def test_a_confirmation_for_another_plan_is_refused_and_a_refusal_needs_no_plan(root, monkeypatch):
    flow = kit.make_flow(root)
    flow.session = openbis.Session(instance="https://x", call=lambda *a: {})
    stop = steps.Stop("openbis", "Anlegen?", data={"action": "anlegen", "instance": "https://x", "confirm": True, "plan": "plan-A"})
    answers = iter([{"confirm": True, "plan": "plan-B"}, {"confirm": True}, {"confirm": True, "plan": "plan-A"}])
    person = Person({"openbis/confirm": lambda s, n: next(answers)})
    advancing(monkeypatch, stop, steps.Stop("fertig", "Fertig."))
    assert run_loop(flow, person) == 0 and flow.confirm_apply == "plan-A"
    errors = [s["error"] for s in person.stops("openbis")]
    assert errors[0] is None and "anderen Plan" in errors[1] and "anderen Plan" in errors[2] and len(errors) == 3

    flow = kit.make_flow(root)
    flow.session = openbis.Session(instance="https://x", call=lambda *a: {})
    person = Person({"openbis/confirm": lambda s, n: {"confirm": False}})
    advancing(monkeypatch, stop)
    assert run_loop(flow, person) == 1 and flow.confirm_apply is False and len(person.stops("openbis")) == 1


def test_a_stop_that_is_too_big_to_send_ends_the_run_with_a_sentence_naming_the_kind(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()
    advancing(monkeypatch, steps.Stop("fragen", "?", data={"fragen": [{"id": "a", "frage": "x" * (worker.MAX_LINE + 10)}]}))
    assert run_loop(flow, person) == 1
    assert "fragen" in person.end["text"] and "mehr Text geliefert" in person.end["text"] and not person.stops()


def test_a_lone_surrogate_in_a_text_does_not_end_the_run(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person()
    bad = "Datei \udcff.txt"

    def advance(f):
        f.notes.append(bad)
        f.ctx.on_event(bad)
        return steps.Stop("fertig", bad, data={bad: [bad]}, page=Path(bad))

    monkeypatch.setattr(steps, "advance", advance)
    assert run_loop(flow, person) == 0
    for message in person.sent:
        json.dumps(message, ensure_ascii=False).encode("utf-8")           # every message can be written as UTF-8
    assert any("Datei ?.txt" in json.dumps(m, ensure_ascii=False) for m in person.sent)


def test_the_emitter_writes_a_surrogate_and_cuts_a_text_that_is_too_long():
    import io

    stream = io.BytesIO()
    emit = worker._Emitter(stream)
    emit({"type": "say", "text": "a \udcff b"})
    emit({"type": "say", "text": "x" * (worker.MAX_LINE * 2)})
    first, second = [json.loads(x) for x in stream.getvalue().decode("utf-8").splitlines()]
    assert first["text"] == "a ? b" and len(second["text"]) == worker.SAY_LIMIT


def link(path: Path, target: Path) -> None:
    """A junction (Windows, needs no privilege) or a symbolic link."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)
    else:
        os.symlink(target, path, target_is_directory=True)


@pytest.mark.parametrize("planted", ["review", "embedded"])
def test_no_embedded_page_is_written_through_a_link(root, tmp_path, planted):
    flow = kit.make_flow(root)
    outside = tmp_path / "draussen"
    outside.mkdir()
    review = flow.ctx.pdir / "review"
    if planted == "review":
        link(review, outside)
    else:
        review.mkdir()
        link(review / "embedded", outside)
    person = Person()
    original = person.recv

    def recv():
        return None if person.stops()[-1]["kind"] == "freigabe" else original()

    worker.loop(flow, recv, person.send)
    stop = person.stops("freigabe")[0]
    assert stop["embedded_page"] is None and stop["page"]
    assert not [p for p in outside.rglob("*") if p.is_file() and "embedded" in p.name or
                (p.is_file() and p.suffix == ".html" and "bam-review" in p.read_text(encoding="utf-8"))]
    assert any(m["type"] == "say" and "Verknüpfung" in m["text"] for m in person.sent)


# --------------------------------------------------------------------------------------------
# no variable of openBIS or pybis


def test_scrub_environment_removes_every_openbis_and_pybis_variable(monkeypatch):
    for key in ("OPENBIS_TOKEN", "openbis_url", "My_Pybis_Thing", "PYBIS_HOME"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setenv("BAM_ANDERES", "bleibt")
    worker.scrub_environment()
    assert not [k for k in os.environ if "OPENBIS" in k.upper() or "PYBIS" in k.upper()]
    assert os.environ["BAM_ANDERES"] == "bleibt"


def test_the_real_worker_starts_without_the_openbis_variables(root, tmp_path):
    kit.new_project(root)
    wrapper = tmp_path / "env_wrapper.py"
    wrapper.write_text(
        "import os, sys\n"
        f"sys.path.insert(0, {str(APP)!r})\n"
        "from bam_app.web import worker\n"
        "def fake(a, out, emit, reader, seq=None):\n"
        "    return 0, ','.join(sorted(k for k in os.environ if 'OPENBIS' in k.upper() or 'PYBIS' in k.upper())) or 'keine'\n"
        "worker._prepare_and_run = fake\n"
        "sys.exit(worker.main(sys.argv[1:]))\n", encoding="utf-8")
    env = environment(tmp_path)
    env.update(OPENBIS_TOKEN="geheim-token", openbis_extra="x", PYBIS_X="y")
    p = Process([str(wrapper), "--workspace", str(root), "--offline", kit.NEW], env)
    try:
        p.read("hello")
        assert p.read("end")["text"] == "keine"
    finally:
        p.proc.kill()
        p.proc.stderr.close()


def test_a_user_and_password_reach_login_unchanged(root, monkeypatch):
    flow = kit.make_flow(root)
    person = Person({"openbis": lambda stop, n: {"user": USER, "password": PASSWORD}})
    advancing(monkeypatch, steps.Stop("openbis", "Bitte anmelden.", data={"action": "lesen", "instance": "https://x"}),
              steps.Stop("fertig", "Fertig."))
    got = []

    def login(instance, **cred):
        got.append((instance, cred))
        return kit.session(root, lambda *a: {})

    assert run_loop(flow, person, login=login) == 0
    assert got == [("https://x", {"user": USER, "password": PASSWORD})]


# --------------------------------------------------------------------------------------------
# the consent through the real preparation code (no --replay)


class AskedReader:
    """The server side of the preparation: answers every confirm with `ok` (by its seq), then closes the input."""

    interrupt_ok = False

    def __init__(self, sent: list, ok: bool):
        self.sent, self.ok = sent, ok

    def check(self):
        pass

    def recv(self):
        last = self.sent[-1]
        if last["type"] == "confirm":
            return {"type": "confirm", "id": last["id"], "seq": last["seq"], "ok": self.ok}
        return None


def test_the_consent_is_asked_once_a_refusal_ends_with_1_and_an_agreement_is_remembered(root, monkeypatch):
    import argparse

    from bam_app import __main__ as app_main
    from bam_app.providers.fake import FakeProvider

    kit.new_project(root)
    pdir = root / "projects" / kit.NEW
    provider = FakeProvider(lambda task: None)
    monkeypatch.setattr(app_main, "_provider", lambda ws, a, division, prof: (provider, 0))
    args = argparse.Namespace(workspace=root, name=kit.NEW, provider=None, replay=None, offline=True)

    def run(ok):
        sent = []
        out = worker._SayOut(sent.append)
        out.hold()
        monkeypatch.setattr(sys, "stdout", out)                       # as in the worker: what the core prints goes to the out object
        code, text = worker._prepare_and_run(args, out, sent.append, AskedReader(sent, ok), worker.Sequence())
        return code, text, sent

    code, text, sent = run(False)                                      # the person says no
    asked = [m for m in sent if m["type"] == "confirm"]
    assert code == 1 and len(asked) == 1 and asked[0]["id"] == "consent" and asked[0]["seq"] == 1
    assert "Einverstanden?" in asked[0]["text"] and "gehen bei der Arbeit an den KI-Anbieter" in asked[0]["text"]
    assert provider.calls == [] and not any(m["type"] in ("working", "stop") for m in sent)
    assert not (State.load(pdir) or State.new(pdir)).data.get("disclosed")
    assert not (pdir / ".lock").exists()

    code, text, sent = run(True)                                       # agreed: asked once, the run starts (then the input ends)
    assert [m["id"] for m in sent if m["type"] == "confirm"] == ["consent"] and any(m["type"] == "stop" for m in sent)
    assert code == 130 and State.load(pdir).data["disclosed"]

    code, text, sent = run(True)                                       # remembered: not asked again
    assert not [m for m in sent if m["type"] == "confirm"] and any(m["type"] == "stop" for m in sent)


# --------------------------------------------------------------------------------------------
# a restarted run has other numbers; a cancel during the preparation never interrupts the lock


def test_the_numbers_count_on_from_the_first_one_given():
    seq = worker.Sequence(first=777)
    assert [seq.next(), seq.next()] == [777, 778] and worker.Sequence().next() == 1


def test_the_real_worker_counts_from_the_first_seq_and_refuses_nonsense(root, tmp_path):
    kit.new_project(root)
    replay = replay_folder(root, tmp_path)
    base = ["-m", "bam_app.web.worker", "--workspace", str(root), "--replay", str(replay), "--offline"]
    p = Process(base + ["--first-seq", "424242", kit.NEW], environment(tmp_path))
    try:
        assert p.read("fragen")["seq"] == 424242
    finally:
        p.proc.kill()
        p.proc.stderr.close()
    for bad in ("0", "-3", "abc", "1.5"):
        q = Process(base + ["--first-seq", bad, kit.NEW], environment(tmp_path))
        try:
            assert q.proc.wait(timeout=60) == 2, bad                     # argparse: nothing was started
        finally:
            q.proc.stderr.close()
            q.proc.kill()


def waited(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_closed_input_during_the_preparation_only_sets_the_flag(monkeypatch):
    import _thread
    import io

    interrupts = []
    monkeypatch.setattr(_thread, "interrupt_main", lambda *a: interrupts.append(1))
    monkeypatch.setattr(worker, "GRACE_SECONDS", 10**6)                  # the backstop must not fire in a test
    reader = worker._Input(io.BytesIO(b""))
    waited(lambda: reader.cancelled)
    time.sleep(0.2)
    assert interrupts == []
    with pytest.raises(worker.Cancelled):
        reader.check()


def test_a_closed_input_while_the_loop_runs_interrupts_the_step(monkeypatch):
    import _thread

    interrupts = []
    monkeypatch.setattr(_thread, "interrupt_main", lambda *a: interrupts.append(1))
    monkeypatch.setattr(worker, "GRACE_SECONDS", 10**6)
    read_end, write_end = os.pipe()
    reader = worker._Input(os.fdopen(read_end, "rb"))
    reader.interrupt_ok = True
    os.close(write_end)
    waited(lambda: interrupts)
    assert reader.cancelled


class CancelAt:
    """The input of a preparation that closes at the n-th check."""
    interrupt_ok = False

    def __init__(self, n):
        self.n, self.calls = n, 0

    def check(self):
        self.calls += 1
        if self.calls >= self.n:
            raise worker.Cancelled

    def recv(self):
        return None


@pytest.mark.parametrize("n", [1, 2, 3])
def test_the_preparation_leaves_with_a_cancel_at_each_of_its_points_and_lets_the_lock_go(root, tmp_path, monkeypatch, n):
    import argparse

    kit.new_project(root)
    replay = tmp_path / "leer"
    replay.mkdir()
    args = argparse.Namespace(workspace=root, name=kit.NEW, provider=None, replay=replay, offline=True)
    sent = []
    out = worker._SayOut(sent.append)
    out.hold()
    reader = CancelAt(n)
    with pytest.raises(worker.Cancelled):
        worker._prepare_and_run(args, out, sent.append, reader, worker.Sequence())
    assert reader.calls == n and not (root / "projects" / kit.NEW / ".lock").exists()
    assert not any(m["type"] in ("working", "stop") for m in sent)       # the loop never started
