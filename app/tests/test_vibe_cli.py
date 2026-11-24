import json
import os

import pytest
import stubs

from bam_app.providers.base import ProviderError
from bam_app.providers.vibe_cli import VibeCli

DONE = {"outcome": "finished", "stop_reason": None, "error": None, "cost_usd": 0.05, "exit_code": 0, "vibe_version": "2.26.1"}
ENV = ["OPENBIS_TOKEN", "PYBIS_TOKEN", "MISTRAL_API_KEY", "VIBE_ACTIVE_MODEL"]


def make_link(link, target) -> bool:
    """A directory link (a junction on Windows); False when this system does not allow it."""
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link)
        return True
    except OSError:
        return False


def test_successful_run_as_measured(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("PYBIS_TOKEN", "geheim")
    monkeypatch.setenv("MISTRAL_API_KEY", "key")
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", write={"out/prd.md": "# PRD\n"}, env_probe=ENV,
                             version="vibe 2.26.1")
    task = stubs.task(tmp_path)
    r = VibeCli(command=cmd).run(task)
    assert r.ok and r.cost == 0.05 and (task.out / "prd.md").is_file() and r.log.name == "anbieter.json"
    assert (task.workdir / "anbieter.json").read_text(encoding="utf-8").strip() == "[]"
    rec = stubs.record(folder)
    a = rec["args"]
    assert a[a.index("--prompt-file") + 1] == "AUFGABE.md" and a[a.index("--output") + 1] == "json"
    assert a[a.index("--agent") + 1] == "accept-edits" and "--trust" in a
    assert [a[i + 1] for i, x in enumerate(a) if x == "--enabled-tools"] == ["read_file", "write_file", "edit", "grep"]
    assert a[a.index("--workdir") + 1] == "."
    assert a[a.index("--max-turns") + 1] == "30" and a[a.index("--max-price") + 1] == "2.0" and a[a.index("--time-limit") + 1] == "60"
    assert "--auto-approve" not in a and "--yolo" not in a          # disabled on purpose on BAM machines
    assert not any("shell" in x or "bash" in x.lower() for x in a)  # no shell tool is ever enabled
    assert rec["env"] == {"OPENBIS_TOKEN": None, "PYBIS_TOKEN": None, "MISTRAL_API_KEY": None, "VIBE_ACTIVE_MODEL": None}


def test_model_from_the_profile_goes_in_as_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "key")
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("PYBIS_TOKEN", "geheim")
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", env_probe=ENV)
    VibeCli(command=cmd, personal_account=False, overrides={"vibe_cli": {"mittel": "large"}}).run(stubs.task(tmp_path))
    assert stubs.record(folder)["env"] == {"OPENBIS_TOKEN": None, "PYBIS_TOKEN": None, "MISTRAL_API_KEY": "key",
                                           "VIBE_ACTIVE_MODEL": "large"}


def test_an_invalid_model_name_means_no_start(tmp_path):
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]")
    r = VibeCli(command=cmd, overrides={"vibe_cli": {"mittel": "--agent=auto-approve"}}).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.OTHER and "Modellname" in r.message
    assert not (folder / "record.json").exists()


def test_a_broken_model_table_is_a_result_not_an_exception(tmp_path, monkeypatch):
    def broken(*a, **k):
        raise ValueError("Die Modelltabelle ist kaputt.")

    monkeypatch.setattr("bam_app.providers.vibe_cli.models.model_for", broken)
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]")
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and r.message == "Die Modelltabelle ist kaputt."
    assert not (folder / "record.json").exists()


def test_stopped_by_a_limit(tmp_path):
    for reason, error in (("max_price", ProviderError.LIMIT), ("max_turns", ProviderError.LIMIT), ("time_limit", ProviderError.TIMEOUT)):
        cmd, _ = stubs.make(tmp_path, exit=3, stdout="", export={"outcome": "stopped", "stop_reason": reason, "cost_usd": 0.3})
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is error and r.cost == 0.3, reason


def test_infrastructure_failure_as_measured(tmp_path):
    msg = "Agent 'auto-approve' is in 'disabled_agents' ['auto-approve']."
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="", stderr=f"Error: {msg}",
                        export={"outcome": "infrastructure_failure", "error": {"message": msg}, "cost_usd": None})
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "disabled_agents" in r.message


