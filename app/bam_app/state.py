"""Project state: status.json is the truth, STATUS.md is written from it (same table as variant 2).

Whoever calls save() must hold the project lock (Workspace.lock): the file is replaced as a whole.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from datetime import date
from pathlib import Path

from . import i18n

FILE = "status.json"
VERSION = 1
GATES = ("A", "B", "C", "D", "E")
ROWS = (1, 2, "A", 3, 4, "B", 5, "C", 6, "D", 7, "E", 8)
STEP_TITLES = {1: "Standard laden", 2: "Interview → PRD", 3: "Ist-Stand der Instanz", 4: "Struktur entwerfen",
               5: "Abgleich", 6: "Antrag gebaut", 7: "Lieferung geprüft", 8: "Struktur anlegen"}
GATE_TITLES = {"A": "PRD freigegeben", "B": "Struktur bestätigt", "C": "NEU geprüft", "D": "Antrag gesendet",
               "E": "Trockenlauf freigegeben"}
GATE_FILES = {"A": ["prd.md", "ablauf.md"], "B": ["design.json"], "C": ["gap-report.md", "spec.json"],
              "D": ["request/issue.md"], "E": ["structure.json"]}
# a result file that exists was produced by this step; for projects from variant 2, and only a suggestion
STEP_OF_FILE = (("prd.md", 2), ("design.json", 4), ("gap-report.md", 5), ("spec.json", 6))
TEMPLATE_MARKS = ("<Titel>", "<Datum>", "<Fachbereich>")     # a file that still has these is an unfilled template
TEXT_SUFFIXES = (".md", ".json", ".txt", ".yaml", ".py")
_APPROVAL = (r"\s*(?:◆\s*)?(?:(?:Prüfpunkt|Gate|Checkpoint)\s+)?{gate}\s*:?\s*(?:ist\s+)?(?:freigegeben|approved)"
             r"\s*(?:\(\s*(?:Variante|variant)\s+(\w+)\s*\))?\s*[.!]?\s*")


class NotApproval(ValueError):
    """The text is a change request or a conditional approval, not an approval."""


class NothingToApprove(ValueError):
    """A file the checkpoint covers does not exist."""


class StateError(RuntimeError):
    """status.json cannot be used. The message is written for the person."""


def sha(path: Path) -> str:
    """Hash of what a file says. Text files are hashed in a normal form, so that an approval does not go stale when
    git or an editor only changes line endings, adds a byte order mark or re-indents JSON."""
    path = Path(path)
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        if path.suffix.lower() == ".json":
            try:
                data = json.dumps(json.loads(data), sort_keys=True, ensure_ascii=False).encode("utf-8")
            except ValueError:
                pass      # not valid JSON: hash the text as it is
    return "sha256n:" + hashlib.sha256(data).hexdigest()


def _match(gate: str, text: str):
    if gate not in GATES:
        return None
    return re.fullmatch(_APPROVAL.format(gate=gate), text or "", re.IGNORECASE)


def is_approval(gate: str, text: str) -> bool:
    """True only for a plain approval of this checkpoint, e.g. "A freigegeben", "B approved (variant A)".
    Anything added to it ("..., aber bitte ...") makes it a change request."""
    return _match(gate, text) is not None


def approval_variant(gate: str, text: str) -> str | None:
    m = _match(gate, text)
    return m.group(1) if m else None


def _today() -> str:
    return date.today().isoformat()


def _cell(text) -> str:
    """Text for one Markdown table cell or list line."""
    return " ".join(str(text or "").split()).replace("|", "\\|")


def _blank() -> dict:
    return {"version": VERSION, "step": 1, "steps": {}, "gates": {}, "provider": None, "size": None,
            "precedent": None, "deviations": [], "notes": {}, "log": []}


def _shape_ok(data: dict) -> bool:
    """Only the shapes the app relies on; missing keys are filled in later."""
    steps, gates = data.get("steps", {}), data.get("gates", {})
    return (isinstance(steps, dict) and all(isinstance(v, dict) for v in steps.values())
            and isinstance(gates, dict) and all(isinstance(v, dict) and "state" in v for v in gates.values())
            and isinstance(data.get("deviations", []), list) and isinstance(data.get("log", []), list)
            and isinstance(data.get("notes", {}), dict))


class State:
    def __init__(self, pdir: Path, data: dict, recovered: bool = False):
        self.pdir = Path(pdir)
        self.data = data
        self.recovered = recovered

    @classmethod
    def new(cls, pdir: Path) -> "State":
        return cls(pdir, _blank())

    @classmethod
    def load(cls, pdir: Path) -> "State | None":
        """The state of a project, or None when it has none yet. A damaged file falls back to the last good copy;
        the caller tells the person when `recovered` is true."""
        path = Path(pdir) / FILE
        if not path.exists():
            return None
        data, from_backup = None, False
        for candidate in (path, Path(pdir) / (FILE + ".bak")):
            try:
                loaded = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(loaded, dict) and _shape_ok(loaded):
                data, from_backup = loaded, candidate != path
                break
        if data is None:
            raise StateError(f"Der Stand des Projekts ({path}) ist beschädigt, und es gibt keine lesbare Sicherung.")
        version = data.get("version", 1)
        if not isinstance(version, int) or isinstance(version, bool):
            raise StateError(f"Der Stand des Projekts ({path}) ist beschädigt (Version nicht lesbar).")
        if version > VERSION:
            raise StateError("Dieses Projekt wurde mit einer neueren Version der App bearbeitet. Bitte die App aktualisieren.")
        for key, value in _blank().items():
            data.setdefault(key, value)
        if from_backup:
            data["log"].append({"date": _today(), "text": i18n.msg("log.restored", _language(pdir))})
        return cls(pdir, data, recovered=from_backup)

    def save(self) -> None:
        """Write status.json (replaced in one step, the previous one kept as .bak) and STATUS.md.
        The caller holds the project lock."""
        self.data["step"] = self.step
        path, tmp = self.pdir / FILE, self.pdir / (FILE + ".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
        if path.exists():
            shutil.copyfile(path, self.pdir / (FILE + ".bak"))
        for attempt in range(5):          # Windows: a virus scanner may hold the file for a moment
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.1)
        (self.pdir / "STATUS.md").write_text(self.status_md(), encoding="utf-8", newline="\n")

    def _closed(self, n: int) -> bool:
        return self.data["steps"].get(str(n), {}).get("state") in ("done", "skipped")

    @property
    def finished(self) -> bool:
        return all(self._closed(n) for n in range(1, 9))

    @property
    def step(self) -> int:
        """The first step that is neither done nor skipped; 8 also when everything is done (see finished)."""
        return next((n for n in range(1, 9) if not self._closed(n)), 8)

    def step_done(self, n: int, note: str = "", skipped: bool = False) -> None:
        self.data["steps"][str(n)] = {"state": "skipped" if skipped else "done", "date": _today(), "note": note}

    def approve(self, gate: str, by: str, text: str, variant: str | None = None, note: str = "",
                allow_missing: bool = False) -> None:
        """Record an approval with the hashes of the files it covers.

        allow_missing: only for projects taken over from variant 2. A file that is missing then is recorded as
        missing, and the approval goes stale as soon as the file appears.
        """
        if not is_approval(gate, text):
            raise NotApproval(text)
        named = approval_variant(gate, text)
        if variant and named and variant != named:
            raise NotApproval(f"{text} (genannt ist Variante {named}, ausgearbeitet ist {variant})")
        files = {rel: (sha(self.pdir / rel) if (self.pdir / rel).is_file() else None) for rel in GATE_FILES[gate]}
        missing = [rel for rel, h in files.items() if h is None]
        if missing and not allow_missing:
            raise NothingToApprove(f"Prüfpunkt {gate} lässt sich nicht freigeben: {', '.join(missing)} fehlt.")
        self.data["gates"][gate] = {"state": "approved", "date": _today(), "by": by, "text": text.strip(),
                                    "variant": variant or named, "note": note, "files": files}

    def skip_gate(self, gate: str, reason: str) -> None:
        self.data["gates"][gate] = {"state": "skipped", "date": _today(), "reason": reason}

    def stale_files(self, gate: str) -> list[str]:
        """Files that changed, disappeared or newly appeared since the approval."""
        g = self.data["gates"].get(gate) or {}
        out = []
        for rel, h in (g.get("files") or {}).items():
            path = self.pdir / rel
            if h is None:
                if path.is_file():
                    out.append(rel)
            elif not path.is_file() or sha(path) != h:
                out.append(rel)
        return out

    def gate(self, gate: str) -> str:
        """offen | freigegeben | veraltet | entfällt"""
        g = self.data["gates"].get(gate)
        if not g:
            return "offen"
        if g["state"] == "skipped":
            return "entfällt"
        return "veraltet" if self.stale_files(gate) else "freigegeben"

    @property
    def language(self) -> str:
        """The language of the project (project.yaml next to status.json): STATUS.md and the history speak it."""
        return _language(self.pdir)

    def deviate(self, setting: str, recommended: str, chosen: str, reason: str) -> None:
        self.data["deviations"].append({"setting": setting, "recommended": recommended, "chosen": chosen,
                                        "reason": reason, "date": _today()})

    def log(self, text: str) -> None:
        self.data["log"].append({"date": _today(), "text": text})

    def status_md(self) -> str:
        lang = self.language

        def m(key: str, **values) -> str:
            return i18n.msg(key, lang, **values)
        lines = [f"# Status: {self.pdir.name}", "", m("status.written"), "", m("status.header"), "|---|---|---|---|---|"]
        for row in ROWS:
            if isinstance(row, int):
                s = self.data["steps"].get(str(row), {})
                stand = m({"done": "status.done", "skipped": "status.skipped"}.get(s.get("state"), "status.open"))
                lines.append(f"| {row} | {m(f'status.step.{row}')} | {stand} | {s.get('date', '')} | {_cell(s.get('note'))} |")
            else:
                g = self.data["gates"].get(row, {})
                note = f"„{_cell(g['text'])}“ ({_cell(g.get('by'))})" if g.get("text") else _cell(g.get("reason"))
                if g.get("note"):
                    note += f", {_cell(g['note'])}"
                lines.append(f"| ◆ {row} | {m(f'status.gate_title.{row}')} | {m(f'status.gate.{self.gate(row)}')} | "
                             f"{g.get('date', '')} | {note} |")
        if self.data["deviations"]:
            lines += ["", f"## {m('status.deviations')}", ""]
            lines += ["- " + m("status.deviation", date=d["date"], setting=_cell(d["setting"]),
                               recommended=_cell(d["recommended"]), chosen=_cell(d["chosen"]), reason=_cell(d["reason"]))
                      for d in self.data["deviations"]]
        lines += ["", f"## {m('status.history')}", ""] + [f"- {e['date']}: {_cell(e['text'])}" for e in reversed(self.data["log"])]
        return "\n".join(lines) + "\n"


def detect(pdir: Path) -> dict:
    """For a project without status.json: which result files are there, and which steps that suggests.

    Only a suggestion: the person confirms what counts as done. A file that still is an unfilled template does not
    count. structure.json is reported, but suggests no step (it is built inside step 8).
    """
    pdir = Path(pdir)

    def real(rel: str) -> bool:
        path = pdir / rel
        if not path.is_file():
            return False
        text = path.read_text(encoding="utf-8", errors="replace")
        return not any(mark in text for mark in TEMPLATE_MARKS)

    files = {rel: real(rel) for rel, _ in STEP_OF_FILE}
    files["structure.json"] = (pdir / "structure.json").is_file()
    steps = sorted({n for rel, n in STEP_OF_FILE if files[rel]})
    return {"files": files, "steps": [1] + steps if steps else []}


def adopt(pdir: Path, steps: list[int], approved: list[str], by: str) -> State:
    """Take over a project from variant 2. The person says which steps are done and which checkpoints count as
    approved. The STATUS.md the agents wrote is kept as STATUS.variante2.md."""
    pdir = Path(pdir)
    if (pdir / FILE).exists():
        raise FileExistsError(f"{pdir.name} hat schon einen Stand der App (status.json).")
    old = pdir / "STATUS.md"
    if old.is_file():
        shutil.copyfile(old, pdir / "STATUS.variante2.md")
    s = State.new(pdir)
    lang = s.language
    for n in sorted(steps):
        s.step_done(n, i18n.msg("log.adopted_note", lang))
    for gate in approved:
        s.approve(gate, by=by, text=i18n.msg("log.approved", lang, gate=gate), note=i18n.msg("log.adopted_note", lang),
                  allow_missing=True)
    s.log(i18n.msg("log.adopted_old" if old.is_file() else "log.adopted", lang))
    s.save()
    return s


def _language(pdir) -> str:
    """The language in project.yaml of this folder; German when there is none or it cannot be read."""
    try:
        import yaml

        return i18n.of_cfg(yaml.safe_load((Path(pdir) / "project.yaml").read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001 - the state is written in any case
        return i18n.DEFAULT
