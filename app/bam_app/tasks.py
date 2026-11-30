"""Run one AI task: build the work folder, call the provider, check, let it correct, take the files over.

The provider only ever sees projects/<name>/.work/<run>/ with in/ (copies), out/ (its result) and AUFGABE.md.
Three rules hold on every path through this module:

- Nothing reaches the project before the checks pass, and then all files of the result or none.
- A run that fails for any reason leaves the project and its state as they were, so every task can be repeated.
  Where that cannot be kept (a file is locked while the engine puts things back), the result says exactly what is left.
- What the provider leaves in the work folder is untrusted. The engine never follows a link there (symbolic link,
  Windows junction), never trusts in/ after a run, and takes over only the file names the task declares.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import stat
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import backend, i18n, tiers, validators
from . import profile as profiles
from .providers.base import Provider, ProviderError, RunResult, Task
from .state import FILE as STATE_FILE
from .state import State
from .validators import RunDirs
from .workspace import Workspace

PROMPTS = Path(__file__).resolve().parent / "prompts"
MAX_FIXES = 2      # correction runs per task
MAX_PARTS = 40     # partial runs per task (large projects: one per object type or series); more means a bug in a TaskSpec
OLD, NEW = ".alt", ".neu"     # what was there before a takeover, and what is about to be swapped in
FIX_NOTE = ("Der letzte Stand hat die Prüfung nicht bestanden. Lesen Sie in/pruefung.md und beheben Sie genau diese "
            "Punkte. Der letzte Stand liegt bereits unter out/; ändern Sie nur, was nötig ist.")
REVIEW_FEEDBACK_NOTE = ("Die Person hat Änderungen verlangt: in/aenderungswunsch.md. Was dort verlangt ist, ist kein "
                        "Fehler, auch wenn es vom PRD abweicht.")
UNCHANGED = "Am Projekt wurde nichts geändert."


@dataclass(frozen=True)
class Part:
    label: str = ""
    note: str = ""


@dataclass(frozen=True)
class TaskSpec:
    id: str
    inputs: tuple[str, ...]           # see _sources
    outputs: tuple[str, ...]          # project-relative, must exist after the run
    optional_outputs: tuple[str, ...] = ()
    check: Callable[[RunDirs], list[str]] = lambda d: []
    next_part: Callable[[Path, list[Path]], "Part | None"] | None = None   # (project dir, out dirs so far)

    @property
    def writable(self) -> tuple[str, ...]:
        return self.outputs + self.optional_outputs


@dataclass
class Ctx:
    ws: Workspace
    name: str
    provider: Provider
    state: State
    profile: profiles.Profile | None = None           # recommendations and glossary for the instructions
    rule: profiles.ProviderRule | None = None         # which providers the division allows (profiles.provider_rule)
    on_event: Callable | None = None
    model_choice: str = tiers.BY_TASK                 # settings: one tier's model for all tasks, or by task

    @property
    def pdir(self) -> Path:
        return self.ws.project_dir(self.name)

    @property
    def language(self) -> str:
        """de or en, from project.yaml (design 2026-11-30); read each time, so a run never keeps an old value."""
        return i18n.project_language(self.ws, self.name)


@dataclass
class TaskResult:
    ok: bool = False
    errors: list[str] = field(default_factory=list)
    provider_error: ProviderError | None = None
    hints: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)      # for the person, also after a successful run
    setup_problem: bool = False     # the task could not run or be checked or taken over: not the AI's fault
    runs: int = 0
    cost: float = 0.0
    cost_unknown: bool = False      # a run reported no cost: `cost` is only the known part
    cost_by_provider: bool = False  # `cost` holds figures the endpoint itself named ("laut Anbieter"), not only estimates
    workdirs: list[Path] = field(default_factory=list)


# --------------------------------------------------------------------------------------------
# files in the work folder: never through a link


def _is_link(path) -> bool:
    """A symbolic link, a Windows junction or any other reparse point."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT


