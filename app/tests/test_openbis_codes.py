"""Space, project and inventory paths are openBIS codes: "7.2 PGERARDS" (the name openBIS shows) failed only at the
first read, after the interview, with "The code '7.2 PGERARDS' contains illegal characters"."""
from __future__ import annotations

from types import SimpleNamespace

import kit
import pytest
import yaml

from bam_app import steps
from bam_app.state import State
from bam_app.workspace import Workspace, code_error, code_problems

GOOD = dict(title="t", title_en="t", division="FB 7.2", instance="https://playground.datastore.bam.de",
            inventory_projects=["/BAM_EQUIPMENT/7_2_EQUIPMENT_OPEN"])


@pytest.mark.parametrize("code", ["7.2_PGERARDS", "PGERARDS", "APPTEST_261127", "A-B.C"])
def test_codes_openbis_accepts_pass(code):
    assert code_error(code, "Space") == ""


@pytest.mark.parametrize("code", ["7.2 PGERARDS", "", "Ä", "A/B", "a b"])
def test_codes_openbis_refuses_get_a_sentence_naming_the_value(code):
    text = code_error(code, "Space")
    assert text and f"„{code}“" in text and "Leerzeichen" in text


def test_an_inventory_path_needs_two_codes():
    cfg = {"space": "S", "project": "P", "inventory_projects": ["/BAM_EQUIPMENT/7_2_EQUIPMENT_OPEN", "/A B/C", "A/B", "/A"]}
    problems = code_problems(cfg)
    assert len(problems) == 3 and all("Inventar-Projekt" in p for p in problems)


def test_a_project_with_a_blank_in_the_space_is_not_created(root):
    ws = Workspace(root)
    with pytest.raises(ValueError, match="7.2 PGERARDS"):
        ws.create_project("leerzeichen", space="7.2 pgerards", project="apptest", **GOOD)
    assert "leerzeichen" not in ws.project_names() and not list(ws.projects_dir.glob(".neu-*"))
    ws.create_project("richtig", space="7.2_pgerards", project="apptest", **GOOD)
    assert ws.load("richtig")["cfg"]["space"] == "7.2_PGERARDS"


def test_step_3_names_the_bad_space_before_it_asks_for_a_sign_in(root):
    ws = kit.new_project(root)
    yml = ws.project_dir(kit.NEW) / "project.yaml"
    cfg = yaml.safe_load(yml.read_text(encoding="utf-8"))
    cfg["space"] = "7.2 PGERARDS"
    yml.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    pdir = ws.project_dir(kit.NEW)
    f = SimpleNamespace(ctx=SimpleNamespace(state=State.new(pdir), ws=ws, name=kit.NEW, pdir=pdir), session=None)
    stop = steps._s3(f)
    assert stop.kind == "fehler" and "7.2 PGERARDS" in stop.text and "project.yaml" in stop.text