def test_missing_login_and_missing_export(tmp_path):
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="", export={"outcome": "infrastructure_failure",
                                                           "error": {"message": "401 Unauthorized: invalid API key"}})
    assert VibeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.NOT_LOGGED_IN
    cmd, _ = stubs.make(tmp_path, exit=1, stdout="", stderr="usage: vibe [-h]")
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert r.error is ProviderError.OTHER and "usage" in r.message


def test_outer_time_limit(tmp_path):
    cmd, _ = stubs.make(tmp_path, export=DONE, stdout="[]", sleep=40)
    r = VibeCli(command=cmd, grace=1).run(stubs.task(tmp_path, time_limit=1))
    assert r.error is ProviderError.TIMEOUT


def test_the_report_is_a_claim_and_read_defensively(tmp_path):
    for bad in ("[1, 2]", '"fertig"', "null", "kein json", '{"outcome": "finished"}\x00'):
        cmd, _ = stubs.make(tmp_path, export=bad, stdout="[]")
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is ProviderError.OTHER, bad
    for cost in ("viel", -0.5, True, [1], {"a": 1}, float("nan")):
        cmd, _ = stubs.make(tmp_path, export={**DONE, "cost_usd": cost}, stdout="[]")
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.ok and r.cost is None, cost
    for odd in ({"outcome": 5, "error": "text", "stop_reason": 7}, {"outcome": ["finished"], "error": {"message": 3}},
                {"outcome": None, "error": [1], "stop_reason": {"a": 1}}):
        for code in (0, 2, 3):
            cmd, _ = stubs.make(tmp_path, exit=code, stdout="[]", stderr="Fehler", export=odd)
            r = VibeCli(command=cmd).run(stubs.task(tmp_path))
            assert not r.ok and r.error is not None, (odd, code)


def test_a_report_folder_replaced_by_a_link_counts_as_no_report(tmp_path):
    outside = tmp_path / "fremd"
    outside.mkdir()
    (outside / "export.json").write_text(json.dumps(DONE), encoding="utf-8")
    if not make_link(tmp_path / "probelink", outside):
        pytest.skip("links are not available here")
    (tmp_path / "probelink").rmdir() if os.name == "nt" else (tmp_path / "probelink").unlink()
    cmd, _ = stubs.make(tmp_path, export=DONE, stdout="[]", vibe_link_to=str(outside))
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.OTHER and "ohne Bericht" in r.message
    assert [p.name for p in outside.iterdir()] == ["export.json"]


def test_a_link_left_under_the_report_name_is_removed_not_followed(tmp_path):
    outside = tmp_path / "fremd"
    outside.mkdir()
    (outside / "bleibt.txt").write_text("unberührt", encoding="utf-8")
    task = stubs.task(tmp_path)
    if not make_link(task.workdir / "vibe", outside):
        pytest.skip("links are not available here")
    cmd, _ = stubs.make(tmp_path, export=DONE, stdout="[]")
    r = VibeCli(command=cmd).run(task)
    assert r.ok
    assert sorted(p.name for p in outside.iterdir()) == ["bleibt.txt"]          # nothing was written through the link
    assert (outside / "bleibt.txt").read_text(encoding="utf-8") == "unberührt"


def test_probe(tmp_path, monkeypatch):
    cmd, _ = stubs.make(tmp_path, version="vibe 2.26.1")
    p = VibeCli(command=cmd).probe()
    assert p.ready and p.version == "2.26.1" and "ersten Lauf" in p.detail
    cmd, _ = stubs.make(tmp_path, version="vibe 2.10.0")
    p = VibeCli(command=cmd).probe()
    assert not p.ready and p.state == "Version zu alt" and "2.26" in p.detail
    monkeypatch.setattr("bam_app.providers.vibe_cli.shutil.which", lambda name: None)
    assert VibeCli().probe().state == "nicht installiert"
    assert VibeCli().run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED


def test_probe_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr("bam_app.providers.vibe_cli.PROBE_SECONDS", 2)
    for scenario in ({"probe_sleep": 30}, {"version": ""}, {"version": "Hallo Welt"}):
        cmd, _ = stubs.make(tmp_path, **scenario)
        p = VibeCli(command=cmd).probe()
        assert not p.ready and p.state and p.detail, scenario

    def broken(*a, **k):
        raise RuntimeError("unerwartet")

    monkeypatch.setattr("bam_app.providers.vibe_cli.run_cli", broken)
    cmd, _ = stubs.make(tmp_path)
    assert not VibeCli(command=cmd).probe().ready