def _remove_link(path) -> None:
    """Remove the link itself, never what it points to."""
    try:
        os.rmdir(path)        # junctions and links to folders
    except OSError:
        os.unlink(path)


def _delete(path) -> None:
    """Delete one file, also a read-only one (Windows refuses those). Never called on a link."""
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        os.unlink(path)


def _rmtree(folder: Path) -> None:
    """Remove a folder, also with read-only files in it. Links are not followed and not touched beyond removal."""

    def again(function, path, exc):
        if _is_link(path):
            raise exc if isinstance(exc, BaseException) else exc[1]      # onexc passes the exception, onerror exc_info
        os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
        function(path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=again)
    else:
        shutil.rmtree(folder, onerror=again)


def _strip_links(folder: Path) -> None:
    """Remove every link below a folder, unfollowed. After a run nothing in a work folder may lead out of it."""
    for entry in list(os.scandir(folder)):
        if _is_link(entry.path):
            _remove_link(entry.path)
        elif entry.is_dir(follow_symlinks=False):
            _strip_links(Path(entry.path))


def _files(folder: Path) -> list[Path]:
    """The regular files below a folder, sorted. Links are neither listed nor followed."""
    found: list[Path] = []
    if not Path(folder).is_dir() or _is_link(folder):
        return found
    for entry in sorted(os.scandir(folder), key=lambda e: e.name):
        if _is_link(entry.path):
            continue
        if entry.is_dir(follow_symlinks=False):
            found += _files(Path(entry.path))
        elif entry.is_file(follow_symlinks=False):
            found.append(Path(entry.path))
    return found


def _has_exact(path: Path) -> bool:
    """Is there an entry with exactly this spelling? (Path.exists does not tell on Windows.)"""
    try:
        return path.name in os.listdir(path.parent)
    except OSError:
        return False


def _clean_out(out: Path, writable: tuple[str, ...]) -> None:
    """Leave under out/ only regular files the task asked for.

    Links of any kind are removed unfollowed. Foreign files, hard links to files elsewhere and emptied folders are
    deleted. A file whose name differs from the expected one only in upper and lower case gets the expected
    spelling (Windows does not tell them apart, the takeover does); if the expected spelling is there as well, the
    variant is deleted.
    """
    if _is_link(out):
        _remove_link(out)
    out.mkdir(exist_ok=True)       # a provider may have removed the folder
    wanted = {w.casefold(): w for w in writable}

    def clean(folder: Path, rel: str) -> None:
        for entry in list(os.scandir(folder)):
            name = rel + entry.name
            if _is_link(entry.path):
                _remove_link(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                clean(Path(entry.path), name + "/")
                if not any(os.scandir(entry.path)):
                    os.rmdir(entry.path)
            elif name.casefold() not in wanted or os.lstat(entry.path).st_nlink > 1:
                _delete(entry.path)
            elif name != wanted[name.casefold()]:
                target = out / wanted[name.casefold()]
                if _has_exact(target):
                    _delete(entry.path)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(entry.path, target)

    clean(out, "")
    for path in _files(out):       # a BOM helps no reader of these files and breaks some (tools and later steps read plain UTF-8)
        with open(path, "rb") as f:
            data = f.read()
        if data.startswith(b"\xef\xbb\xbf"):
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)       # a read-only file must not make the rewrite fail
            with open(path, "wb") as f:
                f.write(data[3:])


def _retry(action: Callable, *args) -> None:
    """Run a file operation with a short retry: on Windows a virus scanner may hold a file for a moment."""
    for attempt in range(5):
        try:
            action(*args)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.1)


def _replace(src: Path, dst: Path) -> None:
    _retry(os.replace, src, dst)


# --------------------------------------------------------------------------------------------
# the work folder of one run


