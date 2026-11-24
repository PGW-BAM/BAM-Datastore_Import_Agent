"""Run one AI task: build the work folder, call the provider, check, let it correct, take the files over.

The provider only ever sees projects/<name>/.work/<run>/ with in/ (copies), out/ (its result) and AUFGABE.md.
Nothing reaches the project before the checks pass.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import backend, tiers, validators
from . import profile as profiles
from .providers.base import Provider, ProviderError, RunResult, Task
from .state import State
from .validators import RunDirs
from .workspace import Workspace

PROMPTS = Path(__file__).resolve().parent / "prompts"
MAX_FIXES = 2
FIX_NOTE = ("Der letzte Stand hat die Prüfung nicht bestanden. Lesen Sie in/pruefung.md und beheben Sie genau diese "
            "Punkte. Der letzte Stand liegt bereits unter out/; ändern Sie nur, was nötig ist.")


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

    @property
    def pdir(self) -> Path:
        return self.ws.project_dir(self.name)


@dataclass
class TaskResult:
    ok: bool = False
    errors: list[str] = field(default_factory=list)
    provider_error: ProviderError | None = None
    hints: list[dict] = field(default_factory=list)
    setup_problem: bool = False     # the check could not run at all: not the AI's fault, no correction run
    runs: int = 0
    cost: float = 0.0
    workdirs: list[Path] = field(default_factory=list)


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
    base = pdir / ".work"
    base.mkdir(exist_ok=True)
    work = base / f"{len(list(base.iterdir())) + 1:03d}-{task_id}-{datetime.now():%Y%m%d-%H%M%S}"
    (work / "in").mkdir(parents=True)
    (work / "out").mkdir()
    return work


def _fill(ctx: Ctx, spec: TaskSpec, work: Path, extra: dict | None, feedback: str | None) -> None:
    for src, rel, optional in _sources(ctx, spec):
        if not src.is_file():
            if optional:
                continue
            raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(src, dst)
    for rel, content in (extra or {}).items():
        dst = work / "in" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            if not content.is_file():
                raise FileNotFoundError(f"Für die Aufgabe „{spec.id}“ fehlt eine Eingabe: {rel}")
            shutil.copy(content, dst)
        else:
            dst.write_text(content if isinstance(content, str) else json.dumps(content, indent=1, ensure_ascii=False),
                           encoding="utf-8")
    if feedback:
        (work / "in" / "feedback.md").write_text(feedback, encoding="utf-8")


def _instructions(ctx: Ctx, spec: TaskSpec, part: Part, work: Path) -> str:
    def read(n: str) -> str:
        return (PROMPTS / n).read_text(encoding="utf-8").strip()

    files = sorted(p.relative_to(work).as_posix() for p in (work / "in").rglob("*") if p.is_file())
    lines = [f"# Aufgabe: {spec.id}" + (f" ({part.label})" if part.label else ""), "", read(f"{spec.id}.md"), ""]
    if part.note:
        lines += ["## Dieser Teil", "", part.note, ""]
    if (work / "in" / "feedback.md").exists():
        lines += ["## Änderungswünsche", "", "Die Person hat Änderungen verlangt: in/feedback.md. Der bisherige Stand "
                  "liegt unter out/. Ändern Sie nur, was verlangt ist.", ""]
    lines += ["## Regeln", "", read("_regeln.md"), ""]
    rec = profiles.recommendations_md(ctx.profile)
    if rec:
        lines += ["## Empfehlungen des Fachbereichs", "", rec, ""]
    lines += ["## Dateien", "", "Eingaben (nur lesen):", *[f"- {f}" for f in files], "",
              "Schreiben Sie genau diese Dateien:", *[f"- out/{o}" for o in spec.outputs],
              *[f"- out/{o} (nur wenn nötig)" for o in spec.optional_outputs], "",
              "Schreiben Sie nichts anderes und greifen Sie auf nichts außerhalb dieses Ordners zu.", ""]
    return "\n".join(lines)


def _drop_foreign(out: Path, writable: tuple[str, ...]) -> None:
    allowed = set(writable)
    for p in sorted(out.rglob("*"), reverse=True):   # children before their folders
        if p.is_file() and p.relative_to(out).as_posix() not in allowed:
            p.unlink()
        elif p.is_dir() and not any(p.iterdir()):
            p.rmdir()


def _run_once(ctx: Ctx, spec: TaskSpec, part: Part, tier: str, size: str, res: TaskResult, *,
              extra: dict | None = None, feedback: str | None = None, seed: Path | None = None,
              seed_project: bool = False) -> Path | None:
    """One provider run. Returns its out/ folder, or None when the provider failed (res says why)."""
    work = _workdir(ctx.pdir, spec.id)
    try:
        _fill(ctx, spec, work, extra, feedback)
    except FileNotFoundError as e:      # the project is not ready for this task: nothing a provider could do
        res.errors, res.setup_problem = [str(e)], True
        return None
    if seed is not None:
        shutil.copytree(seed, work / "out", dirs_exist_ok=True)
    elif seed_project:
        for rel in spec.writable:
            if (ctx.pdir / rel).is_file():
                (work / "out" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ctx.pdir / rel, work / "out" / rel)
    (work / "AUFGABE.md").write_text(_instructions(ctx, spec, part, work), encoding="utf-8")
    turns, cost, seconds = tiers.limits(tier, size)
    task = Task(id=spec.id, part=part.label, workdir=work, instructions=work / "AUFGABE.md", writable=spec.writable,
                tier=tier, max_turns=turns, max_cost=cost, time_limit=seconds)
    try:
        r = ctx.provider.run(task, ctx.on_event)
    except Exception as e:  # noqa: BLE001 - a failing adapter must not take the app down
        r = RunResult(ok=False, error=ProviderError.OTHER,
                      message=f"Der KI-Anbieter ist mit einem Fehler abgebrochen ({type(e).__name__}: {e}).")
    res.runs += 1
    res.workdirs.append(work)
    res.cost += r.cost or 0.0
    if not r.ok:
        res.provider_error = r.error or ProviderError.OTHER
        res.errors = [r.message or f"Der KI-Anbieter hat die Aufgabe nicht beendet ({res.provider_error.value})."]
        return None
    _drop_foreign(work / "out", spec.writable)
    return work / "out"


REVIEW = TaskSpec(id="gegenpruefung", inputs=(), outputs=("befunde.json",), check=validators.findings)


def _review(ctx: Ctx, spec: TaskSpec, final: Path, tier: str, size: str, res: TaskResult) -> tuple[list[str], list[dict]] | None:
    """A second run with a fresh context reads inputs and result and writes findings only.

    Returns (errors, hints), or None when the provider failed.
    """
    last_in = final.parent / "in"
    files: dict = {f.relative_to(last_in).as_posix(): f for f in last_in.rglob("*")
                   if f.is_file() and f.name not in ("pruefung.md", "feedback.md")}
    files.update({f"ergebnis/{f.relative_to(final).as_posix()}": f for f in final.rglob("*") if f.is_file()})
    files["aufgabe_geprueft.md"] = PROMPTS / f"{spec.id}.md"
    out = _run_once(ctx, REVIEW, Part(f"zu {spec.id}"), tier, size, res, extra=files)
    if out is None:
        return None
    if not (out / "befunde.json").is_file() or REVIEW.check(RunDirs(pdir=ctx.pdir, work=out.parent, out=out)):
        return [], [{"art": "hinweis", "stelle": "", "regel": "",
                     "text": "Die Gegenprüfung lieferte kein gültiges Ergebnis und wurde nicht berücksichtigt."}]
    found = json.loads((out / "befunde.json").read_text(encoding="utf-8"))["befunde"]
    errors = [f"Gegenprüfung: {b['stelle']}: {b['text']} (Regel: {b['regel']})" for b in found if b["art"] == "fehler"]
    return errors, [b for b in found if b["art"] == "hinweis"]


def run_task(ctx: Ctx, spec: TaskSpec, extra: dict | None = None, feedback: str | None = None) -> TaskResult:
    res = TaskResult()
    if ctx.rule is not None and ctx.rule.problem:      # the rule cannot be determined: fail closed, and say why
        res.errors, res.setup_problem = [ctx.rule.problem], True
        return res
    if ctx.rule is not None and not ctx.rule.permits(ctx.provider.id):
        res.errors = [f"Der Fachbereich lässt den KI-Anbieter „{ctx.provider.id}“ nicht zu."]
        return res
    size = (ctx.state.data.get("size") or {}).get("class", "klein")
    tier = tiers.tier(spec.id, size)
    split = spec.next_part is not None and tiers.is_split(spec.id, size) and not feedback
    outs: list[Path] = []
    part = spec.next_part(ctx.pdir, outs) if split else Part()
    while part is not None:
        out = _run_once(ctx, spec, part, tier, size, res, extra=extra, feedback=feedback,
                        seed=outs[-1] if outs else None, seed_project=bool(feedback))
        if out is None:
            return res
        outs.append(out)
        part = spec.next_part(ctx.pdir, outs) if split else None
    fixes, reviewed = 0, False
    while True:
        final = outs[-1]
        errors = [f"{o}: Datei fehlt" for o in spec.outputs if not (final / o).is_file()]
        if not errors:
            try:
                errors = spec.check(RunDirs(pdir=ctx.pdir, work=final.parent, out=final))
            except validators.NotCheckable as e:      # the check itself cannot run: no correction run can help
                res.errors, res.setup_problem = [str(e)], True
                return res
        if not errors and not reviewed and tiers.needs_review(spec.id, size):
            reviewed = True   # once per task: after a correction only the deterministic checks run again
            verdict = _review(ctx, spec, final, tier, size, res)
            if verdict is None:
                return res
            errors, res.hints = verdict
        if not errors:
            break
        if fixes == MAX_FIXES:
            res.errors = errors
            return res
        fixes += 1
        out = _run_once(ctx, spec, Part("Korrektur", FIX_NOTE), tier, size, res, feedback=feedback, seed=final,
                        extra={**(extra or {}), "pruefung.md": "\n".join(f"- {e}" for e in errors)})
        if out is None:
            return res
        outs.append(out)
    for rel in spec.writable:
        if (final / rel).is_file():
            (ctx.pdir / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(final / rel, ctx.pdir / rel)
    res.ok = True
    if res.hints:
        ctx.state.data["notes"][spec.id] = res.hints
    ctx.state.log(f"{spec.id}: übernommen nach {res.runs} {'Lauf' if res.runs == 1 else 'Läufen'}")
    ctx.state.save()
    return res
