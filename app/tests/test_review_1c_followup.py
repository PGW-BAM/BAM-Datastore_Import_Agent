"""Second review of plan 1c: the .cmd rule quotes as Python does, more secret names, and the notice before the first run."""

import os

import pytest
from test_endpoint import Runner, _go, _make_recorder, _settings

from bam_app.providers.base import run_cli, scrub_env
from bam_app.state import State

# --- N3: the .cmd rule ---------------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe reads the path of a .cmd file")
@pytest.mark.parametrize("folder, started", [("Program Files (x86)", True), ("a\u00a0&b", False), ("x\u00a0y", False),
                                             ("x\u2009y", False), ("a b&c", True), ("a&b", False)])
def test_a_cmd_program_is_quoted_by_python_only_for_a_space_or_a_tab(tmp_path, folder, started):
    marker = tmp_path / "ran.txt"
    d = tmp_path / folder
    d.mkdir()
    (d / "t.cmd").write_text(f"@echo ran> \"{marker}\"\r\n", encoding="utf-8")
    r = run_cli([str(d / "t.cmd")], timeout=20)
    assert marker.exists() == started, folder
    if not started:
        assert r.code is None and ".cmd" in r.stderr


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe reads the path of a .cmd file")
def test_a_control_character_in_the_path_is_refused_without_looking_at_the_file(tmp_path):
    r = run_cli(["C:\\x\x07y\\t.cmd"], timeout=20)
    assert r.code is None and ".cmd" in r.stderr


# --- N4: more secret names ------------------------------------------------------------------------------------------

GO = ("GPG_PASSPHRASE", "BORG_PASSPHRASE", "DB_PW", "AWS_CREDS", "AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_SAS",
      "SONAR_LOGIN", "SLACK_WEBHOOK_URL", "GOOGLE_CLOUD_KEYFILE_JSON", "SIGNING_KEYS", "MY-API-KEY", "my-service-key", "DEPLOY_CRED")
STAY = ("WT_SESSION", "TERM_SESSION_ID", "DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE", "XDG_SESSION_ID", "NPM_CONFIG_ALWAYS_AUTH",
        "CLAUDE_CODE_CLIENT_KEY_PASSPHRASE", "LOGONSERVER", "USERNAME", "USERPROFILE", "APPDATA", "PATH", "SystemRoot",
        "HTTPS_PROXY", "NODE_EXTRA_CA_CERTS", "SESSIONNAME", "COMPASS_HOME", "PWD", "OLDPWD", "SSH_AUTH_SOCK", "PATHEXT",
        "KEYBOARD_LAYOUT", "DATABASE_URL")


def test_the_reviewers_names_go_and_the_harmless_ones_stay():
    out = scrub_env({n: "x" for n in GO + STAY}, True)
    assert not set(GO) & set(out), set(GO) & set(out)
    assert set(STAY) == set(out), set(STAY) ^ set(out)


def test_three_switches_of_claude_code_are_not_secrets_and_the_oauth_token_is_unchanged():
    switches = ("CLAUDE_CODE_SKIP_BEDROCK_AUTH", "CLAUDE_CODE_SKIP_VERTEX_AUTH", "CLAUDE_CODE_API_KEY_HELPER_TTL_MS")
    out = scrub_env({n: "1" for n in switches}, True)
    assert set(out) == set(switches)
    env = {"CLAUDE_CODE_OAUTH_TOKEN": "t"}
    assert scrub_env(env, True, keep=("CLAUDE_CODE_OAUTH_TOKEN",)) == env      # kept where the adapter lists it
    assert scrub_env(env, True) == {}                                         # dropped where nobody does


# --- N5: what the notice says -------------------------------------------------------------------------------------------

def test_the_notice_names_the_further_content_of_the_task_folder(root, monkeypatch, capsys):
    Runner(monkeypatch)
    _make_recorder(monkeypatch)
    assert _go(root, "--provider", "api_openai", ask=lambda p: "ja") == 0
    out = capsys.readouterr().out
    assert "kann außerdem die freigegebenen Strukturen früherer Projekte des Fachbereichs mit ihren Typlisten" in out
    assert "Empfehlungen und das Glossar des Fachbereichsprofils" in out


@pytest.mark.parametrize("pid, usual", [("claude_cli", "Anthropic"), ("vibe_cli", "Mistral")])
def test_a_command_line_provider_is_named_with_its_usual_service_and_the_limit_of_what_the_app_knows(root, monkeypatch, capsys, pid, usual):
    Runner(monkeypatch)
    _make_recorder(monkeypatch)
    assert _go(root, "--provider", pid, ask=lambda p: "ja") == 0
    out = capsys.readouterr().out
    assert f"spricht üblicherweise mit {usual}" in out
    assert "eigene Konfiguration des Programms auf diesem Rechner" in out and "die App nicht sehen" in out


def test_an_api_provider_has_no_such_sentence(root, monkeypatch, capsys):
    Runner(monkeypatch)
    _make_recorder(monkeypatch)
    assert _go(root, "--provider", "api_openai", ask=lambda p: "ja") == 0
    assert "üblicherweise" not in capsys.readouterr().out


def test_another_path_on_the_same_gateway_asks_again_and_the_old_form_asks_once_more(root, monkeypatch):
    Runner(monkeypatch)
    _make_recorder(monkeypatch)
    asked = []

    def yes(prompt):
        asked.append(prompt)
        return "ja"

    pdir = root / "projects" / "synthese"
    _settings('[api_openai]\nbase_url = "https://gateway.example/modell-a/v1?x=1"\n')
    assert _go(root, "--provider", "api_openai", ask=yes) == 0 and len(asked) == 1
    assert _go(root, "--provider", "api_openai", ask=yes) == 0 and len(asked) == 1       # the same address: not again
    _settings('[api_openai]\nbase_url = "https://gateway.example/modell-b/v1"\n')
    assert _go(root, "--provider", "api_openai", ask=yes) == 0 and len(asked) == 2       # another path: again
    assert State.load(pdir).data["disclosed"] == ["api_openai@https://gateway.example/modell-a/v1",
                                                  "api_openai@https://gateway.example/modell-b/v1"]    # no query kept
    state = State.load(pdir)
    state.data["disclosed"] = ["api_openai@https://gateway.example"]                       # a consent in the old form
    state.save()
    assert _go(root, "--provider", "api_openai", ask=yes) == 0 and len(asked) == 3
