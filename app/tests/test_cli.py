import kit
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


def test_run_without_a_provider_explains_what_is_missing(root, capsys):
    assert main(["--workspace", str(root), "run", "synthese"]) == 2
    assert "--replay" in capsys.readouterr().out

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
