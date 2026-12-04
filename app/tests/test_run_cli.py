import sys
import tempfile
import time

from bam_app.providers.base import run_cli
from bam_app.workspace import _process_runs


def script(tmp_path, code: str, name: str = "prog.py") -> list[str]:
    p = tmp_path / name
    p.write_text(code, encoding="utf-8")
    return [sys.executable, str(p)]


def test_output_and_exit_code(tmp_path):
    cmd = script(tmp_path, "import sys\nprint('hall\\u00f6chen'); sys.stderr.write('warn'); sys.exit(3)")
    r = run_cli(cmd, cwd=tmp_path, env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    assert r.code == 3 and "hallöchen" in r.stdout and r.stderr == "warn" and not r.timed_out and not r.missing


def test_invalid_utf8_is_replaced(tmp_path):
    cmd = script(tmp_path, "import sys\nsys.stdout.buffer.write(b'ok \\xff\\xfe end')")
    r = run_cli(cmd)
    assert r.code == 0 and r.stdout.startswith("ok ") and r.stdout.endswith(" end") and "�" in r.stdout


def test_output_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr("bam_app.providers.base.MAX_CLI_OUTPUT", 1000)
    # 3000 bytes: above the kept 1000, below the stop limit (MAX_CLI_OUTPUT * OUTPUT_STOP_FACTOR = 4000). With 5000
    # the program was stopped (code None) whenever the poll came before its end: a race on slow machines.
    r = run_cli(script(tmp_path, "print('x' * 3000)"))
    assert r.code == 0 and len(r.stdout) == 1000


def test_stdin_text_reaches_the_program(tmp_path):
    cmd = script(tmp_path, "import sys\nprint(sys.stdin.read())")
    assert run_cli(cmd, stdin_text="Grüße").stdout.strip() == "Grüße"


def test_without_stdin_text_the_program_gets_no_input(tmp_path):
    cmd = script(tmp_path, "import sys\nprint(repr(sys.stdin.read()))")
    r = run_cli(cmd)
    assert r.code == 0 and r.stdout.strip() == "''"


def test_cwd_and_env(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    cmd = script(tmp_path, "import os\nprint(os.getcwd()); print(os.environ.get('BAM_X'))")
    r = run_cli(cmd, cwd=work, env={**__import__("os").environ, "BAM_X": "da"})
    lines = r.stdout.split()
    assert lines[0].lower() == str(work).lower() and lines[1] == "da"


def test_missing_program(tmp_path):
    r = run_cli(["dieses-programm-gibt-es-nicht-xyz"])
    assert r.missing and r.code is None and not r.timed_out


def test_other_start_errors_do_not_raise(tmp_path):
    r = run_cli([str(tmp_path)])             # a folder is no program
    assert r.code is None and not r.missing and r.stderr
    r = run_cli([sys.executable, "-c", "pass"], cwd=tmp_path / "gibt-es-nicht")
    assert r.code is None and not r.missing and r.stderr
    r = run_cli([])
    assert r.code is None and not r.timed_out


def test_temporary_files_are_removed(tmp_path, monkeypatch):
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    run_cli(script(tmp_path, "print(1)"), stdin_text="x")
    run_cli(script(tmp_path, "import time; time.sleep(30)", "slow.py"), timeout=1)
    run_cli(["dieses-programm-gibt-es-nicht-xyz"])
    assert list(tmp.iterdir()) == []


def test_time_limit_stops_the_whole_process_tree(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    code = (
        "import subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
        "print('started', flush=True)\n"
        "time.sleep(120)\n"
    )
    t0 = time.monotonic()
    r = run_cli(script(tmp_path, code), timeout=4)
    took = time.monotonic() - t0
    assert r.timed_out and r.code is None and "started" in r.stdout
    assert took < 15, took
    pid = int(pidfile.read_text())
    deadline = time.monotonic() + 10
    while _process_runs(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _process_runs(pid)


# --- the runner stops the program on every way out ---------------------------------------------------------------

import os  # noqa: E402
import subprocess  # noqa: E402

import pytest  # noqa: E402

from bam_app.providers import base  # noqa: E402


def wait_gone(pid: int, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while _process_runs(pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    return not _process_runs(pid)


def test_ctrl_c_stops_the_program_and_cleans_up(tmp_path, monkeypatch):
    pidfile = tmp_path / "prog.pid"
    cmd = script(tmp_path, f"import os, time\nopen({str(pidfile)!r}, 'w').write(str(os.getpid()))\ntime.sleep(120)\n")
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp))
    real = subprocess.Popen

    class Interrupted(real):
        def wait(self, timeout=None):
            if timeout == base.POLL_SECONDS and pidfile.exists() and pidfile.read_text():
                raise KeyboardInterrupt
            return super().wait(timeout)

    monkeypatch.setattr(subprocess, "Popen", Interrupted)
    with pytest.raises(KeyboardInterrupt):
        run_cli(cmd, timeout=60)
    monkeypatch.undo()
    assert wait_gone(int(pidfile.read_text()))
    assert [p for p in tmp_path.glob("tmp/*")] == []


def test_a_quick_program_returns_without_a_fixed_delay(tmp_path):
    cmd = script(tmp_path, "pass")
    run_cli(cmd)                                   # warm up
    t0 = time.monotonic()
    r = run_cli(cmd, timeout=30)
    assert r.code == 0 and time.monotonic() - t0 < 1.0


def test_too_much_output_stops_the_program(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "MAX_CLI_OUTPUT", 2000)
    cmd = script(tmp_path, "import sys\nwhile True:\n    sys.stdout.write('x' * 1000 + '\\n'); sys.stdout.flush()\n")
    t0 = time.monotonic()
    r = run_cli(cmd, timeout=60)
    assert r.too_much and r.code is None and not r.timed_out and not r.missing
    assert time.monotonic() - t0 < 30
    assert len(r.stdout) <= 2000 and r.stderr.rstrip().endswith("abgeschnitten.")


@pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
def test_a_grandchild_that_outlives_its_parent_dies_with_the_run(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    middle = ("import subprocess, sys\n"
              "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
              f"open({str(pidfile)!r}, 'w').write(str(g.pid))\n")
    code = ("import subprocess, sys\n"
            f"subprocess.Popen([sys.executable, '-c', {middle!r}]).wait()\n")
    r = run_cli(script(tmp_path, code), timeout=60)
    assert r.code == 0
    assert wait_gone(int(pidfile.read_text()))


@pytest.mark.skipif(os.name == "nt", reason="process groups")
def test_a_grandchild_is_killed_after_a_normal_exit_too(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    code = ("import subprocess, sys\n"
            "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            f"open({str(pidfile)!r}, 'w').write(str(g.pid))\n")
    assert run_cli(script(tmp_path, code), timeout=60).code == 0
    assert wait_gone(int(pidfile.read_text()))


@pytest.mark.skipif(os.name != "nt", reason="cmd.exe reads the arguments of a .cmd file")
def test_a_cmd_program_gets_no_argument_cmd_would_misread(tmp_path):
    marker = tmp_path / "ran.txt"
    prog = tmp_path / "shim.cmd"
    prog.write_text(f"@echo ran> \"{marker}\"\r\n", encoding="utf-8")
    for bad in ("a&b", "50%", "x y", '"q"', "a|b", "a^b", "(x)", "a!b", "a<b"):
        r = run_cli([str(prog), "--ok", bad])
        assert r.code is None and not r.missing and ".cmd" in r.stderr and bad in r.stderr, bad
        assert not marker.exists(), bad
    assert run_cli([str(prog), "-p", "--max-turns", "30", "claude-sonnet-5-5"]).code == 0
    assert marker.exists()


def test_a_vanished_folder_is_not_reported_as_a_missing_program(tmp_path, monkeypatch):
    folder = tmp_path / "w"
    folder.mkdir()

    def vanishing(*a, **k):                  # the folder is gone between the check and the start
        folder.rmdir()
        raise FileNotFoundError("weg")

    monkeypatch.setattr(subprocess, "Popen", vanishing)
    r = run_cli([sys.executable, "-c", "pass"], cwd=folder)
    assert not r.missing and r.code is None and "Arbeitsordner" in r.stderr


