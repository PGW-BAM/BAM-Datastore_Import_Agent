"""Jobs in child processes: one at a time per action, time limits, the whole tree on time-out, results that expire,
GET /auftrag/<id>, argument lists without secrets, and the child modules probe.py and pick_folder.py themselves."""

from __future__ import annotations

import json
import subprocess

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from bam_app.web import jobs, probe, pick_folder                      # noqa: E402
from web_fakes import FakeRunner, app_with_fakes, no_real_children     # noqa: E402,F401
from web_kit import Clock, url                                         # noqa: E402

MARKER = "sk-MARKER-geheim-0123456789"
REAL_CALL = jobs.ProcessRunner.__call__          # kept before the guard replaces it; called only with a fake popen


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


class Later:
    """background() that keeps the work until the test runs it."""

    def __init__(self):
        self.waiting = []

    def __call__(self, work):
        self.waiting.append(work)

    def run(self):
        while self.waiting:
            self.waiting.pop(0)()


def manager(answers=None, clock=None):
    later, runner = Later(), FakeRunner(answers)
    return jobs.Jobs(runner=runner, clock=clock or Clock(), background=later, python="py"), later, runner


def test_the_argument_lists_name_only_the_action_and_a_provider():
    m, later, runner = manager()
    m.start("probe_all")
    m.start("models", "api_openai")
    m.start("try", "vibe_cli")
    m.start("pick_folder", "D:\\Arbeit")
    later.run()
    assert [a for a, _ in runner.calls] == [
        ["py", "-X", "utf8", "-m", "bam_app.web.probe", "probe_all"],
        ["py", "-X", "utf8", "-m", "bam_app.web.probe", "models", "api_openai"],
        ["py", "-X", "utf8", "-m", "bam_app.web.probe", "try", "vibe_cli"],
        ["py", "-X", "utf8", "-m", "bam_app.web.pick_folder", "D:\\Arbeit"]]
    assert [limit for _, limit in runner.calls] == [60.0, 30.0, 240.0, 300.0]


@pytest.mark.parametrize("action,args", [("models", ()), ("models", ("evil --key " + MARKER,)), ("try", ("api_openai", "x")),
                                         ("probe_all", ("x",)), ("rm", ()), ("pick_folder", ("a", "b"))])
def test_nothing_else_can_reach_a_command_line(action, args):
    m, later, runner = manager()
    with pytest.raises(ValueError):
        m.start(action, *args)
    assert runner.calls == [] and later.waiting == []


def test_one_job_per_action_at_a_time():
    m, later, runner = manager()
    first = m.start("models", "api_openai")
    assert m.start("models", "api_openai") == first             # the same one again
    with pytest.raises(jobs.Busy):
        m.start("models", "api_anthropic")                      # another of the same action waits
    other = m.start("probe_all")                                # another action may run beside it
    assert other != first and m.running()
    later.run()
    assert not m.running() and len(runner.calls) == 2
    assert m.start("models", "api_anthropic") != first          # after the end a new one starts


def test_results_are_kept_ten_minutes_and_then_gone():
    clock = Clock()
    m, later, runner = manager({"probe_all": {"ok": True, "providers": {}}}, clock)
    job_id = m.start("probe_all")
    later.run()
    assert m.get(job_id).status == "done" and m.get(job_id).result["ok"] is True
    clock.now += 599
    assert m.get(job_id) is not None
    clock.now += 2
    assert m.get(job_id) is None and m.latest("probe_all") is None


def test_a_bad_or_late_answer_becomes_a_sentence():
    m, later, runner = manager({"probe_all": jobs.Outcome(0, "kein json"), "models api_openai": jobs.Outcome(None, timed_out=True)})
    a, b = m.start("probe_all"), m.start("models", "api_openai")
    later.run()
    assert m.get(a).result["ok"] is False and "Protokolldatei" in m.get(a).result["sentence"]
    assert m.get(b).result["ok"] is False and "zu lange" in m.get(b).result["sentence"]