def _sources(ctx: Ctx, spec: TaskSpec) -> list[tuple[Path, str, bool]]:
    """(source, name under in/, optional) per input.

    "prd.md"                        file of the project
    "inventory.md?"                 optional
    "@catalog"                      generated/catalog.json of the workspace -> in/catalog.json
    "@inventory"                    the project's inventory export -> in/inventory.json
    "@repo:workflow/x.md"           file of the app's repo -> in/x.md
    "@repo:templates/prd.md=a/b.md" same, under another name
    """
    out = []
    for item in spec.inputs:
        optional = item.endswith("?")
        item = item.rstrip("?")
        if item == "@catalog":
            out.append((ctx.ws.root / "generated" / "catalog.json", "catalog.json", optional))
        elif item == "@inventory":
            out.append((ctx.ws.load(ctx.name)["inventory"], "inventory.json", optional))
        elif item.startswith("@repo:"):
            src, _, rel = item[6:].partition("=")
            out.append((backend.REPO / src, rel or Path(src).name, optional))
        else:
            out.append((ctx.pdir / item, item, optional))
    return out


def _workdir(pdir: Path, task_id: str) -> Path:
    """A new folder .work/<number>-<task>. Short on purpose: a Windows path ends at 260 characters."""
    base = pdir / ".work"
    base.mkdir(exist_ok=True)
    numbers = [int(p.name.split("-")[0]) for p in base.iterdir() if p.name.split("-")[0].isdigit()]
    n = max(numbers, default=0) + 1
    while True:
        work = base / f"{n:03d}-{task_id[:12]}"
        try:
            work.mkdir()
            break
        except FileExistsError:
            n += 1
    (work / "in").mkdir()
    (work / "out").mkdir()
    return work


def _fill(ctx: Ctx, spec: TaskSpec, work: Path, extra: dict | None, feedback: str | None,
          revision: str | None = None) -> None:
    for src, rel, optional in _sources(ctx, spec):
        if not src.is_file():
            if optional:
                continue
            raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)       # content only: a read-only source must not make a read-only copy
    for rel, content in (extra or {}).items():
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            if not content.is_file():
                raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
            shutil.copyfile(content, dst)
        else:
            dst.write_text(content if isinstance(content, str) else json.dumps(content, indent=1, ensure_ascii=False),
                           encoding="utf-8")
    if feedback:
        (work / "in" / "feedback.md").write_text(feedback, encoding="utf-8")
    if revision:
        (work / "in" / "revision.md").write_text(revision, encoding="utf-8")


def _instructions(ctx: Ctx, spec: TaskSpec, part: Part, work: Path) -> str:
    def read(n: str) -> str:
        return (PROMPTS / n).read_text(encoding="utf-8").strip()

    files = [p.relative_to(work).as_posix() for p in _files(work / "in")]
    lines = [f"# Aufgabe: {spec.id}" + (f" ({part.label})" if part.label else ""), "", read(f"{spec.id}.md"), ""]
    if part.note:
        lines += ["## Dieser Teil", "", "Dieser Lauf bearbeitet nur den folgenden Teil der Aufgabe. Wo der Teil von der "
                  "Aufgabe oben abweicht, gilt der Teil.", "", part.note, ""]
    if (work / "in" / "feedback.md").exists():
        lines += ["## Änderungswünsche", "", "Die Person hat Änderungen verlangt: in/feedback.md. Der bisherige Stand "
                  "liegt unter out/. Ändern Sie nur, was verlangt ist.", ""]
    if (work / "in" / "revision.md").exists():
        lines += ["## Überarbeitung", "", "Der bisherige Stand liegt unter out/. Der Anlass der Überarbeitung steht in "
                  "in/revision.md. Ändern Sie nur, was dafür nötig ist.", ""]
    lines += ["## Regeln", "", read("_regeln.md"), ""]
    if ctx.language == "en":         # a German project gets no section: its AUFGABE.md stays as it was
        lines += ["## Sprache der Ergebnisse", "", read("_sprache_en.md"), ""]
    rec = profiles.recommendations_md(ctx.profile)
    if rec:
        lines += ["## Empfehlungen des Fachbereichs", "", rec, ""]
    lines += ["## Dateien", "", "Eingaben (nur lesen):", *[f"- {f}" for f in files], "",
              "Schreiben Sie genau diese Dateien:", *[f"- out/{o}" for o in spec.outputs],
              *[f"- out/{o} (nur wenn nötig)" for o in spec.optional_outputs], "",
              "Schreiben Sie nichts anderes und greifen Sie auf nichts außerhalb dieses Ordners zu.", ""]
    return "\n".join(lines)


