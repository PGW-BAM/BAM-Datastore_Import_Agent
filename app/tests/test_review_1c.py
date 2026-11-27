"""Fixes after the final review of plan 1c: time limits of probes and requests, fewer secrets for command-line programs,
no stray processes or folders."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
import stubs
from test_api_anthropic import Client, no_base_url_in_env, reply, sdk, text  # noqa: F401 - fixtures
from test_run_cli import wait_gone

from bam_app import __main__ as entry
from bam_app.__main__ import main
from bam_app.providers import api_openai, base, claude_cli, file_tools, registry, vibe_cli
from bam_app.providers.api_anthropic import ApiAnthropic
from bam_app.providers.api_openai import ApiOpenAI
from bam_app.providers.base import CliRun, Probe, close_job, kill_with_me, remove_tree, run_cli, scrub_env
from bam_app.providers.claude_cli import ClaudeCli
from bam_app.providers.vibe_cli import VibeCli

# --- 5: probes and requests have their own time limits ---------------------------------------------------------


def test_the_probe_of_the_anthropic_adapter_has_its_own_time_limit(sdk):
    client = Client()
    assert ApiAnthropic(client=client, api_key="k").probe().ready
    assert client.options == {"timeout": 20, "max_retries": 0}


def test_a_request_waits_for_a_chunk_at_most_a_minute_and_never_beyond_the_time_limit(tmp_path):
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path, time_limit=900))
    assert client.options == {"timeout": 60, "max_retries": 0}
    client = Client(reply([text()]))
    ApiAnthropic(client=client).run(stubs.task(tmp_path, time_limit=30))
    assert 0 < client.options["timeout"] <= 30 and client.options["max_retries"] == 0


class OpenAIClient:
    """Fake openai.OpenAI that records with_options and the request."""

    def __init__(self, *responses):
        self.responses, self.requests, self.options = list(responses), [], []
        self.chat = NS(completions=NS(create=self._create))
        self.models = NS(list=lambda: NS(data=[NS(id="mistral-small-latest"), NS(id="mistral-large-4-0")]))

    def with_options(self, **kw):
        self.options.append(kw)
        return self

    def _create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def ok(inp=1000, out=100):
    return NS(choices=[NS(message=NS(content="fertig", tool_calls=[NS(id="c1", function=NS(name="liste", arguments="{}"))]),
                          finish_reason="tool_calls")], usage=NS(prompt_tokens=inp, completion_tokens=out))


@pytest.fixture
def openai_sdk(monkeypatch):
    class E(Exception):
        pass

    names = ("AuthenticationError", "PermissionDeniedError", "RateLimitError", "APITimeoutError", "APIConnectionError", "APIStatusError")
    fake = NS(**{n: type(n, (E,), {}) for n in names})
    monkeypatch.setattr(api_openai, "openai", fake)
    return fake


def test_the_probe_of_the_openai_adapter_has_its_own_time_limit(openai_sdk):
    client = OpenAIClient()
    assert ApiOpenAI(client=client, api_key="k").probe().ready
    assert client.options == [{"timeout": 20, "max_retries": 0}]


# --- 6: what the settings may add to an OpenAI-compatible request ----------------------------------------------

def test_extra_body_cannot_replace_the_fields_the_adapter_owns(tmp_path, openai_sdk):
    body = {"model": "x", "messages": [], "tools": [], "tool_choice": "none", "stream": True, "n": 5, "top_k": 3}
    client = OpenAIClient(NS(choices=[NS(message=NS(content="fertig", tool_calls=None), finish_reason="stop")], usage=None))
    r = ApiOpenAI(client=client, api_key="k", extra={"mittel": {"extra_body": body, "temperature": 0.2}}).run(stubs.task(tmp_path))
    sent = client.requests[0]
    assert r.ok and sent["extra_body"] == {"top_k": 3} and sent["model"] == "mistral-large-4-0" and sent["tool_choice"] == "auto"
    assert sent["temperature"] == 0.2 and sent["stream"] is True and "n" not in sent
    named = json.loads(r.log.read_text(encoding="utf-8"))["einstellung"]
    for field in body:
        assert (f"extra_body.{field}" in named) == (field != "top_k"), field
    client = OpenAIClient(NS(choices=[NS(message=NS(content="fertig", tool_calls=None), finish_reason="stop")], usage=None))
    r = ApiOpenAI(client=client, api_key="k", extra={"mittel": {"extra_body": "kein Objekt"}}).run(stubs.task(tmp_path))
    assert "extra_body" not in client.requests[0] and r.ok


def test_a_request_that_failed_after_it_was_sent_is_counted_pessimistically(tmp_path, openai_sdk):
    log = lambda r: json.loads(r.log.read_text(encoding="utf-8"))   # noqa: E731
    for exc, counted in ((openai_sdk.APITimeoutError("x"), True), (openai_sdk.APIConnectionError("x"), True),
                         (RuntimeError("x"), True), (openai_sdk.AuthenticationError("x"), False),
                         (openai_sdk.RateLimitError("x"), False), (openai_sdk.APIStatusError("x"), False)):
        again = isinstance(exc, (openai_sdk.APITimeoutError, openai_sdk.APIConnectionError))   # asked again: lost three times
        client = OpenAIClient(ok(1000, 100), exc, exc, exc)
        r = ApiOpenAI(client=client, api_key="k", extra={"mittel": {"max_tokens": 500}}).run(stubs.task(tmp_path))
        entry_ = log(r)
        lost = ((4000, 1600) if again else (2000, 600)) if counted else (1000, 100)
        assert (entry_["input_tokens"], entry_["output_tokens"]) == lost, type(exc).__name__
    client = OpenAIClient(ok(1000, 100), openai_sdk.APITimeoutError("x"), openai_sdk.APITimeoutError("x"),
                          openai_sdk.APITimeoutError("x"))   # no max_tokens: the input only
    r = ApiOpenAI(client=client, api_key="k").run(stubs.task(tmp_path))
    assert (log(r)["input_tokens"], log(r)["output_tokens"]) == (4000, 100)


# --- 7: fewer secrets for command-line programs -----------------------------------------------------------------

LEAKS = ("GH_PAT", "PAT", "NPM_AUTH", "SNOWFLAKE_PRIVATE_KEY", "MYSQL_PWD", "SMTP_PASS", "AZURE_OPENAI_KEY", "LLM_KEY",
         "SENTRY_DSN", "CI_JOB_JWT", "OP_SESSION_my", "INTERN_LLM")
STAYS = ("HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "PATH", "PATHEXT", "USERPROFILE", "DATABASE_URL", "SSH_AUTH_SOCK",
         "CLAUDE_CODE_CLIENT_KEY", "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE", "CLAUDE_CODE_OAUTH_TOKEN",
         "SESSIONNAME", "COMPASS_HOME", "PWD", "OLDPWD", "KEYBOARD_LAYOUT")
MORE_LEAKS = ("NPM_CONFIG__AUTH", "KAGGLE_KEY", "GITHUB_TOKEN", "OP_SESSION_abc")


def test_more_secrets_are_dropped_and_what_must_stay_stays():
    env = {name: "wert" for name in LEAKS + STAYS}
    out = scrub_env(env, True, ("ANTHROPIC_API_KEY",), ("CLAUDE_CODE_OAUTH_TOKEN",), also_drop=("intern_llm",))
    assert not set(LEAKS) & set(out)
    assert set(STAYS) == set(out)
    assert not set(scrub_env({n: "x" for n in MORE_LEAKS}, True))
    again = scrub_env({"Gh_Pat": "x", "Mysql_Pwd": "x", "Ssh_Auth_Sock": "x", "Path": "p"}, False)
    assert again == {"Ssh_Auth_Sock": "x", "Path": "p"}


def test_also_drop_drops_but_spares_the_adapters_own_key_in_the_api_key_account():
    env = {"MISTRAL_API_KEY": "m", "INTERN_LLM": "i", "OPENBIS_URL": "o", "DATABASE_URL": "postgres://u:geheim@host/db", "PATH": "p"}
    drop = ("MISTRAL_API_KEY", "INTERN_LLM", "OPENBIS_URL")
    out = scrub_env(env, False, ("MISTRAL_API_KEY",), ("INTERN_LLM",), also_drop=drop)
    # its own key stays in the API-key account, even though the settings name it; openBIS never; the value of a harmless name is not inspected
    assert out == {"MISTRAL_API_KEY": "m", "DATABASE_URL": "postgres://u:geheim@host/db", "PATH": "p"}
    out = scrub_env(env, True, ("MISTRAL_API_KEY",), ("INTERN_LLM",), also_drop=drop)
    assert out == {"DATABASE_URL": "postgres://u:geheim@host/db", "PATH": "p"}


def test_claude_keeps_its_api_key_in_the_api_key_account_only(tmp_path, monkeypatch):
    import stubs as st

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("INTERN_KEY", "geheim")
    for personal, expected in ((False, {"ANTHROPIC_API_KEY": "sk-test", "INTERN_KEY": None}),
                               (True, {"ANTHROPIC_API_KEY": None, "INTERN_KEY": None})):
        (tmp_path / str(personal)).mkdir()
        cmd, folder = st.make(tmp_path / str(personal), result={"result": "ok", "total_cost_usd": 0.01},
                              env_probe=["ANTHROPIC_API_KEY", "INTERN_KEY"])
        task = st.task(tmp_path / str(personal))
        ClaudeCli(command=cmd, personal_account=personal, drop_env=("ANTHROPIC_API_KEY", "INTERN_KEY")).run(task)
        assert st.record(folder)["env"] == expected, personal


def test_the_command_line_adapters_drop_the_variables_of_the_api_keys(monkeypatch):
    monkeypatch.setenv("INTERN_LLM", "geheim")
    monkeypatch.setenv("HTTPS_PROXY", "p")
    cfg = {"api_openai": {"key_env": "INTERN_LLM"}, "api_anthropic": {"key_env": "ANDERS_LLM"}}
    for pid in registry.CLI_IDS:
        adapter = registry.make(pid, cfg)
        assert sorted(adapter.drop_env) == ["ANDERS_LLM", "INTERN_LLM"]
        env = adapter._env()
        assert "INTERN_LLM" not in env and env["HTTPS_PROXY"] == "p"
    assert registry.make("claude_cli", {}).drop_env == ()


# --- 8: run_cli ---------------------------------------------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="cmd.exe reads the path of a .cmd file")
@pytest.mark.parametrize("folder, started", [("Program Files (x86)", True), ("mit Leerzeichen", True), ("a&b", False),
                                             ("x y%z", False), ("100%", False), ("(k)", False), ("a^b", False)])
def test_a_cmd_program_is_started_unless_cmd_would_misread_its_path(tmp_path, folder, started):
    marker = tmp_path / "ran.txt"
    d = tmp_path / folder
    d.mkdir()
    (d / "t.cmd").write_text(f"@echo ran> \"{marker}\"\r\n", encoding="utf-8")
    r = run_cli([str(d / "t.cmd"), "hallo"], timeout=20)
    assert marker.exists() == started, folder
    if started:
        assert r.code == 0
    else:
        assert r.code is None and ".cmd" in r.stderr


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe reads the path of a .cmd file")
def test_the_working_folder_of_a_cmd_program_is_not_read_by_cmd(tmp_path):
    marker = tmp_path / "ran.txt"
    (tmp_path / "t.cmd").write_text(f"@echo ran> \"{marker}\"\r\n", encoding="utf-8")
    work = tmp_path / "F&E"
    work.mkdir()
    assert run_cli([str(tmp_path / "t.cmd")], cwd=work, timeout=20).code == 0 and marker.exists()


def test_a_folder_that_is_held_for_a_moment_is_removed_all_the_same(tmp_path, monkeypatch):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "stderr.txt").write_text("x", encoding="utf-8")
    real, calls = base.shutil.rmtree, []

    def held(path, *a, **k):
        calls.append(path)
        if len(calls) <= 2:
            raise PermissionError("gehalten")
        return real(path, *a, **k)

    monkeypatch.setattr(base.shutil, "rmtree", held)
    monkeypatch.setattr(base.time, "sleep", lambda s: None)
    remove_tree(folder)
    assert not folder.exists() and len(calls) == 3
    remove_tree(tmp_path / "gibt-es-nicht")                           # never raises


def test_run_cli_removes_its_folder_through_the_retrying_removal(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(base, "remove_tree", lambda p: (seen.append(p), base.shutil.rmtree(p, ignore_errors=True)))
    r = run_cli([sys.executable, "-c", "print(1)"])
    assert r.code == 0 and len(seen) == 1 and not seen[0].exists()


def test_the_job_helper_is_public_and_never_raises():
    assert kill_with_me(None) is None and kill_with_me(object()) is None and kill_with_me("x") is None
    close_job(None)
    close_job(0)
    if os.name == "nt":
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            job = kill_with_me(proc)
            assert job
            close_job(job)                                               # ends the process that is in the job
            assert proc.wait(timeout=20) is not None
        finally:
            proc.kill()
    else:
        assert kill_with_me(subprocess.Popen([sys.executable, "-c", "pass"])) is None


# --- 9: the search child belongs to a job ---------------------------------------------------------------------------

def test_the_search_child_is_put_into_a_job_and_the_job_is_closed(tmp_path, monkeypatch):
    work = tmp_path / "w"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    (work / "in" / "a.txt").write_text("hallo\n", encoding="utf-8")
    task = base.Task("t", "", work, work / "AUFGABE.md", ("x.md",), "leicht", 5, None, 60)
    calls = []
    monkeypatch.setattr(file_tools, "kill_with_me", lambda proc: calls.append(("attach", proc.pid)) or "JOB")
    monkeypatch.setattr(file_tools, "close_job", lambda job: calls.append(("close", job)))
    out, is_error = file_tools.execute(task, "suche", {"muster": "hallo"})
    assert not is_error and "a.txt:1" in out
    assert [c[0] for c in calls] == ["attach", "close"] and calls[1] == ("close", "JOB")


HELPER = textwrap.dedent('''
    import sys
    sys.path.insert(0, {app!r})
    from pathlib import Path
    from bam_app.providers import file_tools
    from bam_app.providers.base import Task

    if __name__ == "__main__":
        real = file_tools.kill_with_me

        def attach(child):
            print(child.pid, flush=True)
            return real(child)

        file_tools.kill_with_me = attach
        file_tools.SEARCH_SECONDS = 600
        work = Path({work!r})
        task = Task("t", "", work, work / "AUFGABE.md", ("x.md",), "leicht", 5, None, 600)
        file_tools._suche(task, "(a+)+$", "in/b.txt")
''')


@pytest.mark.skipif(os.name != "nt", reason="job objects are a Windows feature")
def test_the_search_child_dies_when_the_app_is_killed_hard(tmp_path):
    work = tmp_path / "w"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    (work / "in" / "b.txt").write_text("a" * 60 + "!\n", encoding="utf-8")       # a pattern that backtracks for ever
    helper = tmp_path / "helper.py"
    helper.write_text(HELPER.format(app=str(Path(file_tools.__file__).resolve().parents[2]), work=str(work)), encoding="utf-8")
    app = subprocess.Popen([sys.executable, str(helper)], stdout=subprocess.PIPE, text=True)
    child_pid = None
    try:
        child_pid = int(app.stdout.readline())
        assert not wait_gone(child_pid, 2)                               # it is busy searching
        app.kill()                                                       # hard: no finally, no atexit
        app.wait(timeout=20)
        assert wait_gone(child_pid, 20)
    finally:
        app.kill()
        app.stdout.close()


# --- 10: probes run in an empty folder of their own; doctor --try without a folder ------------------------------------

@pytest.mark.parametrize("module, adapter", [(claude_cli, ClaudeCli), (vibe_cli, VibeCli)])
def test_a_cli_probe_runs_in_a_new_empty_folder_that_is_removed_afterwards(module, adapter, monkeypatch, tmp_path):
    seen = []

    def fake_run(args, cwd=None, env=None, stdin_text=None, timeout=60):
        seen.append((Path(cwd), list(Path(cwd).iterdir()), Path(cwd).resolve() != Path.cwd().resolve()))
        return CliRun(0, stdout='2.30.0 {"loggedIn": true, "authMethod": "claude.ai"}')

    monkeypatch.setattr(module, "run_cli", fake_run)
    monkeypatch.chdir(tmp_path)
    adapter(command=["programm"]).probe()
    assert seen and all(c[1] == [] and c[2] for c in seen) and len({c[0] for c in seen}) == 1
    assert not seen[0][0].exists()


def test_doctor_try_without_a_temporary_folder_says_so(monkeypatch, capsys):
    class Writes:
        id = "api_openai"

        def probe(self):
            return Probe(True, "bereit")

        def run(self, task, on_event=None):
            raise AssertionError("must not run")

    monkeypatch.setattr(registry, "make", lambda pid, cfg, overrides=None, base_url=None, **kw: Writes())

    def no_space(*a, **k):
        raise OSError("kein Platz")

    monkeypatch.setattr(entry.tempfile, "mkdtemp", no_space)
    assert main(["doctor", "--try", "api_openai"]) == 1
    assert "temporären Ordner" in capsys.readouterr().out
