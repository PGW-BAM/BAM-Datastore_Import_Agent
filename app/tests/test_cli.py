import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import kit
import pytest
import yaml

from bam_app import cli, steps
from bam_app.__main__ import main


def scripted(answers):
    """ask() that answers by what the question contains; fails on an unexpected question."""
    asked = []

    def ask(prompt):
        asked.append(prompt)
        for key, answer in answers:
            if key in prompt:
                return answer
        raise AssertionError(f"unexpected question: {prompt}")

    return ask, asked


def test_terminal_loop_runs_the_whole_workflow(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root)
    ask, asked = scripted([("Link des Issues", steps.ISSUES + "42"), ("(ja/nein)", "ja"), ("", "Antwort")])

    def approve(prompt):
        """Approvals name the checkpoint, e.g. „A freigegeben“: take the letter from the prompt."""
        return f"{prompt.split('„')[1][0]} freigegeben" if "freigegeben“ oder" in prompt else ask(prompt)

    said = []
    code = cli.loop(flow, ask=approve, say=said.append, login=lambda instance: kit.session(root, openbis))
    assert code == 0 and flow.ctx.state.gate("E") == "freigegeben"
    assert "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples
    assert any("Prüfseite:" in line for line in said) and any("(ja/nein)" in q for q in asked)


def test_declined_confirmation_creates_nothing(root, openbis, monkeypatch):
    kit.spec_stub(monkeypatch, root)
    flow = kit.make_flow(root, session=kit.session(root, openbis))
    kit.drive(flow, stop_at="E")
    assert steps.decide(flow, "E", "E freigegeben") is None
    code = cli.loop(flow, ask=lambda prompt: "nein", say=lambda line: None, login=None)
    assert code == 1 and "/TEST_SPACE/AG_NANO/AG-01" not in openbis.samples


def test_new_command_creates_a_project(root, capsys):
    code = main(["--workspace", str(root), "new", "korrosion", "--title", "Korrosionsversuche", "--title-en", "Corrosion tests",
                 "--division", "FB 0.0", "--instance", "https://playground.datastore.bam.de", "--space", "anna",
                 "--project", "korrosion", "--inventory", "/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN"])
    cfg = yaml.safe_load((root / "projects" / "korrosion" / "project.yaml").read_text(encoding="utf-8"))
    assert code == 0 and cfg["space"] == "ANNA" and "korrosion" in capsys.readouterr().out


NEW = ["--title", "Korrosionsversuche", "--title-en", "Corrosion tests", "--division", "FB 0.0",
       "--instance", "https://playground.datastore.bam.de", "--space", "anna", "--project", "korrosion"]


def test_new_command_refuses_with_a_sentence_not_a_traceback(root, capsys):
    """A name the app does not accept, a project that exists, details that do not fit: code 2 and what is wrong."""
    assert main(["--workspace", str(root), "new", "Fb Falsch", *NEW]) == 2
    out = capsys.readouterr().out
    assert "Fb Falsch" in out and "Kleinbuchstaben" in out and not (root / "projects" / "Fb Falsch").exists()

    assert main(["--workspace", str(root), "new", "korrosion", *NEW]) == 0
    capsys.readouterr()
    assert main(["--workspace", str(root), "new", "korrosion", *NEW]) == 2
    assert "gibt es schon" in capsys.readouterr().out

    bad = [("ftp://x" if a == "https://playground.datastore.bam.de" else a) for a in NEW]
    assert main(["--workspace", str(root), "new", "zweites", *bad]) == 2
    assert "passen nicht" in capsys.readouterr().out and not (root / "projects" / "zweites").exists()


def test_run_with_an_unknown_provider_is_refused(root):
    with pytest.raises(SystemExit):
        main(["--workspace", str(root), "run", "synthese", "--provider", "gibt_es_nicht"])


def test_size_command_moves_the_class_and_records_the_deviation(root, capsys):
    from bam_app.state import State

    pdir = root / "projects" / "synthese"
    s = State.load(pdir) or State.new(pdir)
    s.data["size"] = {"class": "klein", "measured": "klein", "set_by": "app"}
    s.save()
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "viele Varianten"]) == 0
    s = State.load(pdir)
    assert s.data["size"]["class"] == "mittel" and s.data["size"]["set_by"] == "person"
    assert s.data["deviations"][-1]["chosen"] == "mittel" and s.data["deviations"][-1]["reason"] == "viele Varianten"
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "noch mehr"]) == 2
    assert State.load(pdir).data["size"]["class"] == "mittel" and "eine Klasse" in capsys.readouterr().out


def test_a_workspace_gets_an_ignore_file_once(tmp_path):
    from bam_app.__main__ import ensure_ignore

    ensure_ignore(tmp_path)
    assert ".work/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    (tmp_path / ".gitignore").write_text("eigene Regeln\n", encoding="utf-8")
    ensure_ignore(tmp_path)
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == "eigene Regeln\n"

