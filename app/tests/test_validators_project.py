import json
import shutil

import pytest

from bam_app import backend, validators
from bam_app.validators import RunDirs

GAP = """# Abgleich

## NUTZEN

| Element | Art | Beleg | Auf der Instanz | Bemerkung |
|---|---|---|---|---|
| `EXPERIMENTAL_STEP.DLS` | Typ | bam_masterdata/datamodel/v0/activities.py:10 | vorhanden | |

## NEU

| Element | Art | Beleg | Auf der Instanz | Bemerkung |
|---|---|---|---|---|
| `SAMPLE.NANOPARTICLE_BATCH` | Typ | – | fehlt | |
| `EXPERIMENTAL_STEP.NANOPARTICLE_SYNTHESIS` | Typ | – | fehlt | |
{vocab_rows}

## Zusammenfassung

NUTZEN 1, NEU {n}
"""


@pytest.fixture
def d(root, name, tmp_path):
    out = tmp_path / "work" / "out"
    out.mkdir(parents=True)
    return RunDirs(pdir=root / "projects" / name, work=tmp_path / "work", out=out)


def gap_text(d, drop=None):
    design = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    codes = [v["code"] for v in design["vocabularies"] if v["code"] != drop]
    rows = "\n".join(f"| `{c}` | Vokabular | – | fehlt | |" for c in codes)
    return GAP.format(vocab_rows=rows, n=2 + len(codes))


def test_design_from_the_fixture(d):
    shutil.copy(d.pdir / "design.json", d.out / "design.json")
    (d.out / "design.md").write_text("# Struktur\n\n| Ablaufschritt | Objekt | Sektion | Dateien |\n|---|---|---|---|\n", encoding="utf-8")
    assert validators.design(d) == []


def test_design_without_recommendation(d):
    data = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    for v in data["variants"]:
        v["recommended"] = False
    (d.out / "design.json").write_text(json.dumps(data), encoding="utf-8")
    (d.out / "design.md").write_text("x", encoding="utf-8")
    assert any("recommended" in e for e in validators.design(d))


def test_structure_from_the_fixture_with_inventory(d, root, name, openbis):
    prj = backend.load_project(root, name)
    backend.bridge.write_json(prj["inventory"], backend.bridge.read_inventory(openbis, prj["instance"], prj["read_projects"]))
    shutil.copy(d.pdir / "structure.json", d.out / "structure.json")
    assert validators.structure(d) == []


def test_structure_without_space(d):
    data = json.loads((d.pdir / "structure.json").read_text(encoding="utf-8"))
    del data["space"]
    (d.out / "structure.json").write_text(json.dumps(data), encoding="utf-8")
    assert validators.structure(d)


def test_gap_report(d):
    (d.out / "gap-report.md").write_text(gap_text(d), encoding="utf-8")
    assert validators.gap_report(d) == []
    assert validators.gap_classes(gap_text(d))["NUTZEN"] == 1 and validators.needs_request(gap_text(d))


def test_gap_report_missing_element_and_missing_citation(d):
    design = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    dropped = design["vocabularies"][0]["code"]
    text = gap_text(d, drop=dropped).replace("bam_masterdata/datamodel/v0/activities.py:10", "siehe Katalog")
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    errors = validators.gap_report(d)
    assert any(dropped in e for e in errors) and any("Beleg" in e for e in errors)


def test_no_request_needed_when_everything_is_reused():
    text = "## NUTZEN\n\n| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n| `X` | Typ | a.py:1 | vorhanden | |\n\n## GERÄT FEHLT\n\n| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n| `/A/B/C` | Gerät | – | fehlt | |\n"
    assert not validators.needs_request(text)


def test_datamodel(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, "ImportError: kein Modul x"))
    assert validators.datamodel(d) == ["datamodel: Importtest gescheitert: ImportError: kein Modul x"]
    monkeypatch.setattr(backend, "export_spec", lambda dm: ({"object_types": [], "vocabularies": [], "extensions": []}, ""))
    monkeypatch.setattr(backend, "checker", lambda dm, scratch: {"ran": True, "errors": 2, "warnings": 0, "warning_texts": []})
    assert validators.datamodel(d) == ["datamodel: der checker meldet 2 Fehler (Protokoll: check/checker.log)"]
    monkeypatch.setattr(backend, "checker", lambda dm, scratch: {"ran": False, "reason": "not installed"})
    assert validators.datamodel(d) == []


def test_request_texts(d):
    (d.out / "request").mkdir()
    (d.out / "request" / "issue.md").write_text("## Summary\n\nFB 0.0 documents nanoparticle synthesis.\n", encoding="utf-8")
    (d.out / "request" / "mail.txt").write_text("Hallo Data-Store-Team,\n\n<Issue-Link>\n", encoding="utf-8")
    assert validators.request_texts(d) == []
    (d.out / "request" / "issue.md").write_text("## Summary\n\n<Fachbereich> documents <workflow>.\n", encoding="utf-8")
    assert validators.request_texts(d) == ["issue.md: Platzhalter <Fachbereich> ist noch nicht ersetzt",
                                           "issue.md: Platzhalter <workflow> ist noch nicht ersetzt"]


def test_followup_names_every_missing_item(d):
    backend.bridge.save_report(d.pdir, "check", {"ready": False, "warnings": [], "info": [], "missing": [
        {"kind": "type", "what": "SAMPLE.NANOPARTICLE_BATCH", "who": "admin"},
        {"kind": "equipment", "what": "/A/B/DLS_01", "who": "you"}]})
    (d.out / "request").mkdir()
    (d.out / "request" / "nachfrage.md").write_text("Es fehlt noch nichts.", encoding="utf-8")
    assert validators.followup(d) == ["nachfrage.md: SAMPLE.NANOPARTICLE_BATCH wird nicht genannt"]
