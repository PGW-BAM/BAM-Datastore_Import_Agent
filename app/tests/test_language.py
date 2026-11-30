"""The language of a project (design 2026-11-30): chosen when the project is made, it holds for the whole run.

Names stay bilingual in both languages; a project without the key stays German.
"""

from __future__ import annotations

import json
import re
import string

import pytest
import yaml

import kit
from bam_app import i18n, steps, tasks, validators
from bam_app.catalog import SPECS
from bam_app.web import texts
from bam_app.workspace import Workspace


def _fields(text: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(text) if f}


# --- dictionaries -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("de, en", [(texts.TEXTS, texts.TEXTS_EN), (i18n.MESSAGES["de"], i18n.MESSAGES["en"])],
                         ids=["interface", "core"])
def test_both_dictionaries_have_the_same_keys_and_placeholders(de, en):
    assert set(de) == set(en)
    wrong = [k for k in de if _fields(de[k]) != _fields(en[k])]
    assert wrong == []
    assert all(en[k].strip() for k in en)


def test_the_english_dictionary_is_english():
    """Not a copy of the German one: no umlauts outside proper names, and most entries differ."""
    same = [k for k in texts.TEXTS if texts.TEXTS[k] == texts.TEXTS_EN[k]]
    assert len(same) < len(texts.TEXTS) // 5
    umlauts = [k for k, v in texts.TEXTS_EN.items() if re.search(r"[äöüÄÖÜß]", v) and "Deutsch" not in v]
    assert umlauts == []


def test_t_follows_the_language_of_the_request():
    assert texts.t("nav.start") == texts.TEXTS["nav.start"]
    with i18n.use("en"):
        assert i18n.current() == "en"
        assert texts.t("start.workspace", path="X") == texts.TEXTS_EN["start.workspace"].format(path="X")
    assert i18n.current() == "de"


@pytest.mark.parametrize("value, lang", [(None, "de"), ("", "de"), ("fr", "de"), ("EN", "en"), (" en ", "en"),
                                         ("de", "de"), (3, "de")])
def test_unknown_or_missing_language_is_german(value, lang):
    assert i18n.normalize(value) == lang


# --- the project ------------------------------------------------------------------------------------------------------


def test_a_project_gets_its_language_and_old_projects_stay_german(root):
    ws = Workspace(root)
    cfg = yaml.safe_load((ws.project_dir("synthese") / "project.yaml").read_text(encoding="utf-8"))
    args = {k: cfg[k] for k in ("title", "title_en", "division", "instance", "space", "project")}
    ws.create_project("englisch", language="en", **args)
    assert ws.load("englisch")["cfg"]["language"] == "en"
    assert i18n.project_language(ws, "englisch") == "en"
    assert "language" not in ws.load("synthese")["cfg"] and i18n.project_language(ws, "synthese") == "de"
    with pytest.raises(ValueError):
        ws.create_project("falsch", language="fr", **args)
    assert not ws.project_dir("falsch").exists()


def test_a_broken_project_file_reads_as_german(root):
    ws = Workspace(root)
    assert i18n.project_language(ws, "gibt_es_nicht") == "de"


# --- the AI -----------------------------------------------------------------------------------------------------------


def _instructions(root, lang: str) -> str:
    ws = kit.new_project(root, name=f"p_{lang}")
    if lang == "en":
        path = ws.project_dir(f"p_{lang}") / "project.yaml"
        path.write_text(path.read_text(encoding="utf-8") + "language: en\n", encoding="utf-8")
    flow = steps.open_flow(ws, f"p_{lang}", kit.FakeProvider(lambda task: None), user="anna")
    work = tasks._workdir(flow.ctx.pdir, "prd")
    (work / "in").mkdir(parents=True, exist_ok=True)
    return tasks._instructions(flow.ctx, SPECS["prd"], tasks.Part(), work)


def test_an_english_project_tells_the_ai_to_write_english(root):
    en = _instructions(root, "en")
    assert "## Sprache der Ergebnisse" in en and "English" in en
    assert "„Deutsch / Englisch“" in en          # names stay bilingual
    assert "Sprache der Ergebnisse" not in _instructions(root, "de")