def _run_once(ctx: Ctx, spec: TaskSpec, part: Part, tier: str, size: str, res: TaskResult, *,
              extra: dict | None = None, feedback: str | None = None, revision: str | None = None,
              seed: Path | None = None, seed_project: bool = False) -> Path | None:
    """One provider run. Returns its cleaned out/ folder, or None when it could not run or failed (res says why)."""
    work = _workdir(ctx.pdir, spec.id)
    try:
        _fill(ctx, spec, work, extra, feedback, revision)
    except FileNotFoundError as e:      # the project is not ready for this task: nothing a provider could do
        res.errors, res.setup_problem = [str(e)], True
        return None
    if seed is not None:
        for src in _files(seed):        # the last result, so that a correction or a further part edits, not rewrites
            dst = work / "out" / src.relative_to(seed)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
    elif seed_project:
        for rel in spec.writable:
            if (ctx.pdir / rel).is_file():
                (work / "out" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ctx.pdir / rel, work / "out" / rel)
    (work / "AUFGABE.md").write_text(_instructions(ctx, spec, part, work), encoding="utf-8")
    turns, cost, seconds = tiers.limits(tier, size)
    model_tier = tiers.model_tier(tier, ctx.model_choice)      # whose model works; the limits above stay the task's
    (work / "lauf.json").write_text(json.dumps({"task": spec.id, "part": part.label, "tier": tier, "model_tier": model_tier,
                                                "provider": ctx.provider.id,
                                                "started": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    task = Task(id=spec.id, part=part.label, workdir=work, instructions=work / "AUFGABE.md", writable=spec.writable,
                tier=model_tier, max_turns=turns, max_cost=cost, time_limit=seconds)
    try:
        r = ctx.provider.run(task, ctx.on_event)
    except Exception as e:  # noqa: BLE001 - a failing adapter must not take the app down
        r = RunResult(ok=False, error=ProviderError.OTHER,
                      message=f"Der KI-Anbieter ist mit einem Fehler abgebrochen ({type(e).__name__}: {e}).")
    res.runs += 1
    res.workdirs.append(work)
    res.cost += r.cost or 0.0
    res.cost_unknown = res.cost_unknown or r.cost is None
    res.cost_by_provider = res.cost_by_provider or (r.cost is not None and r.cost_by_provider)
    if _is_link(work) or not work.is_dir():      # the work folder itself was replaced or removed: nothing in it counts
        if _is_link(work):
            _remove_link(work)
        res.provider_error = ProviderError.OTHER
        res.errors = ["Der KI-Anbieter hat seinen Arbeitsordner entfernt oder durch eine Verknüpfung ersetzt."]
        return None
    _strip_links(work)       # before anything of the engine (checks, review, a later seed) touches the folder again
    if not r.ok:
        res.provider_error = r.error or ProviderError.OTHER
        res.errors = [r.message or f"Der KI-Anbieter hat die Aufgabe nicht beendet ({res.provider_error.value})."]
        return None
    _clean_out(work / "out", spec.writable)
    return work / "out"


def _check_dirs(ctx: Ctx, final: Path) -> RunDirs:
    """What a check gets to see. Its scratch folder <work>/check is made new by the engine: whatever a provider
    left under that name is removed first, a link unfollowed. Checks write there, so it must not lead anywhere."""
    scratch = final.parent / "check"
    if _is_link(scratch):
        _remove_link(scratch)
    elif scratch.is_dir():
        _rmtree(scratch)
    elif os.path.lexists(scratch):
        _delete(scratch)
    scratch.mkdir()
    return RunDirs(pdir=ctx.pdir, work=final.parent, out=final)


# --------------------------------------------------------------------------------------------
# review and takeover


def _review(ctx: Ctx, spec: TaskSpec, final: Path, tier: str, size: str, res: TaskResult,
            extra: dict | None, feedback: str | None, revision: str | None = None) -> tuple[list[str], list[dict]] | None:
    """A second run with a fresh context reads inputs and result and writes findings only.

    Its inputs are built again from the sources, not taken from the folder of the run it reviews: a provider can
    edit its own in/. A change request of the person is passed on, so that the reviewer does not report what the
    person asked for as a deviation. Returns (errors, hints), or None when the run failed.
    """
    files: dict = dict(extra or {})
    files.update({f"ergebnis/{p.relative_to(final).as_posix()}": p for p in _files(final)})
    files["aufgabe_geprueft.md"] = PROMPTS / f"{spec.id}.md"
    if feedback:
        files["aenderungswunsch.md"] = feedback
    if revision:
        files["anlass_ueberarbeitung.md"] = revision
    inputs = spec.inputs if {"prd.md", "prd.md?"} & set(spec.inputs) else (*spec.inputs, "prd.md?")
    review = TaskSpec(id="gegenpruefung", inputs=inputs, outputs=("befunde.json",), check=validators.findings)
    part = Part(f"zu {spec.id}", REVIEW_FEEDBACK_NOTE if feedback else "")
    out = _run_once(ctx, review, part, tier, size, res, extra=files)
    if out is None:
        return None
    unusable = [{"art": "hinweis", "stelle": "", "regel": "",
                 "text": "Die Gegenprüfung lieferte kein gültiges Ergebnis und wurde nicht berücksichtigt."}]
    if not (out / "befunde.json").is_file() or review.check(_check_dirs(ctx, out)):
        return [], unusable
    try:
        found = json.loads((out / "befunde.json").read_text(encoding="utf-8-sig"))["befunde"]
    except (OSError, ValueError, KeyError, TypeError):
        return [], unusable
    errors = [f"Gegenprüfung: {b['stelle']}: {b['text']} (Regel: {b['regel']})" for b in found if b["art"] == "fehler"]
    return errors, [b for b in found if b["art"] == "hinweis"]


OPEN_FINDINGS = ("Die Gegenprüfung hat Bedenken gemeldet, die die Korrektur nicht ausräumen konnte. Das geprüfte Ergebnis "
                 "ist übernommen; die Bedenken stehen bei den Hinweisen. Bitte sehen Sie sie vor der Freigabe an.")


def _open_finding(error: str) -> dict:
    """An error of the review that stays open: shown at the gate like a hint, marked as an error."""
    return {"art": "fehler", "stelle": "", "regel": "", "text": error}


def _leftovers(pdir: Path, spec: TaskSpec) -> list[str]:
    """Files a takeover that was cut off (power, crash) left next to the files of this task."""
    found = []
    for rel in spec.writable:
        for suffix in (OLD, NEW):
            path = (pdir / rel).with_name(Path(rel).name + suffix)
            if os.path.lexists(path):
                found.append(path.relative_to(pdir).as_posix())
    return found


class _Takeover:
    """Copy a checked result into the project: all files or none.

    apply() first stages every file next to its target (<name>.neu), then swaps them in and keeps what was there as
    <name>.alt until finish(). Optional outputs that the new result does not contain are removed from the project,
    so that no leftover of an older result stays next to files it was never checked with. rollback() undoes apply()
    and returns what it could not put back.
    """

    def __init__(self, final: Path, pdir: Path, spec: TaskSpec):
        self.pdir = pdir
        self.required = [final / rel for rel in spec.outputs]
        self.pairs = [(final / rel, pdir / rel) for rel in spec.writable if (final / rel).is_file()]
        self.stale = [pdir / rel for rel in spec.optional_outputs if not (final / rel).is_file() and (pdir / rel).is_file()]
        self.staged: list[Path] = []
        self.done: list[tuple[Path, Path | None]] = []     # (target, what was there before, moved aside)

    @staticmethod
    def _aside(target: Path) -> Path | None:
        if not target.exists():
            return None
        backup = target.with_name(target.name + OLD)
        _replace(target, backup)
        return backup

    def apply(self) -> None:
        for src in self.required:       # the checks ran on these files; they must still be what was checked
            if _is_link(src) or not src.is_file():
                raise OSError(f"{src.name} fehlt im geprüften Ergebnis oder ist keine gewöhnliche Datei mehr")
        for src, target in self.pairs:
            if _is_link(src) or not stat.S_ISREG(os.lstat(src).st_mode):     # checked once more right before the copy
                raise OSError(f"{src.name} ist keine gewöhnliche Datei")
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + NEW)
            self.staged.append(tmp)
            shutil.copyfile(src, tmp)
        for (_src, target), tmp in zip(self.pairs, self.staged):
            backup = self._aside(target)
            self.done.append((target, backup))
            _replace(tmp, target)
        for target in self.stale:
            backup = self._aside(target)
            self.done.append((target, backup))

    def rollback(self) -> list[str]:
        left = []
        for target, backup in reversed(self.done):
            rel = target.relative_to(self.pdir).as_posix()
            try:
                if backup is not None:
                    _replace(backup, target)        # the old file back over whatever is there now
                elif os.path.lexists(target):
                    _retry(os.unlink, target)
            except OSError:
                left.append(f"{rel} (der alte Stand liegt in {backup.name})" if backup is not None
                            else f"{rel} (neu, gehört nicht ins Projekt)")
        for tmp in self.staged:
            try:
                if os.path.lexists(tmp):
                    _retry(os.unlink, tmp)
            except OSError:
                left.append(tmp.relative_to(self.pdir).as_posix())
        self.done.clear()
        return left

    def finish(self) -> list[str]:
        """Delete what was kept for a rollback. Returns the backups that could not be deleted."""
        left = []
        for _target, backup in self.done:
            if backup is not None and os.path.lexists(backup):
                try:
                    _retry(_delete, backup)
                except OSError:
                    left.append(backup.relative_to(self.pdir).as_posix())
        return left


class _StateFiles:
    """The state files of a project as they are on disk, to put them back byte for byte when a takeover fails.
    Saving the restored state instead would rotate the unwanted state into the backup file."""

    NAMES = (STATE_FILE, STATE_FILE + ".bak", "STATUS.md")

    def __init__(self, pdir: Path):
        self.pdir = pdir
        self.kept = {n: (pdir / n).read_bytes() if (pdir / n).is_file() else None for n in self.NAMES}

    def restore(self) -> list[str]:
        left = []
        for n, content in self.kept.items():
            path = self.pdir / n
            try:
                if content is None:
                    if os.path.lexists(path):
                        _retry(os.unlink, path)
                elif not path.is_file() or path.read_bytes() != content:
                    tmp = path.with_name(n + ".restore")
                    tmp.write_bytes(content)
                    _replace(tmp, path)
            except OSError:
                left.append(n)
        for n in self.NAMES:
            try:
                (self.pdir / (n + ".restore")).unlink(missing_ok=True)
            except OSError:
                pass
        try:
            (self.pdir / (STATE_FILE + ".tmp")).unlink(missing_ok=True)
        except OSError:
            pass
        return left


# --------------------------------------------------------------------------------------------
# the engine


def run_task(ctx: Ctx, spec: TaskSpec, extra: dict | None = None, feedback: str | None = None,
             revision: str | None = None) -> TaskResult:
    """Run a task to the end. The caller holds the project lock.

    Never raises for what can go wrong with files, checks, the provider or the engine itself: the result says what
    happened. Only an interruption (Ctrl+C, a cancelled worker) passes through, after the project was put back.
    """
    res = TaskResult()
    try:
        _run(ctx, spec, extra, feedback, revision, res)
    except OSError as e:           # before the takeover the engine writes only below .work/
        res.ok = False
        res.errors, res.setup_problem = [f"Dateifehler im Arbeitsordner des Projekts: {e}. {UNCHANGED}"], True
    except Exception as e:  # noqa: BLE001 - a defect of the engine must not take the app down
        res.ok = False
        res.errors = [f"Interner Fehler der App bei der Aufgabe „{spec.id}“ ({type(e).__name__}: {e}). {UNCHANGED}"]
        res.setup_problem = True
    return res


def _stop(res: TaskResult, message: str) -> None:
    res.errors, res.setup_problem = [message], True


def _run(ctx: Ctx, spec: TaskSpec, extra: dict | None, feedback: str | None, revision: str | None,
         res: TaskResult) -> None:
    if ctx.rule is not None and ctx.rule.problem:      # the rule cannot be determined: fail closed, and say why
        return _stop(res, ctx.rule.problem)
    if ctx.rule is not None and not ctx.rule.permits(ctx.provider.id):
        res.errors = [f"Der Fachbereich lässt den KI-Anbieter „{ctx.provider.id}“ nicht zu."]
        return None
    size = (ctx.state.data.get("size") or {}).get("class", "klein")
    if size not in tiers.FACTOR:
        return _stop(res, f"Im Status des Projekts steht eine unbekannte Projektgröße („{size}“). Erwartet wird "
                          f"{', '.join(tiers.FACTOR)}.")
    left = _leftovers(ctx.pdir, spec)
    if left:                                           # before any money is spent on a result that could not be taken over
        return _stop(res, f"Im Projekt liegen Reste einer abgebrochenen Übernahme: {', '.join(left)}. „{OLD}“ ist der Stand "
                          f"vor der Übernahme, „{NEW}“ ein neuer Stand, der nicht übernommen wurde. Bitte prüfen Sie die "
                          "Dateien, löschen Sie sie oder benennen Sie sie zurück, und wiederholen Sie dann die Aufgabe.")
    tier = tiers.tier(spec.id, size)
    split = spec.next_part is not None and tiers.is_split(spec.id, size) and not feedback and not revision
    outs: list[Path] = []
    part = spec.next_part(ctx.pdir, outs) if split else Part()
    if part is None:                                   # nothing to split after all
        part, split = Part(), False
    while part is not None:
        if len(outs) == MAX_PARTS:
            return _stop(res, f"Die Aufgabe „{spec.id}“ wurde in mehr als {MAX_PARTS} Teile zerlegt. So große Projekte teilt "
                              "die App noch nicht weiter auf; an Ihren Eingaben liegt es nicht.")
        out = _run_once(ctx, spec, part, tier, size, res, extra=extra, feedback=feedback,
                        revision=revision, seed=outs[-1] if outs else None, seed_project=bool(feedback or revision))
        if out is None:
            return None
        outs.append(out)
        part = spec.next_part(ctx.pdir, outs) if split else None

    fixes, reviewed = 0, False
    fallback: tuple[Path, list[dict]] | None = None     # a checked result whose review found something: kept for the gate
    while True:
        final = outs[-1]
        errors = [f"{o}: Datei fehlt" for o in spec.outputs if not (final / o).is_file()]
        if not errors:
            dirs = _check_dirs(ctx, final)
            try:
                errors = spec.check(dirs)
            except validators.NotCheckable as e:      # the check itself cannot run: no correction run can help
                return _stop(res, str(e))
            except Exception as e:  # noqa: BLE001 - a faulty check must not take the app down
                return _stop(res, f"Interner Fehler in der Prüfung von „{spec.id}“ ({type(e).__name__}: {e}).")
        from_review = False
        if not errors and not reviewed and tiers.needs_review(spec.id, size):
            reviewed = True   # once per task: after a correction only the deterministic checks run again
            verdict = _review(ctx, spec, final, tier, size, res, extra, feedback, revision)
            if verdict is None:
                return None
            errors, res.hints = verdict
            if errors:      # a second opinion, not a check: one correction of its own, and the person decides the rest
                from_review = True
                fallback = (final, [_open_finding(e) for e in errors] + res.hints)
        if not errors and fallback is not None and final is not fallback[0]:
            res.hints = [h for h in fallback[1] if h.get("art") == "hinweis"]      # the corrected result is the one taken over
        if not errors:
            break
        if not from_review and fixes == MAX_FIXES:
            if fallback is None:
                res.errors = errors
                return None
            final, res.hints = fallback       # the correction broke a check: the checked result goes to the gate instead
            res.notes.append(OPEN_FINDINGS)
            break
        if not from_review:
            fixes += 1
        out = _run_once(ctx, spec, Part("Korrektur", FIX_NOTE), tier, size, res, feedback=feedback,
                        revision=revision, seed=final,
                        extra={**(extra or {}), "pruefung.md": "\n".join(f"- {e}" for e in errors)})
        if out is None:
            return None
        outs.append(out)

    snapshot, on_disk = copy.deepcopy(ctx.state.data), _StateFiles(ctx.pdir)
    take = _Takeover(final, ctx.pdir, spec)
    try:
        take.apply()
        if reviewed:                                   # hints belong to this result; older ones are gone with theirs
            if res.hints:
                ctx.state.data["notes"][spec.id] = res.hints
            else:
                ctx.state.data["notes"].pop(spec.id, None)
        ctx.state.log(f"{spec.id}: übernommen nach {res.runs} {'Lauf' if res.runs == 1 else 'Läufen'}")
        ctx.state.save()
    except BaseException as e:      # also an interruption must not leave half a result in the project
        left = take.rollback() + on_disk.restore()
        ctx.state.data.clear()
        ctx.state.data.update(snapshot)
        if not isinstance(e, Exception):
            raise
        why = str(e) if isinstance(e, OSError) else f"{type(e).__name__}: {e}"
        if not left:
            return _stop(res, f"Das Ergebnis ließ sich nicht ins Projekt übernehmen ({why}). Ist eine der Dateien in einem "
                              f"anderen Programm geöffnet? {UNCHANGED}")
        ctx.state.log(f"{spec.id}: Übernahme abgebrochen, nicht zurückgesetzt: {'; '.join(left)}")
        try:
            ctx.state.save()
        except OSError:
            pass
        return _stop(res, f"Das Ergebnis ließ sich nicht ins Projekt übernehmen ({why}), und das Zurücksetzen ist nicht "
                          f"vollständig gelungen. Bitte prüfen Sie diese Dateien, bevor Sie die Aufgabe wiederholen: "
                          f"{'; '.join(left)}.")
    res.ok = True
    left = take.finish()
    if left:        # the result is in; say what is in the way of the next run instead of letting it stumble there
        res.notes.append(f"Das Ergebnis ist übernommen. Der Stand davor ließ sich aber nicht löschen: {', '.join(left)}. "
                         "Bitte löschen Sie diese Dateien von Hand; vorher lässt sich die Aufgabe nicht wiederholen.")
        try:
            ctx.state.log(f"{spec.id}: Stand vor der Übernahme nicht gelöscht: {', '.join(left)}")
            ctx.state.save()
        except Exception:  # noqa: BLE001 - the takeover itself is done and recorded
            pass
    return None
