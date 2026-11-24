import json

import pytest

from bam_app import validators
from bam_app.validators import RunDirs


@pytest.fixture
def d(root, name, tmp_path):
    out = tmp_path / "work" / "out"
    out.mkdir(parents=True)
    return RunDirs(pdir=root / "projects" / name, work=tmp_path / "work", out=out)


def write(d, rel, data):
    path = d.out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_runde(d):
    write(d, "runde.json", {"fertig": False, "schritt": "02 Synthese",
                             "fragen": [{"id": "f1", "frage": "Welche Temperatur?"}]})
    assert validators.runde(d) == []
    write(d, "runde.json", {"fragen": [{"id": str(i), "frage": "Frage?"} for i in range(6)]})
    errors = validators.runde(d)
    assert any("fertig" in e for e in errors) and any("fragen" in e for e in errors)


def test_broken_json_is_one_clear_error(d):
    write(d, "runde.json", "{nicht json")
    assert validators.runde(d) == ["runde.json: kein gültiges JSON"]


def test_requirements(d):
    good = {"subject": {"name": "Batch//Charge"}, "series": {"definition": "one route"}, "domain_decisions": [],
            "new_objects": "nein",
            "workflow_steps": [{"no": "01", "name": "Weighing//Einwaage", "data_items": [], "equipment": [], "files": []}]}
    write(d, "requirements.json", good)
    assert validators.requirements(d) == []
    write(d, "requirements.json", {**good, "new_objects": "vielleicht"})
    assert any("new_objects" in e for e in validators.requirements(d))


def test_findings(d):
    write(d, "befunde.json", {"befunde": [{"art": "fehler", "stelle": "design.json: variants", "regel": "PRD §8",
                                             "text": "Entscheidung fehlt"}]})
    assert validators.findings(d) == []
    write(d, "befunde.json", {"befunde": [{"art": "schlimm", "stelle": "x", "regel": "y", "text": "z"}]})
    assert validators.findings(d)


def test_prd_from_the_fixture(d):
    (d.out / "prd.md").write_text((d.pdir / "prd.md").read_text(encoding="utf-8"), encoding="utf-8")
    write(d, "ablauf.md", "# Ablauf\n\n| Nr. | Schritt | Was |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n")
    assert validators.prd(d) == []
    write(d, "prd.md", "# PRD: <Titel> (<Fachbereich>)\n\n## 1. Ziel\n")
    errors = validators.prd(d)
    assert any("Abschnitt 3" in e for e in errors) and any("<Titel>" in e for e in errors)


def test_inventory_md(d):
    write(d, "inventory.md", "# Ist-Stand\n\n## Stand\n\n## Standard-Typen\n\n## Altbestand\n\n## Geräte\n\n## Vergebene Codes\n")
    assert validators.inventory_md(d) == []
    write(d, "inventory.md", "# Ist-Stand\n\n## Stand\n")
    assert validators.inventory_md(d) == ["inventory.md: Abschnitt „Standard-Typen“ fehlt",
                                          "inventory.md: Abschnitt „Altbestand“ fehlt",
                                          "inventory.md: Abschnitt „Geräte“ fehlt",
                                          "inventory.md: Abschnitt „Vergebene Codes“ fehlt"]
