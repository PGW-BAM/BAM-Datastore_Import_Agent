"""The desktop shortcut (bam_app/shortcut.py) with a fake PowerShell runner: nothing real is started."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bam_app import shortcut


class Fake:
    def __init__(self, code=0, out="", raises=None):
        self.code, self.out, self.raises = code, out, raises
        self.calls: list[tuple[list[str], dict, int]] = []

    def __call__(self, args, env, timeout):
        self.calls.append((list(args), dict(env), timeout))
        if self.raises:
            raise self.raises
        return self.code, self.out


ROOT = Path("C:/Programme/BAM App/Wurzel")


def test_create_builds_one_powershell_call_with_paths_in_the_environment():
    fake = Fake()
    assert shortcut.create(ROOT, run=fake) == ""
    assert len(fake.calls) == 1
    args, env, timeout = fake.calls[0]
    assert args[:4] == ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
    assert len(args) == 5
    assert timeout == 20
    command = args[4]
    assert str(ROOT) not in command and str(ROOT / "start_app.bat") not in command
    assert "Program" not in command and "Wurzel" not in command
    assert "BAM Data Store.lnk" in command
    assert "WindowStyle" in command and "7" in command
    assert "GetFolderPath" in command
    assert str(ROOT / "start_app.bat") in env.values()
    assert str(ROOT) in env.values()


@pytest.mark.parametrize("odd", ["a'b", 'a"b', "a & b", "a b'; Remove-Item x #", "a`b$(x)", "%PATH%"])
def test_odd_paths_cannot_change_the_command(odd):
    plain, strange = Fake(), Fake()
    shortcut.create(ROOT, run=plain)
    shortcut.create(Path("C:/") / odd, run=strange)
    assert strange.calls[0][0] == plain.calls[0][0]
    values = strange.calls[0][1].values()
    assert str(Path("C:/") / odd / "start_app.bat") in values
    assert str(Path("C:/") / odd) in values


def test_failure_gives_a_sentence():
    result = shortcut.create(ROOT, run=Fake(code=1, out="boom"))
    assert result and "Verknüpfung" in result


def test_timeout_gives_a_sentence():
    result = shortcut.create(ROOT, run=Fake(raises=subprocess.TimeoutExpired("powershell", 20)))
    assert result and "Verknüpfung" in result


def test_missing_powershell_gives_a_sentence():
    assert shortcut.create(ROOT, run=Fake(raises=FileNotFoundError("powershell"))) != ""


def test_any_other_error_is_a_sentence_too():
    assert shortcut.create(ROOT, run=Fake(raises=RuntimeError("x"))) != ""


def test_exists_reads_the_answer():
    yes = Fake(out="ja\r\n")
    assert shortcut.exists(run=yes) is True
    command = yes.calls[0][0][4]
    assert "BAM Data Store.lnk" in command and "GetFolderPath" in command
    assert shortcut.exists(run=Fake(out="nein")) is False


def test_exists_never_raises():
    assert shortcut.exists(run=Fake(raises=subprocess.TimeoutExpired("p", 20))) is False
    assert shortcut.exists(run=Fake(raises=OSError("x"))) is False
    assert shortcut.exists(run=Fake(code=1, out="ja")) is False


def test_default_root_is_the_repository_root():
    fake = Fake()
    shortcut.create(run=fake)
    target = [v for v in fake.calls[0][1].values() if v.endswith("start_app.bat")]
    assert target and Path(target[0]).parent == Path(shortcut.__file__).resolve().parents[2]