def test_the_inventory_check_takes_english_headings(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "inventory.md").write_text("# Instance\n\n## Status\n\n## Standard types\n\n## Legacy\n\n## Instruments\n\n"
                                      "## Assigned codes\n", encoding="utf-8")
    assert validators.inventory_md(validators.RunDirs(pdir=tmp_path, work=tmp_path, out=out)) == []
    (out / "inventory.md").write_text("# Instance\n\n## Status\n", encoding="utf-8")
    assert validators.inventory_md(validators.RunDirs(pdir=tmp_path, work=tmp_path, out=out))


class EnglishScript(kit.Script):
    """The fake AI as an English project would see it: it writes English only when told so in AUFGABE.md."""

    def __init__(self, done):
        super().__init__(done)
        self.told: list[str] = []

    def __call__(self, task):
        if "## Sprache der Ergebnisse" in task.instructions.read_text(encoding="utf-8"):
            self.told.append(task.id)
        return super().__call__(task)

    def interview_runde(self, task):
        self.asked += 1
        fertig = self.asked > self.rounds
        self._write(task, "runde.json", json.dumps({
            "fertig": fertig, "schritt": "01 Einwaage / Weighing", "verstanden": "Five steps from weighing to TEM imaging.",
            "fragen": [] if fertig else [{"id": "f1", "frage": "Which balance do you use?", "vorschlag": "Analytical balance"}],
        }))

    def prd(self, task):
        self._write(task, "prd.md", "# PRD: Silver nanoparticles\n\n## 1. Goal\n\nBatches.\n\n## 2. Structure principles\n\n- none\n\n"
                    "## 3. Workflow\n\n| No. | Step (German / English) | Recorded data | Instruments / material | Files |\n"
                    "|---|---|---|---|---|\n| 01 | Einwaage / Weighing | Masse / Mass [mg] | Analysenwaage / Analytical balance | – |\n\n"
                    "## 4. Main object\n\nBatch.\n\n## 5. Inventory\n\nNone.\n\n## 6. Series\n\nOne route.\n\n"
                    "## 7. Files\n\nNone.\n\n## 8. Domain decisions\n\nNone.\n\n## 9. Open / later\n\n- nothing\n")
        self._write(task, "ablauf.md", "# Workflow\n\n| No. | Step | What happens |\n|---|---|---|\n| 01 | Einwaage / Weighing | weigh |\n")


def test_an_english_project_runs_in_english_up_to_checkpoint_a(root):
    ws = kit.new_project(root)
    path = ws.project_dir(kit.NEW) / "project.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "language: en\n", encoding="utf-8")
    script = EnglishScript(ws.project_dir("synthese"))
    flow = kit.make_flow(root, script)
    first = steps.advance(flow)
    assert first.kind == "fragen" and first.data["fragen"][0]["frage"].startswith("Describe your workflow")
    steps.answer_round(flow, {"ablauf": "Weighing, synthesis, purification"})
    second = steps.advance(flow)
    assert second.data["fragen"][0]["frage"] == "Which balance do you use?"
    steps.answer_round(flow, {"f1": "Analytical balance"})
    gate = steps.advance(flow)
    assert (gate.kind, gate.gate) == ("freigabe", "A") and gate.text.startswith("Please check the requirements")
    assert script.told == ["interview_runde", "interview_runde", "prd"]
    html = gate.page.read_text(encoding="utf-8")
    assert '<html lang="en"' in html and "Einwaage / Weighing" in html
    assert steps.decide(flow, "A", "A approved") is None and flow.ctx.state.gate("A") == "freigegeben"


def test_a_german_project_is_told_nothing_new(root):
    script = EnglishScript(Workspace(root).project_dir("synthese"))
    flow = kit.make_flow(root, script)
    assert steps.advance(flow).data["fragen"][0]["frage"].startswith("Beschreiben Sie")
    steps.answer_round(flow, {"ablauf": "Einwaage"})
    steps.advance(flow)
    assert script.told == []


def test_the_review_page_reads_the_english_workflow_table():
    import types

    import render_review as rr
    m = types.SimpleNamespace(prd_text="# PRD: X\n\n## 3. Workflow\n\n| No. | Step (German / English) | Recorded data | "
                                       "Instruments / material | Files |\n|---|---|---|---|---|\n"
                                       "| 01 | Einwaage / Weighing | Masse / Mass [mg] | Waage / Balance | Log (CSV) |\n")
    _, secs = rr.prd_sections(m)
    step = secs[0]["steps"][0]
    assert (step["name"], step["data"], step["equipment"], step["files"]) == (
        "Einwaage / Weighing", "Masse / Mass [mg]", ["Waage / Balance"], ["Log (CSV)"])