def test_a_runner_that_raises_does_not_break_the_server():
    def broken(argv, timeout):
        raise RuntimeError(MARKER)
    m = jobs.Jobs(runner=broken, clock=Clock(), background=lambda w: w(), python="py")
    job = m.get(m.start("probe_all"))
    assert job.status == "done" and MARKER not in json.dumps(job.result)


class FakeProc:
    def __init__(self, ends_after=None):
        self.polls, self.ends_after, self.returncode, self.pid = 0, ends_after, None, 4711

    def poll(self):
        self.polls += 1
        if self.ends_after is not None and self.polls >= self.ends_after:
            self.returncode = 0
        return self.returncode


def test_the_time_limit_ends_the_whole_tree(monkeypatch):
    clock, stopped, started = Clock(), [], []
    proc = FakeProc()

    def popen(argv, **kw):
        started.append((argv, kw))
        kw["stdout"].write(json.dumps({"ok": True}).encode())
        return proc

    def tick(_):
        clock.now += 10
    monkeypatch.setattr(jobs.time, "sleep", tick)
    monkeypatch.setattr(jobs.base, "kill_with_me", lambda p: None)
    runner = jobs.ProcessRunner(popen=popen, stop_tree=stopped.append, clock=clock, poll=0)
    outcome = REAL_CALL(runner, ["py", "-m", "x"], 30)          # everything that touches the system is fake
    assert outcome.timed_out and stopped == [proc]
    argv, kw = started[0]
    assert kw["stdin"] == subprocess.DEVNULL and kw["env"] is not None and "shell" not in kw
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        assert kw["creationflags"] & subprocess.CREATE_NO_WINDOW


def test_a_child_that_ends_in_time_gives_its_answer(monkeypatch):
    stopped = []

    def popen(argv, **kw):
        kw["stdout"].write(json.dumps({"ok": True, "x": 1}).encode())
        return FakeProc(ends_after=2)
    monkeypatch.setattr(jobs.time, "sleep", lambda s: None)
    monkeypatch.setattr(jobs.base, "kill_with_me", lambda p: None)
    outcome = REAL_CALL(jobs.ProcessRunner(popen=popen, stop_tree=stopped.append, poll=0), ["py"], 30)
    assert outcome.code == 0 and json.loads(outcome.stdout) == {"ok": True, "x": 1} and stopped == []