def test_a_project_that_does_not_exist_is_named_not_a_traceback(root, capsys):
    assert main(["--workspace", str(root), "run", "gibt_es_nicht", "--offline"]) == 2
    assert main(["--workspace", str(root), "size", "gibt_es_nicht", "größer", "--reason", "x"]) == 2
    out = capsys.readouterr().out
    assert out.count("gibt_es_nicht") == 2 and "synthese" in out

def test_a_failed_sign_in_is_a_message_not_a_traceback(root):
    from bam_app import openbis

    flow = kit.make_flow(root)
    ask, _ = scripted([("", "Antwort")])

    def answer(prompt):
        return f"{prompt.split('„')[1][0]} freigegeben" if "freigegeben“ oder" in prompt else ask(prompt)

    def login(instance):
        raise openbis.LoginError("Anmeldung ging nicht (ConnectionError). VPN an?")

    said = []
    assert cli.loop(flow, ask=answer, say=said.append, login=login) == 1
    assert any("Anmeldung ging nicht" in line for line in said) and flow.session is None


def test_an_unexpected_error_is_called_a_defect_of_the_app(root, monkeypatch):
    flow = kit.make_flow(root)
    stop = steps.Stop("fehler", "Der Ablauf ist an einem unerwarteten Fehler gescheitert.", data={"unexpected": True})
    monkeypatch.setattr(steps, "advance", lambda f: stop)
    said = []
    assert cli.loop(flow, ask=lambda prompt: (_ for _ in ()).throw(AssertionError(prompt)), say=said.append) == 1
    assert any("Das ist ein Fehler der App, nicht Ihrer Eingaben." in line and "der Stand des Projekts ist gespeichert" in line
               for line in said)


APP = Path(__file__).resolve().parents[1]


def test_the_program_starts_from_the_command_line():
    r = subprocess.run([sys.executable, "-m", "bam_app", "--help"], cwd=APP, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0 and "new" in r.stdout and "run" in r.stdout
    r = subprocess.run([sys.executable, "-m", "bam_app", "gibt-es-nicht"], cwd=APP, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 2


def ended_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def write_lock(root, name, pid, host=None):
    path = root / "projects" / name / ".lock"
    path.write_text(json.dumps({"user": "anna", "since": "2026-11-24T10:00:00", "pid": pid,
                                "host": host or socket.gethostname(), "token": "t"}), encoding="utf-8")
    return path


def test_a_lock_is_stale_only_when_this_machine_and_a_process_that_ended(root):
    from bam_app.workspace import Workspace

    ws = Workspace(root)
    write_lock(root, "synthese", ended_pid())
    assert ws.lock_is_stale("synthese")
    write_lock(root, "synthese", os.getpid())
    assert not ws.lock_is_stale("synthese")
    write_lock(root, "synthese", ended_pid(), host="anderer-rechner-" + socket.gethostname())
    assert not ws.lock_is_stale("synthese")
    (root / "projects" / "synthese" / ".lock").write_text("kein json", encoding="utf-8")
    assert not ws.lock_is_stale("synthese")
    (root / "projects" / "synthese" / ".lock").unlink()
    assert not ws.lock_is_stale("synthese")


def question_then_eof(answer):
    """ask(): answers the question about the lock, and ends the input at any other question."""
    def ask(prompt):
        if "Sperre aufheben" in prompt:
            return answer
        raise EOFError
    return ask


def test_a_left_behind_lock_is_lifted_only_when_the_person_says_yes(root, tmp_path, capsys):
    kit.new_project(root)
    (tmp_path / "replay").mkdir()
    argv = ["--workspace", str(root), "run", "neu", "--replay", str(tmp_path / "replay"), "--offline"]
    lock = write_lock(root, "neu", ended_pid())
    assert main(argv, ask=question_then_eof("nein")) == 3
    out = capsys.readouterr().out
    assert lock.exists() and "nicht mehr aktiv" in out and f" auf {socket.gethostname()} seit " in out
    # yes: the lock is lifted, the run goes on up to the first question (where the input ends) and lets the lock go
    assert main(argv, ask=question_then_eof("ja")) == 130
    assert not lock.exists() and "Abgebrochen. Der Stand des Projekts ist gespeichert" in capsys.readouterr().out


def test_a_lock_of_a_running_process_is_not_offered_for_lifting(root, capsys):
    lock = write_lock(root, "synthese", os.getpid())
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "x"],
                ask=lambda prompt: pytest.fail(prompt)) == 3
    out = capsys.readouterr().out
    assert lock.exists() and "projects/synthese/.lock löschen" in out


def test_size_goes_on_after_a_stale_lock_is_lifted(root):
    from bam_app.state import State

    pdir = root / "projects" / "synthese"
    s = State.load(pdir) or State.new(pdir)
    s.data["size"] = {"class": "klein", "measured": "klein", "set_by": "app"}
    s.save()
    lock = write_lock(root, "synthese", ended_pid())
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "x"], ask=lambda prompt: "ja") == 0
    assert not lock.exists() and State.load(pdir).data["size"]["class"] == "mittel"


