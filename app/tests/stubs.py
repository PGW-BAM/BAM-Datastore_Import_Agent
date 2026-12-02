"""Stand-ins for the claude and vibe executables: a small Python program that records how it was called
and behaves as scenario.json next to it says."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from bam_app.providers.base import Task

STUB = r'''
import json, os, pathlib, sys, time
here = pathlib.Path(__file__).parent
sc = json.loads((here / "scenario.json").read_text(encoding="utf-8"))
args = sys.argv[1:]
if args[:1] == ["--version"]:
    time.sleep(sc.get("probe_sleep", 0))
    print(sc.get("version", "2.1.197 (Claude Code)")); sys.exit(0)
if args[:2] == ["auth", "status"]:
    time.sleep(sc.get("probe_sleep", 0))
    if "auth_stdout" in sc:
        print(sc["auth_stdout"]); sys.exit(0)
    ok = sc.get("logged_in", True)
    print(json.dumps({"loggedIn": ok, "authMethod": "claude.ai" if ok else "none"})); sys.exit(0 if ok else 1)
(here / "record.json").write_text(json.dumps({
    "args": args, "cwd": os.getcwd(), "stdin": "" if sys.stdin.isatty() else sys.stdin.read(),
    "env": {k: os.environ.get(k) for k in sc.get("env_probe", [])}}), encoding="utf-8")
for rel, text in sc.get("write", {}).items():
    p = pathlib.Path(rel); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text, encoding="utf-8")
if "--output-dir" in args and "export" in sc:
    d = pathlib.Path(args[args.index("--output-dir") + 1]); d.mkdir(parents=True, exist_ok=True)
    (d / "export.json").write_text(sc["export"] if isinstance(sc["export"], str) else json.dumps(sc["export"]),
                                   encoding="utf-8")
if "vibe_link_to" in sc and "--output-dir" in args:      # the model replaced the report folder by a link
    import shutil
    d = pathlib.Path(args[args.index("--output-dir") + 1]); shutil.rmtree(d, ignore_errors=True)
    if os.name == "nt":
        import _winapi; _winapi.CreateJunction(sc["vibe_link_to"], str(d))
    else:
        os.symlink(sc["vibe_link_to"], d)
while sc.get("flood"):
    sys.stdout.write("x" * 1000 + "\n"); sys.stdout.flush()
time.sleep(sc.get("sleep", 0))
sys.stderr.write(sc.get("stderr", ""))
print(sc["stdout"] if "stdout" in sc else json.dumps(sc.get("result", {})))
sys.exit(sc.get("exit", 0))
'''


def make(tmp_path: Path, **scenario) -> tuple[list[str], Path]:
    """Returns (command, folder). folder/record.json shows how the stub was called."""
    folder = tmp_path / "stub"
    folder.mkdir(exist_ok=True)
    (folder / "stub.py").write_text(STUB, encoding="utf-8")
    (folder / "scenario.json").write_text(json.dumps(scenario), encoding="utf-8")
    return [sys.executable, str(folder / "stub.py")], folder


def record(folder: Path) -> dict:
    return json.loads((folder / "record.json").read_text(encoding="utf-8"))


def task(tmp_path: Path, tier: str = "mittel", time_limit: int = 60, max_cost: float | None = 2.0) -> Task:
    work = tmp_path / "work"
    (work / "in").mkdir(parents=True, exist_ok=True)
    (work / "out").mkdir(exist_ok=True)
    (work / "AUFGABE.md").write_text("# Aufgabe: prd\n\nSchreiben Sie out/prd.md.\n", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md",), tier=tier,
                max_turns=30, max_cost=max_cost, time_limit=time_limit)
