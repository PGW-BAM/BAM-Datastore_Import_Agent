import stubs

from bam_app.providers.base import ProviderError
from bam_app.providers.claude_cli import ClaudeCli

OK = {"type": "result", "subtype": "success", "is_error": False, "result": "fertig", "total_cost_usd": 0.02, "num_turns": 3}
ENV = ["OPENBIS_TOKEN", "PYBIS_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "PATH"]


def test_successful_run(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("PYBIS_TOKEN", "geheim")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cmd, folder = stubs.make(tmp_path, result=OK, write={"out/prd.md": "# PRD\n"}, env_probe=ENV)
    task = stubs.task(tmp_path)
    r = ClaudeCli(command=cmd).run(task)
    assert r.ok and r.cost == 0.02 and (task.out / "prd.md").is_file() and r.log.is_file()
    rec = stubs.record(folder)
    a = rec["args"]
    assert a[0] == "-p" and a[a.index("--output-format") + 1] == "json"
    assert a[a.index("--tools") + 1] == "Read,Write,Edit,Glob,Grep"
    assert a[a.index("--permission-mode") + 1] == "acceptEdits"
    assert a[a.index("--max-turns") + 1] == "30" and a[a.index("--max-budget-usd") + 1] == "2.0"
    assert a[a.index("--model") + 1] == "claude-sonnet-5-5"
    assert "Bash" not in " ".join(a) and "bypassPermissions" not in a
    assert rec["cwd"].lower() == str(task.workdir).lower() and "AUFGABE.md" in rec["stdin"]
    env = rec["env"]
    assert env["OPENBIS_TOKEN"] is None and env["PYBIS_TOKEN"] is None
    assert env["ANTHROPIC_API_KEY"] is None and env["PATH"]


def test_with_an_api_key_account_the_key_is_passed_on(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("PYBIS_TOKEN", "geheim")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    cmd, folder = stubs.make(tmp_path, result=OK, env_probe=ENV)
    ClaudeCli(command=cmd, personal_account=False).run(stubs.task(tmp_path))
    env = stubs.record(folder)["env"]
    assert env["ANTHROPIC_API_KEY"] == "sk-test" and env["OPENBIS_TOKEN"] is None and env["PYBIS_TOKEN"] is None


def test_tier_and_profile_choose_the_model(tmp_path):
    cmd, folder = stubs.make(tmp_path, result=OK)
    ClaudeCli(command=cmd, overrides={"claude_cli": {"schwer": "claude-fable-5-2"}}).run(stubs.task(tmp_path, tier="schwer"))
    a = stubs.record(folder)["args"]
    assert a[a.index("--model") + 1] == "claude-fable-5-2"


def test_an_invalid_model_name_never_reaches_the_command_line(tmp_path):
    cmd, folder = stubs.make(tmp_path, result=OK)
    r = ClaudeCli(command=cmd, overrides={"claude_cli": {"mittel": "--permission-mode=x"}}).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.OTHER and "Modellname" in r.message
    assert not (folder / "record.json").exists()          # the stand-in was not started


def test_a_broken_model_table_is_a_result_not_an_exception(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise ValueError("Die Modelltabelle ist kaputt.")

    monkeypatch.setattr("bam_app.providers.claude_cli.models.model_for", broken)
    cmd, folder = stubs.make(tmp_path, result=OK)
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and r.message == "Die Modelltabelle ist kaputt."
    assert not (folder / "record.json").exists()


def test_not_logged_in_as_measured(tmp_path):
    cmd, _ = stubs.make(tmp_path, exit=1, result={"type": "result", "subtype": "success", "is_error": True,
                                                  "result": "Not logged in · Please run /login", "total_cost_usd": 0})
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.NOT_LOGGED_IN and "claude auth login" in r.message


def test_limits_and_other_failures(tmp_path):
    for subtype in ("error_max_turns", "error_max_budget_usd"):
        cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": subtype, "is_error": True, "result": "", "total_cost_usd": 1.5})
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.error is ProviderError.LIMIT and r.cost == 1.5, subtype
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "error_during_execution", "is_error": True, "result": "kaputt"})
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "kaputt" in r.message
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="error: unknown option '--foo'", stderr="usage")
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "unknown option" in r.message


def test_a_report_of_the_wrong_shape_does_not_raise(tmp_path):
    for stdout in ("[1, 2]", '"text"', "null"):
        cmd, _ = stubs.make(tmp_path, stdout=stdout)
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is ProviderError.OTHER, stdout
    for cost in ("viel", -1, True, [1]):
        cmd, _ = stubs.make(tmp_path, result={**OK, "total_cost_usd": cost})
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.ok and r.cost is None, cost


def test_time_limit(tmp_path):
    cmd, _ = stubs.make(tmp_path, result=OK, sleep=5)
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path, time_limit=1))
    assert not r.ok and r.error is ProviderError.TIMEOUT


def test_probe(tmp_path, monkeypatch):
    cmd, _ = stubs.make(tmp_path)
    p = ClaudeCli(command=cmd).probe()
    assert p.ready and p.state == "bereit" and p.version == "2.1.197"
    cmd, _ = stubs.make(tmp_path, logged_in=False)
    p = ClaudeCli(command=cmd).probe()
    assert not p.ready and p.state == "nicht angemeldet" and "claude auth login" in p.detail
    monkeypatch.setattr("bam_app.providers.claude_cli.shutil.which", lambda name: None)
    p = ClaudeCli().probe()
    assert not p.ready and p.state == "nicht installiert"
    assert ClaudeCli().run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED


