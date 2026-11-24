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
    r = run_cli(script(tmp_path, "print('x' * 5000)"))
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
