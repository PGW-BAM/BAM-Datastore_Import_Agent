from bam_app.providers.base import ProviderError, RunResult, Task, scrub_env
from bam_app.providers.fake import FakeProvider, replay


def make_task(tmp_path, writable=("a.json", "sub/b.md")):
    work = tmp_path / "work"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=tuple(writable),
                tier="mittel", max_turns=30, max_cost=2.0, time_limit=900)


def test_replay_copies_only_the_writable_files(tmp_path):
    src = tmp_path / "src"
    (src / "sub").mkdir(parents=True)
    (src / "a.json").write_text("{}", encoding="utf-8")
    (src / "sub" / "b.md").write_text("b", encoding="utf-8")
    (src / "other.txt").write_text("x", encoding="utf-8")
    task = make_task(tmp_path)
    p = FakeProvider(replay(src))
    r = p.run(task)
    assert r.ok and p.calls == [task] and p.probe().ready
    assert (task.out / "a.json").exists() and (task.out / "sub" / "b.md").read_text(encoding="utf-8") == "b"
    assert not (task.out / "other.txt").exists()


def test_handler_can_fail(tmp_path):
    p = FakeProvider(lambda task: RunResult(ok=False, error=ProviderError.LIMIT, message="Kontingent verbraucht"))
    r = p.run(make_task(tmp_path))
    assert not r.ok and r.error is ProviderError.LIMIT


def test_scrub_env_always_removes_the_openbis_token():
    env = {"OPENBIS_TOKEN": "t", "ANTHROPIC_API_KEY": "k", "PATH": "p"}
    assert scrub_env(env, personal_account=False, key_vars=("ANTHROPIC_API_KEY",)) == {"ANTHROPIC_API_KEY": "k", "PATH": "p"}
    assert scrub_env(env, personal_account=True, key_vars=("ANTHROPIC_API_KEY",)) == {"PATH": "p"}
    assert env["OPENBIS_TOKEN"] == "t"  # the caller's dict is untouched


import pytest


def test_scrub_env_ignores_case_and_missing_keys():
    env = {"openbis_token": "t", "OpenBIS_Token": "t2", "anthropic_api_key": "k", "Path": "p"}
    assert scrub_env(env, personal_account=True, key_vars=("ANTHROPIC_API_KEY", "MISTRAL_API_KEY")) == {"Path": "p"}
    assert scrub_env(env, personal_account=False, key_vars=("ANTHROPIC_API_KEY",)) == {"anthropic_api_key": "k", "Path": "p"}


def test_error_reads_the_same_on_every_python():
    assert f"{ProviderError.LIMIT}" == "limit" and ProviderError.LIMIT == "limit"


@pytest.mark.parametrize("bad", ["../x.md", "/etc/x", "C:/x", "a\\b.md", "", "a/../../x"])
def test_task_refuses_write_targets_outside_out(tmp_path, bad):
    with pytest.raises(ValueError):
        make_task(tmp_path, writable=("ok.md", bad))


def test_replay_skips_what_the_source_does_not_have_and_cost_is_unknown(tmp_path):
    (tmp_path / "src").mkdir()
    task = make_task(tmp_path)
    r = FakeProvider(replay(tmp_path / "src")).run(task)
    assert r.ok and r.cost is None and list(task.out.iterdir()) == []


def test_scrub_env_drops_every_openbis_or_pybis_variable():
    env = {"OPENBIS_PAT": "a", "pybis_token": "b", "My_OpenBIS_Url": "c", "PATH": "p"}
    assert scrub_env(env, personal_account=False) == {"PATH": "p"}