def test_probe_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr("bam_app.providers.claude_cli.PROBE_SECONDS", 2)
    for scenario in ({"probe_sleep": 30},                              # hangs
                     {"version": ""},                                  # prints nothing
                     {"version": "Hallo Welt"},                        # not what is expected
                     {"auth_stdout": ""}, {"auth_stdout": "[1]"}, {"auth_stdout": "kein json"}):
        cmd, _ = stubs.make(tmp_path, **scenario)
        p = ClaudeCli(command=cmd).probe()
        assert not p.ready and p.state and p.detail, scenario

    def broken(*a, **k):
        raise RuntimeError("unerwartet")

    monkeypatch.setattr("bam_app.providers.claude_cli.run_cli", broken)
    cmd, _ = stubs.make(tmp_path)
    assert not ClaudeCli(command=cmd).probe().ready


def test_a_program_that_cannot_be_started_is_not_installed(tmp_path):
    r = ClaudeCli(command=["dieses-programm-gibt-es-nicht-xyz"]).run(stubs.task(tmp_path))
    assert r.error is ProviderError.NOT_INSTALLED
    assert ClaudeCli(command=["dieses-programm-gibt-es-nicht-xyz"]).probe().state == "nicht installiert"


OTHER_ENV = {"MISTRAL_API_KEY": "m", "OPENAI_API_KEY": "o", "AWS_SECRET_ACCESS_KEY": "a", "GITHUB_TOKEN": "g",
             "GOOGLE_APPLICATION_CREDENTIALS": "c", "MY_DB_PASSWORD": "p", "OPENBIS_TOKEN": "t"}
WANTED_ENV = {"HTTPS_PROXY": "http://proxy", "NODE_EXTRA_CA_CERTS": "ca.pem", "CLAUDE_CODE_OAUTH_TOKEN": "oauth"}


def test_the_cli_sees_no_other_services_secrets(tmp_path, monkeypatch):
    for k, v in {**OTHER_ENV, **WANTED_ENV, "ANTHROPIC_API_KEY": "sk"}.items():
        monkeypatch.setenv(k, v)
    names = [*OTHER_ENV, *WANTED_ENV, "ANTHROPIC_API_KEY"]
    cmd, folder = stubs.make(tmp_path, result=OK, env_probe=names)
    ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    env = stubs.record(folder)["env"]
    assert {k: env[k] for k in WANTED_ENV} == WANTED_ENV
    assert all(env[k] is None for k in (*OTHER_ENV, "ANTHROPIC_API_KEY"))
    ClaudeCli(command=cmd, personal_account=False).run(stubs.task(tmp_path))
    env = stubs.record(folder)["env"]
    assert env["ANTHROPIC_API_KEY"] == "sk" and env["MISTRAL_API_KEY"] is None and env["OPENBIS_TOKEN"] is None


def test_a_limit_is_a_limit_and_a_login_needs_the_phrase_at_the_start(tmp_path):
    phrase = "Not logged in · Please run /login"
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "error_max_turns", "is_error": True, "result": phrase})
    assert ClaudeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.LIMIT
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "error_during_execution", "is_error": True,
                                                  "result": f"Das Werkzeug meldete: {phrase}", "num_turns": 0})
    assert ClaudeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.OTHER
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "success", "is_error": True, "result": phrase, "num_turns": 7})
    assert ClaudeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.OTHER
    cmd, _ = stubs.make(tmp_path, exit=1, result={"subtype": "success", "is_error": True, "result": phrase, "num_turns": 0})
    assert ClaudeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.NOT_LOGGED_IN


def test_a_forged_number_does_not_raise_or_count(tmp_path):
    big = "9" * 5000                                           # more digits than json will turn into an integer
    for stdout in ('{"is_error": false, "total_cost_usd": %s}' % big, "[" * 100_000):
        cmd, _ = stubs.make(tmp_path, stdout=stdout)
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is ProviderError.OTHER
    for cost in (10 ** 400, 1e300, -0.0):
        cmd, _ = stubs.make(tmp_path, stdout='{"is_error": false, "total_cost_usd": %s}' % repr(cost).replace("inf", "1e999"))
        r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.ok and r.cost in (None, 0.0), cost


def test_a_cost_limit_of_zero_is_a_limit_and_an_empty_command_is_no_program(tmp_path, monkeypatch):
    cmd, folder = stubs.make(tmp_path, result=OK)
    ClaudeCli(command=cmd).run(stubs.task(tmp_path, max_cost=0.0))
    a = stubs.record(folder)["args"]
    assert a[a.index("--max-budget-usd") + 1] == "0.0"
    monkeypatch.setattr("bam_app.providers.claude_cli.shutil.which", lambda name: cmd[0])
    assert ClaudeCli(command=[]).run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED
    assert ClaudeCli(command=[]).probe().state == "nicht installiert"


def test_a_program_that_floods_its_output_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr("bam_app.providers.base.MAX_CLI_OUTPUT", 2000)
    cmd, _ = stubs.make(tmp_path, flood=True)
    r = ClaudeCli(command=cmd).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.OTHER and "zu viel ausgegeben" in r.message
