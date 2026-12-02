"""Test kit: a scripted fake AI with a plausible result for every task, built from the finished synthesis project."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import yaml

from bam_app import backend, steps
from bam_app.openbis import Session
from bam_app.providers.fake import FakeProvider
from bam_app.workspace import Workspace

NEW = "neu"
HEAD = "| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n"


def gap_report(design: dict) -> str:
    rows = [f"| `{x['code']}` | {kind} | – | fehlt | |"
            for kind, key in (("Typ", "object_types"), ("Vokabular", "vocabularies")) for x in design[key]]
    return ("# Abgleich\n\n## NUTZEN\n\n" + HEAD
            + "| `EXPERIMENTAL_STEP` | Typ | bam_masterdata/datamodel/v0/object_types.py:235 | vorhanden | |\n\n"
            + "## NEU\n\n" + HEAD + "\n".join(rows) + f"\n\n## Zusammenfassung\n\nNUTZEN 1, NEU {len(rows)}\n")


def reuse_only(design: dict) -> str:
    """A report in which everything is found in the standard: nothing to request."""
    rows = [f"| `{x['code']}` | {kind} | bam_masterdata/datamodel/v0/object_types.py:1 | vorhanden | |"
            for kind, key in (("Typ", "object_types"), ("Vokabular", "vocabularies")) for x in design[key]]
    return "# Abgleich\n\n## NUTZEN\n\n" + HEAD + "\n".join(rows) + f"\n\n## Zusammenfassung\n\nNUTZEN {len(rows)}\n"


class Script:
    """Fake AI: one method per task. `done` is a project folder with finished results."""

    def __init__(self, done: Path, rounds: int = 1, gap: str | None = None):
        self.done, self.rounds, self.gap, self.asked = Path(done), rounds, gap, 0

    def __call__(self, task):
        return getattr(self, task.id)(task)

    def _copy(self, task, *rels):
        for rel in rels:
            (task.out / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.done / rel, task.out / rel)

    def _write(self, task, rel, text):
        (task.out / rel).parent.mkdir(parents=True, exist_ok=True)
        (task.out / rel).write_text(text, encoding="utf-8")

    def interview_runde(self, task):
        self.asked += 1
        fertig = self.asked > self.rounds
        self._write(task, "runde.json", json.dumps({
            "fertig": fertig, "schritt": "01 Einwaage / Weighing",
            "verstanden": "Fünf Schritte von der Einwaage bis zur TEM-Aufnahme.",
            "fragen": [] if fertig else [{"id": "f1", "frage": "Welche Waage benutzen Sie?", "vorschlag": "Analysenwaage"}],
        }, ensure_ascii=False))

    def prd(self, task):
        self._copy(task, "prd.md")
        text, table = (task.out / "prd.md").read_text(encoding="utf-8"), (task.inp / "prinzipien.md").read_text(encoding="utf-8")
        if table not in text:           # a workspace made without conftest's root fixture: write it as the task would
            head, _, rest = text.partition("## 2.")
            title, _, body = rest.partition("\n")
            self._write(task, "prd.md", f"{head}## 2.{title}\n\n{table}{body}")
        self._write(task, "ablauf.md", "# Ablauf\n\n| Nr. | Schritt | Was passiert |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n")

    def inventar_auswertung(self, task):
        self._write(task, "inventory.md", "# Ist-Stand\n\n## Stand\n\n## Standard-Typen\n\n## Altbestand\n\n## Geräte\n\n## Vergebene Codes\n")

    def anforderungen(self, task):
        steps_ = [{"no": f"{i:02d}", "name": f"Step {i}//Schritt {i}", "data_items": [{"name": "x"}], "equipment": [], "files": []}
                  for i in range(1, 6)]
        self._write(task, "requirements.json", json.dumps({
            "subject": {"name": "Batch//Charge"}, "series": {"definition": "one route"}, "domain_decisions": [],
            "new_objects": "nein", "workflow_steps": steps_}))

    def struktur(self, task):
        self._copy(task, "design.json")
        self._write(task, "design.md", "# Struktur\n")

    def abgleich(self, task):
        design = json.loads((task.inp / "design.json").read_text(encoding="utf-8"))
        self._write(task, "gap-report.md", self.gap or gap_report(design))

    def datenmodell(self, task):
        self._copy(task, "datamodel/object_types.py", "datamodel/vocabularies.py")

    def antragstexte(self, task):
        self._write(task, "request/issue.md", "## Summary\n\nFB 0.0 documents the synthesis of silver nanoparticles.\n")
        self._write(task, "request/mail.txt", "Hallo Data-Store-Team,\n\n<Issue-Link>\n")

    def nachfrage(self, task):
        self._write(task, "request/nachfrage.md", "Still missing:\n\n" + (task.inp / "delivery_check.md").read_text(encoding="utf-8"))

    def objektliste(self, task):
        self._copy(task, "structure.json")

    def gegenpruefung(self, task):          # medium and large projects get a review run; this one finds nothing
        self._write(task, "befunde.json", json.dumps({"befunde": []}))


def new_project(root: Path, done: str = "synthese", name: str = NEW) -> Workspace:
    """A fresh project with the same openBIS settings as the finished one."""
    ws = Workspace(root)
    if name not in ws.project_names():
        cfg = yaml.safe_load((ws.project_dir(done) / "project.yaml").read_text(encoding="utf-8"))
        ws.create_project(name, title=cfg["title"], title_en=cfg["title_en"], division=cfg["division"],
                          instance=cfg["instance"], space=cfg["space"], project=cfg["project"],
                          inventory_projects=cfg["inventory_projects"])
    return ws


def session(root: Path, call) -> Session:
    return Session(instance=Workspace(root).load("synthese")["instance"], call=call, user="anna")


def make_flow(root: Path, script: Script | None = None, **kw) -> steps.Flow:
    ws = new_project(root)
    flow = steps.open_flow(ws, NEW, FakeProvider(script or Script(ws.project_dir("synthese"))), user="anna", **kw)
    if kw.get("refresh_standard") is None:      # a test without the standard: as if it had just been checked
        flow.ctx.state.data.setdefault("standard", {"ref": "main", "sha": "0" * 40, "date": "2026-11-24",
                                                    "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return flow


def spec_stub(monkeypatch, root: Path) -> None:
    """Import test and checker need bam-masterdata installed. Tests take the finished spec.json and a checker
    that found nothing instead (a checker that did not run is no pass: validators.datamodel)."""
    spec = json.loads((Path(root) / "projects" / "synthese" / "spec.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(backend, "export_spec", lambda datamodel: (spec, ""))
    monkeypatch.setattr(backend, "checker", lambda datamodel, scratch: {"ran": True, "errors": 0, "warnings": 0, "warning_texts": []})


def drive(flow: steps.Flow, stop_at: str | None = None, limit: int = 40) -> steps.Stop:
    """Answer every stop the way a content person would, until the flow ends or reaches stop_at (kind or gate)."""
    for _ in range(limit):
        stop = steps.advance(flow)
        if stop.kind in ("fertig", "fehler", "admin") or (stop_at is not None and stop_at in (stop.kind, stop.gate)):
            return stop
        if stop.kind == "fragen":
            steps.answer_round(flow, {q["id"]: "Antwort" for q in stop.data["fragen"]})
        elif stop.kind == "freigabe":
            assert steps.decide(flow, stop.gate, f"{stop.gate} freigegeben") is None
        elif stop.kind == "vorprojekt":
            steps.choose_precedent(flow, None, "new", "anderer Ablauf")
        elif stop.kind == "senden":
            steps.sent(flow, steps.ISSUES + "123")
        elif stop.kind == "openbis":
            assert flow.session is not None, "the test must provide a session"
            assert stop.data.get("confirm"), stop.text
            flow.confirm_apply = stop.data["plan"]
    raise AssertionError("the flow does not end")