def test_a_program_that_cannot_be_started_is_not_installed(tmp_path):
    assert VibeCli(command=["dieses-programm-gibt-es-nicht-xyz"]).run(stubs.task(tmp_path)).error is ProviderError.NOT_INSTALLED
    assert VibeCli(command=["dieses-programm-gibt-es-nicht-xyz"]).probe().state == "nicht installiert"


def test_the_cli_sees_no_other_services_secrets(tmp_path, monkeypatch):
    other = {"ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o", "AWS_SECRET_ACCESS_KEY": "s", "GITHUB_TOKEN": "g",
             "GOOGLE_APPLICATION_CREDENTIALS": "c", "MY_DB_PASSWORD": "p", "OPENBIS_TOKEN": "t"}
    for k, v in {**other, "MISTRAL_API_KEY": "m", "HTTPS_PROXY": "http://proxy"}.items():
        monkeypatch.setenv(k, v)
    names = [*other, "MISTRAL_API_KEY", "HTTPS_PROXY", "VIBE_ACTIVE_MODEL"]
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]", env_probe=names)
    VibeCli(command=cmd, personal_account=False).run(stubs.task(tmp_path))
    env = stubs.record(folder)["env"]
    assert env["MISTRAL_API_KEY"] == "m" and env["HTTPS_PROXY"] == "http://proxy"
    assert all(env[k] is None for k in other)
    VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert stubs.record(folder)["env"]["MISTRAL_API_KEY"] is None


def test_no_path_of_the_person_is_on_the_command_line(tmp_path):
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]")
    task = stubs.task(tmp_path)
    assert VibeCli(command=cmd).run(task).ok
    a = stubs.record(folder)["args"]
    assert a[a.index("--workdir") + 1] == "." and a[a.index("--output-dir") + 1] == "vibe"
    assert not any(str(task.workdir) in x for x in a)


def test_a_forged_report_does_not_raise(tmp_path):
    for export in ("[" * 100_000, '{"cost_usd": ' + "9" * 5000 + "}"):
        cmd, _ = stubs.make(tmp_path, export=export, stdout="[]")
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert not r.ok and r.error is ProviderError.OTHER and "ohne Bericht" in r.message
    for cost in (10 ** 400, 1e300, 10_001):
        cmd, _ = stubs.make(tmp_path, export={**DONE, "cost_usd": cost}, stdout="[]")
        r = VibeCli(command=cmd).run(stubs.task(tmp_path))
        assert r.ok and r.cost is None, cost


def test_a_number_in_a_message_is_no_login_problem(tmp_path):
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="", export={"outcome": "infrastructure_failure",
                                                           "error": {"message": "used 40123 tokens of the context"}})
    assert VibeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.OTHER
    for msg in ("HTTP 401", "Unauthorised access", "Invalid API key", "Authentication failed"):
        cmd, _ = stubs.make(tmp_path, exit=2, stdout="", export={"outcome": "infrastructure_failure", "error": {"message": msg}})
        assert VibeCli(command=cmd).run(stubs.task(tmp_path)).error is ProviderError.NOT_LOGGED_IN, msg


def test_the_log_is_the_apps_own_and_a_cost_limit_of_zero_counts(tmp_path, monkeypatch):
    cmd, folder = stubs.make(tmp_path, export=DONE, stdout="[]")
    task = stubs.task(tmp_path, max_cost=0.0)
    r = VibeCli(command=cmd).run(task)
    assert r.log == task.workdir / "anbieter.json"
    a = stubs.record(folder)["args"]
    assert a[a.index("--max-price") + 1] == "0.0"
    cmd, _ = stubs.make(tmp_path, exit=2, stdout="x", export={"outcome": "infrastructure_failure"})
    assert VibeCli(command=cmd).run(task).log == task.workdir / "anbieter.json"
    monkeypatch.setattr("bam_app.providers.vibe_cli.shutil.which", lambda name: cmd[0])
    assert VibeCli(command=[]).run(task).error is ProviderError.NOT_INSTALLED
    assert VibeCli(command=[]).probe().state == "nicht installiert"


def test_a_program_that_floods_its_output_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr("bam_app.providers.base.MAX_CLI_OUTPUT", 2000)
    cmd, _ = stubs.make(tmp_path, flood=True)
    r = VibeCli(command=cmd).run(stubs.task(tmp_path))
    assert not r.ok and r.error is ProviderError.OTHER and "zu viel ausgegeben" in r.message
