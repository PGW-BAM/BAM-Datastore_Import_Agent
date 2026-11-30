import json
from pathlib import Path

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
    assert validators.runde(d)[0].startswith("runde.json: kein gültiges JSON (Zeile 1")
    assert len(validators.runde(d)) == 1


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


TABLE = (Path(validators.__file__).parent / "prompts" / "prinzipien.md").read_text(encoding="utf-8")


def test_prd_from_the_fixture(d):
    text = (d.pdir / "prd.md").read_text(encoding="utf-8")
    write(d, "ablauf.md", "# Ablauf\n\n| Nr. | Schritt | Was |\n|---|---|---|\n| 01 | Einwaage / Weighing | wiegen |\n")
    write(d, "prd.md", text)
    assert validators.prd(d) == ["prd.md: Abschnitt 2 braucht die Tabelle aus in/prinzipien.md; es fehlt "
                                 "P1, P2, P3, P4, P5, P6, P7, P8"]
    write(d, "prd.md", text.replace("Strukturprinzipien\n", f"Strukturprinzipien\n\n{TABLE}\n", 1))
    assert validators.prd(d) == []
    write(d, "prd.md", text.replace("Strukturprinzipien\n", f"Strukturprinzipien\n\n{TABLE.replace('| P5 |', '| X |')}\n", 1))
    assert validators.prd(d) == ["prd.md: Abschnitt 2 braucht die Tabelle aus in/prinzipien.md; es fehlt P5"]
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


def test_no_validator_raises_on_missing_wrong_or_undecodable_files(d):
    assert validators.runde(d) == ["runde.json: Datei fehlt"]
    assert validators.prd(d) == ["prd.md: Datei fehlt", "ablauf.md: Datei fehlt"]
    assert validators.inventory_md(d) == ["inventory.md: Datei fehlt"]
    (d.out / "runde.json").write_bytes(b"\xff\xfe\x00kaputt")
    (d.out / "prd.md").write_bytes(b"\xff\xfe\x00kaputt")
    assert validators.runde(d) == ["runde.json: nicht als UTF-8 gespeichert"]
    assert "prd.md: nicht als UTF-8 gespeichert" in validators.prd(d)
    for wrong in ("[]", '"text"', "3", "null"):
        write(d, "runde.json", wrong)
        write(d, "requirements.json", wrong)
        write(d, "befunde.json", wrong)
        for check in (validators.runde, validators.requirements, validators.findings):
            assert check(d)[0].endswith("ganz oben muss ein JSON-Objekt stehen"), (check.__name__, wrong)


def test_byte_order_mark_is_not_an_error(d):
    (d.out / "runde.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"fertig": True, "fragen": []}).encode("utf-8"))
    assert validators.runde(d) == []


def test_messages_are_short_and_few(d):
    write(d, "runde.json", {"fertig": False, "fragen": [{"id": str(i), "frage": "Frage " * 50} for i in range(500)]})
    problems = validators.runde(d)
    assert problems == ["runde.json: fragen: höchstens 5 Einträge, es sind 500"]
    write(d, "befunde.json", {"befunde": [{"art": "schlimm"} for _ in range(60)]})
    problems = validators.findings(d)
    assert len(problems) == validators.MAX_PROBLEMS + 1 and problems[-1].startswith("… und ")
    assert all(len(p) <= validators.MAX_CHARS + 2 for p in problems)
    assert any("Pflichtangabe fehlt: stelle, regel, text" in p for p in problems) and any("erlaubt ist nur: fehler, hinweis" in p for p in problems)


def test_unfinished_round_needs_a_question(d):
    write(d, "runde.json", {"fertig": False, "fragen": []})
    assert validators.runde(d) == ["runde.json: fragen: mindestens 1 Einträge"]
    write(d, "runde.json", {"fertig": True, "fragen": []})
    assert validators.runde(d) == []


def test_empty_template_row_does_not_count_as_a_workflow(d):
    body = "\n".join(f"## {n}. Abschnitt\n\n{TABLE if n == 2 else 'Text'}\n" for n in range(1, 10))
    write(d, "prd.md", "# PRD: Test (FB 0.0)\n\n" + body + "\n| Nr. | Schritt |\n|---|---|\n| 01 | | | | |\n")
    write(d, "ablauf.md", "| Nr. | Schritt |\n|---|---|\n| 01 | | | |\n")
    problems = validators.prd(d)
    assert len(problems) == 2 and all("ausgefüllte" in p for p in problems)