@pytest.mark.parametrize("interrupt", [EOFError, KeyboardInterrupt])
def test_an_interrupted_run_ends_with_a_sentence_and_lets_the_lock_go(root, tmp_path, capsys, interrupt):
    kit.new_project(root)

    def ask(prompt):
        raise interrupt

    code = main(["--workspace", str(root), "run", "neu", "--replay", str(tmp_path), "--offline"], ask=ask)
    out = capsys.readouterr().out
    assert code == 130 and "Abgebrochen. Der Stand des Projekts ist gespeichert; weiter mit: python -m bam_app" in out
    assert not (root / "projects" / "neu" / ".lock").exists()


def advancing(monkeypatch, *stops):
    seen = iter(stops)
    monkeypatch.setattr(steps, "advance", lambda f: next(seen))


def test_a_sign_in_that_the_call_cannot_make_is_said_not_a_type_error(root, monkeypatch):
    flow = kit.make_flow(root)
    advancing(monkeypatch, steps.Stop("openbis", "Bitte anmelden.", data={"action": "lesen", "instance": "https://x"}))
    said = []
    assert cli.loop(flow, ask=lambda p: pytest.fail(p), say=said.append, login=None) == 1
    assert any("keine Möglichkeit dazu" in line for line in said)


def test_an_openbis_stop_that_asks_for_nothing_ends_the_loop(root, monkeypatch):
    flow = kit.make_flow(root)
    flow.session = object()
    calls = []
    monkeypatch.setattr(steps, "advance",
                        lambda f: calls.append(1) or steps.Stop("openbis", "Nichts zu tun.", data={"action": "pruefen"}))
    said = []
    assert cli.loop(flow, ask=lambda p: pytest.fail(p), say=said.append) == 1
    assert len(calls) == 1 and any("Nichts zu tun." in line for line in said)


def test_a_mistyped_issue_link_is_asked_for_again(root, monkeypatch):
    flow = kit.make_flow(root)
    advancing(monkeypatch, steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"}),
              steps.Stop("fertig", "Fertig."))
    links = iter(["kein link", steps.ISSUES + "7"])
    sent, said = [], []

    def fake_sent(f, link):
        if "7" not in link:
            raise ValueError("Das ist kein Link auf ein Issue")
        sent.append(link)

    monkeypatch.setattr(steps, "sent", fake_sent)
    assert cli.loop(flow, ask=lambda p: next(links), say=said.append) == 0
    assert sent == [steps.ISSUES + "7"] and any("kein Link" in line for line in said)


def test_three_wrong_issue_links_end_the_loop(root, monkeypatch):
    flow = kit.make_flow(root)
    advancing(monkeypatch, steps.Stop("senden", "Senden.", data={"issue": "i", "mail": "m", "url": "u"}))
    asked = []
    assert cli.loop(flow, ask=lambda p: asked.append(p) or "x", say=lambda s: None) == 1
    assert len(asked) == 3


def test_a_wrong_choice_of_the_model_project_is_asked_for_again(root, monkeypatch):
    flow = kit.make_flow(root)
    found = [{"project": "synthese", "title": "Synthese", "name_de": "Silber"}]
    advancing(monkeypatch, steps.Stop("vorprojekt", "Vorbild?", data={"precedents": found}), steps.Stop("fertig", "Fertig."))
    answers = iter(["7", "abc", "1", ""])
    chosen, said = [], []
    monkeypatch.setattr(steps, "choose_precedent", lambda f, *args: chosen.append(args))
    assert cli.loop(flow, ask=lambda p: next(answers), say=said.append) == 0
    assert chosen == [("synthese", "adopt", "")]
    assert sum("Bitte eine Nummer aus der Liste" in line for line in said) == 2


def test_three_wrong_choices_of_the_model_project_end_the_loop(root, monkeypatch):
    flow = kit.make_flow(root)
    found = [{"project": "synthese", "title": "Synthese", "name_de": "Silber"}]
    advancing(monkeypatch, steps.Stop("vorprojekt", "Vorbild?", data={"precedents": found}))
    monkeypatch.setattr(steps, "choose_precedent", lambda f, *args: pytest.fail("nothing was chosen"))
    asked = []
    assert cli.loop(flow, ask=lambda p: asked.append(p) or "0", say=lambda s: None) == 1
    assert len(asked) == 3


@pytest.mark.parametrize("pid", [2**40, 0, -5, "abc", None, True, 1.5])
def test_a_damaged_lock_file_counts_as_held_without_an_error(root, pid):
    from bam_app.workspace import Workspace

    write_lock(root, "synthese", pid)
    assert Workspace(root).lock_is_stale("synthese") is False


def test_the_lock_message_names_the_machine(root, capsys):
    path = write_lock(root, "synthese", os.getpid(), host="rechner-17")
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "x"], ask=lambda p: pytest.fail(p)) == 3
    assert "von anna auf rechner-17 seit 2026-11-24T10:00:00" in capsys.readouterr().out
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["host"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert main(["--workspace", str(root), "size", "synthese", "größer", "--reason", "x"], ask=lambda p: pytest.fail(p)) == 3
    assert "auf unbekannt seit" in capsys.readouterr().out
