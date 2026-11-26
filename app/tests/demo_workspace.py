"""Build a work folder and a replay folder for a demonstration of the web pages without any AI provider.

    python app/tests/demo_workspace.py <empty folder>

It writes <folder>/arbeitsordner (the finished test project synthese and a new project neu) and <folder>/abspielen
(the prepared results of the test project: the interview ends after the first question) and prints the command:

    python -m bam_app serve --no-browser --workspace <folder>/arbeitsordner --replay <folder>/abspielen --offline

The replayed run asks the first interview question, then shows checkpoint A with the review page; signing in to
openBIS is not possible in this demonstration (there is no instance).
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for path in (HERE.parent, HERE.parents[1] / "tools", HERE.parents[1] / "tools" / "tests", HERE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def build(target: Path) -> tuple[Path, Path]:
    import kit
    from test_second_project import make_repo
    from test_web_worker import replay_folder
    target = Path(target).resolve()
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} ist nicht leer.")
    workspace = make_repo(target / "arbeitsordner")
    kit.new_project(workspace)
    staging = target / "vorlage"
    staging.mkdir(parents=True)
    replay = replay_folder(workspace, staging)          # writes <staging>/replay
    final = target / "abspielen"
    replay.rename(final)
    staging.rmdir()
    return workspace, final


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__)
        return 2
    workspace, replay = build(Path(args[0]))
    print(f'python -m bam_app serve --no-browser --workspace "{workspace}" --replay "{replay}" --offline')
    return 0


if __name__ == "__main__":
    sys.exit(main())