def test_pythonw_is_replaced_by_the_console_python_beside_it(tmp_path, monkeypatch):
    (tmp_path / "pythonw.exe").write_bytes(b"")
    (tmp_path / "python.exe").write_bytes(b"")
    monkeypatch.setattr(jobs.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert jobs.python_for_children() == str(tmp_path / "python.exe")


# --- GET /auftrag/<id> ---------------------------------------------------------------------------------------------

def test_a_page_polls_a_job_and_an_unknown_id_is_404(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, {"probe_all": {"ok": True, "providers": {}, "problems": []}})
    job_id = app.state.jobs.start("probe_all")
    r = c.get(url(app, f"/auftrag/{job_id}"))
    assert r.status_code == 200 and r.json()["status"] == "done" and r.json()["result"]["ok"] is True
    assert r.headers["cache-control"] == "no-store"
    assert c.get(url(app, "/auftrag/gibt-es-nicht")).status_code == 404


def test_a_running_job_says_so_with_its_time(tmp_path):
    from bam_app.web import views_ki
    clock = Clock()
    app, c, token, runner = app_with_fakes(tmp_path, clock=clock)
    later = Later()
    app.state.jobs = jobs.Jobs(runner=runner, clock=clock, background=later, python="py",
                               on_done=views_ki.remember_models(app))
    job_id = app.state.jobs.start("try", "api_openai")
    clock.now += 12
    body = c.get(url(app, f"/auftrag/{job_id}")).json()
    assert body == {"status": "running", "elapsed": 12}


def test_the_job_route_needs_a_session(tmp_path):
    from fastapi.testclient import TestClient
    app, c, token, runner = app_with_fakes(tmp_path)
    job_id = app.state.jobs.start("probe_all")
    assert TestClient(app, base_url="http://127.0.0.1:8765").get(url(app, f"/auftrag/{job_id}")).status_code == 401


# --- the child modules ---------------------------------------------------------------------------------------------

def test_the_probe_child_prints_one_json_object_and_nothing_else(monkeypatch, capsys):
    def noisy(argv):
        print("Ausgabe eines Anbieters")              # must not reach stdout
        return {"ok": True, "providers": {}}
    monkeypatch.setattr(probe, "run", noisy)
    assert probe.main(["probe_all"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) == {"ok": True, "providers": {}} and out.count("\n") == 1
    assert "Ausgabe eines Anbieters" in err


def test_the_probe_child_says_only_the_class_of_an_exception(monkeypatch, capsys):
    def broken(argv):
        raise RuntimeError(MARKER)
    monkeypatch.setattr(probe, "run", broken)
    probe.main(["probe_all"])
    out, _ = capsys.readouterr()
    assert MARKER not in out and json.loads(out)["ok"] is False and "RuntimeError" in out


def test_probe_all_in_the_child_reports_states_and_settings_problems(monkeypatch):
    from bam_app.providers import registry
    from bam_app.providers.base import Probe
    monkeypatch.setattr(registry, "probe_all", lambda cfg: {"vibe_cli": Probe(True, "bereit", "ok", "2.30.0")})
    result = probe.run(["probe_all"])
    assert result["providers"]["vibe_cli"] == {"ready": True, "state": "bereit", "version": "2.30.0", "detail": "ok"}
    assert result["problems"] == []


def test_the_model_list_in_the_child_names_the_endpoint(monkeypatch, keys):
    from bam_app import settings
    from bam_app.providers import api_openai
    settings.save({"api_openai": {"base_url": "https://router.eu.requesty.ai/v1", "key_env": "REQUESTY_API_KEY"}})
    keys["REQUESTY_API_KEY"] = MARKER
    seen = []

    def listing(self):
        seen.append(self.has_key)
        return ["b-model", "a-model"], ""
    monkeypatch.setattr(api_openai.ApiOpenAI, "list_models", listing)
    result = probe.run(["models", "api_openai"])
    assert seen == [True] and result["models"] == ["b-model", "a-model"] and result["preset"] == "requesty"
    assert result["address"] == "https://router.eu.requesty.ai/v1" and MARKER not in json.dumps(result)


def test_the_trial_in_the_child_captures_what_try_prints(monkeypatch):
    from bam_app import __main__ as cli_main

    def fake_try(pid, cfg):
        print(f"{pid}: besteht den Probelauf (Kosten etwa 0.01 USD)")
        return 0
    monkeypatch.setattr(cli_main, "_try", fake_try)
    assert probe.run(["try", "api_openai"]) == {"ok": True, "text": "api_openai: besteht den Probelauf (Kosten etwa 0.01 USD)"}
    assert probe.run(["try", "irgendwas"])["ok"] is False


def test_the_folder_child_prints_the_chosen_folder(monkeypatch, capsys):
    monkeypatch.setattr(pick_folder, "ask", lambda start: "D:\\Gewählt")
    pick_folder.main(["D:\\Start"])
    assert json.loads(capsys.readouterr().out) == {"ok": True, "path": "D:\\Gewählt"}
    monkeypatch.setattr(pick_folder, "ask", lambda start: "")
    pick_folder.main([])
    assert json.loads(capsys.readouterr().out) == {"ok": False, "path": ""}


def test_the_folder_child_survives_a_missing_tkinter(monkeypatch, capsys):
    def broken(start):
        raise ImportError("tkinter")
    monkeypatch.setattr(pick_folder, "ask", broken)
    pick_folder.main([])
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "von Hand" in out["sentence"]


def test_stdout_of_the_children_is_restored(monkeypatch, capsys):
    import sys
    before = sys.stdout
    monkeypatch.setattr(probe, "run", lambda argv: {"ok": True})
    probe.main(["probe_all"])
    assert sys.stdout is before
