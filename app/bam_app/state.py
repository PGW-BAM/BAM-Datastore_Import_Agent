"""Project state: status.json is the truth, STATUS.md is written from it (same table as variant 2)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path

FILE = "status.json"
GATES = ("A", "B", "C", "D", "E")
ROWS = (1, 2, "A", 3, 4, "B", 5, "C", 6, "D", 7, 8, "E")
STEP_TITLES = {1: "Standard laden", 2: "Interview → PRD", 3: "Ist-Stand der Instanz", 4: "Struktur entwerfen",
               5: "Abgleich", 6: "Antrag gebaut", 7: "Lieferung geprüft", 8: "Struktur anlegen"}
GATE_TITLES = {"A": "PRD freigegeben", "B": "Struktur bestätigt", "C": "NEU geprüft", "D": "Antrag gesendet",
               "E": "Trockenlauf freigegeben"}
GATE_FILES = {"A": ["prd.md"], "B": ["design.json"], "C": ["gap-report.md", "spec.json"],
              "D": ["request/issue.md"], "E": ["structure.json"]}
# a file that exists means the project got at least this far (projects coming from variant 2)
STEP_OF_FILE = (("prd.md", 3), ("design.json", 5), ("gap-report.md", 6), ("spec.json", 7), ("structure.json", 8))


class NotApproval(ValueError):
    """The text is a change request, not an approval."""


def sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def is_approval(gate: str, text: str) -> bool:
    return bool(re.match(rf"\s*{gate}\s+(freigegeben|approved)\b", text or "", re.IGNORECASE))


def _today() -> str:
    return date.today().isoformat()


class State:
    def __init__(self, pdir: Path, data: dict):
        self.pdir = Path(pdir)
        self.data = data

    @classmethod
    def new(cls, pdir: Path) -> "State":
        return cls(pdir, {"version": 1, "step": 1, "steps": {}, "gates": {}, "provider": None, "size": None,
                          "precedent": None, "deviations": [], "notes": {}, "log": []})

    @classmethod
    def load(cls, pdir: Path) -> "State | None":
        path = Path(pdir) / FILE
        return cls(pdir, json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None

    def save(self) -> None:
        self.data["step"] = self.step
        (self.pdir / FILE).write_text(json.dumps(self.data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        (self.pdir / "STATUS.md").write_text(self.status_md(), encoding="utf-8")

    @property
    def step(self) -> int:
        """The first step that is neither done nor skipped (8 when everything is done)."""
        for n in range(1, 9):
            if self.data["steps"].get(str(n), {}).get("state") not in ("done", "skipped"):
                return n
        return 8

    def step_done(self, n: int, note: str = "", skipped: bool = False) -> None:
        self.data["steps"][str(n)] = {"state": "skipped" if skipped else "done", "date": _today(), "note": note}

    def approve(self, gate: str, by: str, text: str, variant: str | None = None) -> None:
        if not is_approval(gate, text):
            raise NotApproval(text)
        files = {rel: sha(self.pdir / rel) for rel in GATE_FILES[gate] if (self.pdir / rel).is_file()}
        self.data["gates"][gate] = {"state": "approved", "date": _today(), "by": by, "text": text.strip(),
                                    "variant": variant, "files": files}

    def skip_gate(self, gate: str, reason: str) -> None:
        self.data["gates"][gate] = {"state": "skipped", "date": _today(), "reason": reason}

    def stale_files(self, gate: str) -> list[str]:
        g = self.data["gates"].get(gate) or {}
        return [rel for rel, h in (g.get("files") or {}).items()
                if not (self.pdir / rel).is_file() or sha(self.pdir / rel) != h]

    def gate(self, gate: str) -> str:
        """offen | freigegeben | veraltet | entfällt"""
        g = self.data["gates"].get(gate)
        if not g:
            return "offen"
        if g["state"] == "skipped":
            return "entfällt"
        return "veraltet" if self.stale_files(gate) else "freigegeben"

    def deviate(self, setting: str, recommended: str, chosen: str, reason: str) -> None:
        self.data["deviations"].append({"setting": setting, "recommended": recommended, "chosen": chosen,
                                        "reason": reason, "date": _today()})

    def log(self, text: str) -> None:
        self.data["log"].append({"date": _today(), "text": text})

    def status_md(self) -> str:
        lines = [f"# Status: {self.pdir.name}", "",
                 "Geschrieben von der App aus `status.json`. Bitte nicht von Hand ändern.", "",
                 "| # | Schritt | Stand | Datum | Ergebnis / Notiz |", "|---|---|---|---|---|"]
        for row in ROWS:
            if isinstance(row, int):
                s = self.data["steps"].get(str(row), {})
                stand = {"done": "erledigt", "skipped": "entfällt"}.get(s.get("state"), "offen")
                lines.append(f"| {row} | {STEP_TITLES[row]} | {stand} | {s.get('date', '')} | {s.get('note', '')} |")
            else:
                g = self.data["gates"].get(row, {})
                note = f"„{g['text']}“ ({g.get('by', '')})" if g.get("text") else g.get("reason", "")
                lines.append(f"| ◆ {row} | {GATE_TITLES[row]} | {self.gate(row)} | {g.get('date', '')} | {note} |")
        if self.data["deviations"]:
            lines += ["", "## Abweichungen von Empfehlungen des Fachbereichs", ""]
            lines += [f"- {d['date']}: {d['setting']}: empfohlen {d['recommended']}, gewählt {d['chosen']}. {d['reason']}"
                      for d in self.data["deviations"]]
        lines += ["", "## Verlauf", ""] + [f"- {e['date']}: {e['text']}" for e in reversed(self.data["log"])]
        return "\n".join(lines) + "\n"


def detect(pdir: Path) -> dict:
    """For a project without status.json: which files are there, which step that suggests."""
    pdir = Path(pdir)
    files = {rel: (pdir / rel).is_file() for rel, _ in STEP_OF_FILE}
    step = max([n for rel, n in STEP_OF_FILE if files[rel]], default=1)
    return {"files": files, "step": step}


def adopt(pdir: Path, approved: list[str], by: str) -> State:
    """Take over a project from variant 2. The person says which checkpoints count as approved."""
    s = State.new(pdir)
    step = detect(pdir)["step"]
    for n in range(1, step):
        s.step_done(n, "übernommen aus Variante 2")
    for gate in approved:
        s.approve(gate, by=by, text=f"{gate} freigegeben (übernommen aus Variante 2)")
    s.log("Projekt aus Variante 2 übernommen")
    s.save()
    return s
