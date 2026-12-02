import json
import shutil

import pytest
import yaml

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


def test_a_design_with_another_space_than_the_project_is_sent_back(d):
    """A model took a space it made up (/SCHWEISSTECHNIK): checkpoint B would have shown it."""
    data = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    data["layout"]["space"], data["layout"]["project"] = "/SCHWEISSTECHNIK", "/SCHWEISSTECHNIK/AG_NANO"
    (d.out / "design.json").write_text(json.dumps(data), encoding="utf-8")
    (d.out / "design.md").write_text("x", encoding="utf-8")
    errors = validators.design(d)
    assert len(errors) == 2 and all("project.yaml" in e and "/TEST_SPACE" in e for e in errors)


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
    with pytest.raises(validators.NotCheckable, match="checker von bam-masterdata lief nicht .not installed.*upgrade bam-masterdata"):
        validators.datamodel(d)


def trace(d, *frames, last):
    lines = ["Traceback (most recent call last):"]
    for frame in frames:
        lines += [f'  File "{frame}", line 3, in <module>', "    code"]
    return "\n".join(lines + [last]) + "\n"


def test_an_import_error_inside_bam_masterdata_is_a_setup_problem(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    text = trace(d, d.out.parent / "tools" / "export_spec.py", d.out / "datamodel" / "object_types.py",
                 d.out.parent / "site-packages" / "bam_masterdata" / "metadata" / "definitions.py",
                 last="ImportError: cannot import name 'Foo' from 'pydantic'")
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, text))
    with pytest.raises(validators.NotCheckable, match="an bam-masterdata selbst gescheitert.*cannot import name 'Foo'.*braucht.*upgrade bam-masterdata.*standard.ref"):
        validators.datamodel(d)


def test_an_import_error_in_a_generated_file_is_the_ais_error(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    text = trace(d, d.out.parent / "tools" / "export_spec.py", d.out / "datamodel" / "object_types.py",
                 last="ImportError: cannot import name 'Foo' from 'bam_masterdata.metadata.definitions'")
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, text))
    assert validators.datamodel(d) == ["datamodel: Importtest gescheitert: ImportError: cannot import name 'Foo' from 'bam_masterdata.metadata.definitions'"]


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


HEAD = "| Element | Art | Beleg | Auf der Instanz | Bemerkung |\n|---|---|---|---|---|\n"


def codes_of(d):
    design = json.loads((d.pdir / "design.json").read_text(encoding="utf-8"))
    return [x["code"] for key in ("object_types", "vocabularies") for x in design[key]]


def report(d, heading="## NEU", head=HEAD, summary="## Zusammenfassung\n\nNEU\n"):
    rows = "".join(f"| `{c}` | Typ | – | fehlt | |\n" for c in codes_of(d))
    return f"# Abgleich\n\n{heading}\n\n{head}{rows}\n{summary}"


@pytest.mark.parametrize("heading", ["## NEU", "## NEU (4)", "### NEU", "## **NEU**", "## NEU: neue Typen", "## 3. NEU",
                                     "##NEU", "## CREATE", "## Create (NEU)", "## neu ##", " ## NEU"])
def test_new_types_are_recognised_under_every_realistic_heading(d, heading):
    text = report(d, heading)
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    assert validators.gap_report(d) == []
    assert validators.gap_classes(text)["NEU"] == len(codes_of(d)) and validators.needs_request(text)


@pytest.mark.parametrize("heading,cls", [("## ERWEITERN (EXTEND)", "ERWEITERN"), ("## Extend", "ERWEITERN"),
                                         ("## NACHZIEHEN", "NACHZIEHEN"), ("## Instance sync", "NACHZIEHEN")])
def test_other_request_classes_and_aliases(heading, cls):
    text = f"{heading}\n\n{HEAD}| `X.Y` | Typ | a.py:3 | fehlt | |\n"
    assert validators.gap_classes(text)[cls] == 1 and validators.needs_request(text)


def test_non_breaking_space_alignment_rows_and_other_header_names():
    text = ("## GERÄT\u00a0FEHLT\n\n| Code | Art |\n|:---|---:|\n| `/A/B/C` | Gerät |\n\n"
            "## NUTZEN\n\n| Code | Art | Beleg |\n| :--- | :--- | :--- |\n| `X` | Typ | a.py:1 |\n")
    assert validators.gap_classes(text) == {"NUTZEN": 1, "ERWEITERN": 0, "NEU": 0, "NACHZIEHEN": 0, "GERÄT FEHLT": 1, "ALTBESTAND": 0}
    assert not validators.needs_request(text)


@pytest.mark.parametrize("text", ["", "# Abgleich\n\nAlles ist neu: SAMPLE.X.\n", "## Ergebnis\n\n" + HEAD + "| `X` | Typ | – | fehlt | |\n",
                                  "## NUTZEN\n\n" + HEAD + "| `X` | Typ | a.py:1 | da | |\n\n## Neue Typen\n\n" + HEAD + "| `Y` | Typ | – | fehlt | |\n"])
def test_a_report_the_app_cannot_read_never_means_nothing_to_request(text):
    assert validators.needs_request(text)


def test_unknown_heading_codes_only_in_prose_and_weak_citations_are_problems(d):
    codes = codes_of(d)
    text = ("# Abgleich\n\n## Neue Typen\n\n" + HEAD + "".join(f"| `{c}` | Typ | – | fehlt | |\n" for c in codes)
            + "\n## NUTZEN\n\n" + HEAD + "| `SAMPLE` | Typ | object_types.py: siehe Katalog | da | |\n| `STEP` | Typ | unconfirmed | da | |\n"
            + "\n## Zusammenfassung\n\nAuch geprüft: " + ", ".join(codes) + "\n")
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    problems = validators.gap_report(d)
    assert any("„NEUE TYPEN“ ist keine Klasse" in p for p in problems)
    assert all(any(c in p and "in keiner Tabelle" in p for p in problems) for c in codes)
    assert any("`SAMPLE` (NUTZEN) braucht" in p for p in problems) and not any("`STEP`" in p for p in problems)


def test_broken_project_design_cannot_be_fixed_by_the_ai(d):
    (d.out / "gap-report.md").write_text(report(d), encoding="utf-8")
    (d.pdir / "design.json").write_text("[]", encoding="utf-8")
    with pytest.raises(validators.NotCheckable, match="design.json"):
        validators.gap_report(d)
    (d.pdir / "design.json").unlink()
    with pytest.raises(validators.NotCheckable):
        validators.gap_report(d)


@pytest.mark.parametrize("content", ["[]", '"x"', "{kaputt", '{"object_types": ["x"], "vocabularies": [], "variants": []}',
                                     '{"object_types": null}'])
def test_design_and_structure_report_wrong_shapes_instead_of_raising(d, content):
    (d.out / "design.json").write_text(content, encoding="utf-8")
    (d.out / "design.md").write_text("x", encoding="utf-8")
    (d.out / "structure.json").write_text(content, encoding="utf-8")
    assert validators.design(d) and validators.structure(d)
    (d.out / "design.md").unlink()
    assert validators.design(d)


def test_only_the_declared_files_are_checked_not_a_project_yaml_from_the_ai(d):
    shutil.copy(d.pdir / "design.json", d.out / "design.json")
    (d.out / "design.md").write_text("x", encoding="utf-8")
    (d.out / "project.yaml").write_text("design: anderswo.json\n", encoding="utf-8")
    assert validators.design(d) == []
    assert not (d.work / "check" / "projects" / d.pdir.name / "anderswo.json").exists()
    cfg = yaml.safe_load((d.work / "check" / "projects" / d.pdir.name / "project.yaml").read_text(encoding="utf-8"))
    assert cfg["instance"].startswith("https://") and "design" not in cfg


def test_path_settings_of_a_variant_2_project_do_not_break_the_check(d):
    cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    (d.pdir / "project.yaml").write_text(yaml.safe_dump({**cfg, "structure": "../../generated/x/structure.json"}), encoding="utf-8")
    shutil.copy(d.pdir / "structure.json", d.out / "structure.json")
    assert validators.structure(d) == []


def test_structure_uses_the_export_of_the_projects_instance(d, root, name, openbis):
    prj = backend.load_project(root, name)
    backend.bridge.write_json(prj["inventory"], backend.bridge.read_inventory(openbis, prj["instance"], prj["read_projects"]))
    (d.pdir / "inventory_zzz_andere_instanz.json").write_text('{kaputt', encoding="utf-8")   # sorts last, must be ignored
    shutil.copy(d.pdir / "structure.json", d.out / "structure.json")
    assert validators.structure(d) == []
    prj["inventory"].write_text("{kaputt", encoding="utf-8")
    with pytest.raises(validators.NotCheckable, match="neu lesen"):
        validators.structure(d)


def test_missing_bam_masterdata_is_a_setup_problem_and_tracebacks_are_cut(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, "Traceback ...\nModuleNotFoundError: No module named 'bam_masterdata'"))
    with pytest.raises(validators.NotCheckable, match="bam-masterdata"):
        validators.datamodel(d)
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, "Traceback (most recent call last):\n  File \"C:\\x\\y.py\", line 3\nNameError: name 'Sampel' is not defined\n"))
    assert validators.datamodel(d) == ["datamodel: Importtest gescheitert: NameError: name 'Sampel' is not defined"]


def test_a_missing_python_package_is_a_setup_problem_a_missing_submodule_is_the_ais_error(d, monkeypatch):
    (d.out / "datamodel").mkdir()
    for pkg, install in (("pint", "pint"), ("bam_masterdata", "bam-masterdata")):
        monkeypatch.setattr(backend, "export_spec", lambda dm, pkg=pkg: (None, f"Traceback ...\nModuleNotFoundError: No module named '{pkg}'"))
        with pytest.raises(validators.NotCheckable, match=f"„{pkg}“.*pip install {install}$"):
            validators.datamodel(d)
    monkeypatch.setattr(backend, "export_spec", lambda dm: (None, "ModuleNotFoundError: No module named 'bam_masterdata.datamodel.v0.gibt_es_nicht'"))
    assert validators.datamodel(d) == ["datamodel: Importtest gescheitert: ModuleNotFoundError: No module named 'bam_masterdata.datamodel.v0.gibt_es_nicht'"]


def test_placeholders_but_not_html_links_code_or_comments(d):
    (d.out / "request").mkdir()
    (d.out / "request" / "issue.md").write_text(
        "<!-- Titel: <Thema> -->\n## Summary\n\n<division> documents x.<br>Use `<code>` here, <code>ok</code>, "
        "<https://example.org>, <datastore@bam.de>, label <English//Deutsch>.\n", encoding="utf-8")
    assert validators.request_texts(d) == ["issue.md: Platzhalter <English//Deutsch> ist noch nicht ersetzt",
                                           "issue.md: Platzhalter <division> ist noch nicht ersetzt", "mail.txt: Datei fehlt"]


def test_followup_matches_codes_not_the_literal_report_text(d):
    backend.bridge.save_report(d.pdir, "check", {"ready": False, "warnings": [], "info": [], "missing": [
        {"kind": "term", "what": "NANO.SHAPE: ROD", "who": "admin"},
        {"kind": "assignment", "what": "SAMPLE.NANOPARTICLE_BATCH: NANO.YIELD (used by AG-01)", "who": "admin"},
        {"kind": "type", "what": "EXPERIMENTAL_STEP.TEM", "who": "admin"},
        {"kind": "term", "what": "NANO.GRADE: A", "who": "admin"}]})
    (d.out / "request").mkdir()
    (d.out / "request" / "nachfrage.md").write_text(
        "| Art | Code | Was fehlt |\n|---|---|---|\n| term | `NANO.SHAPE` | Begriff `ROD` |\n"
        "| assignment | `SAMPLE.NANOPARTICLE_BATCH` | Feld `NANO.YIELD` |\n"
        "| term | `NANO.GRADE` | Begriff `A` |\n", encoding="utf-8")
    assert validators.followup(d) == ["nachfrage.md: EXPERIMENTAL_STEP.TEM wird nicht genannt"]


def test_followup_without_a_report_is_not_the_ais_fault(d):
    (d.out / "request").mkdir()
    (d.out / "request" / "nachfrage.md").write_text("x", encoding="utf-8")
    with pytest.raises(validators.NotCheckable):
        validators.followup(d)


@pytest.mark.parametrize("hidden", ["# NEU", "#### NEU", "**NEU**", "NEU\n---", "__Neu__", "Create"])
def test_a_class_heading_in_any_form_ends_the_section_before_it(d, hidden):
    rows = "".join(f"| `{c}` | Typ | – | fehlt | |\n" for c in codes_of(d))
    text = ("# Abgleich\n\n## ALTBESTAND\n\n" + HEAD + "| `OLD.TYPE` | Typ | – | nur Instanz | |\n\n"
            + hidden + "\n\n" + HEAD + rows + "\n## Zusammenfassung\n\nALTBESTAND 1, NEU\n")
    counts = validators.gap_classes(text)
    assert counts["ALTBESTAND"] == 1 and counts["NEU"] == len(codes_of(d))
    assert validators.needs_request(text)
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    assert validators.gap_report(d) == []


@pytest.mark.parametrize("hidden", ["Neue Typen:", "#### Neue Typen", "*Die folgenden Typen sind neu.*", ""])
def test_a_second_table_under_one_class_is_never_read_as_nothing_to_request(d, hidden):
    rows = "".join(f"| `{c}` | Typ | – | fehlt | |\n" for c in codes_of(d))
    text = ("## GERÄT FEHLT\n\n" + HEAD + "| `/A/B/C` | Gerät | – | fehlt | |\n\n"
            + hidden + "\n\n" + HEAD + rows + "\n## Zusammenfassung\n\nx\n")
    assert validators.needs_request(text)
    (d.out / "gap-report.md").write_text(text, encoding="utf-8")
    problems = validators.gap_report(d)
    assert problems and (any("mehrere Tabellen" in p for p in problems) or any("in keiner Tabelle" in p for p in problems))


def test_title_and_deeper_headings_do_not_count_as_unknown():
    text = "# Abgleich für FB 0.0\n\n## NUTZEN\n\n" + HEAD + "| `X` | Typ | a.py:1 | da | |\n\n## Zusammenfassung\n\n#### Hinweis\n\nText\n"
    assert validators.gap_classes(text)["NUTZEN"] == 1 and not validators.needs_request(text)


def test_project_without_required_settings_is_not_the_ais_fault(d):
    cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    cfg.pop("instance")
    (d.pdir / "project.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    shutil.copy(d.pdir / "structure.json", d.out / "structure.json")
    with pytest.raises(validators.NotCheckable, match="instance"):
        validators.structure(d)


def test_one_letter_codes_and_more_html():
    assert validators._placeholders("<p>Text</p><br/> <img src='x'> <a href='y'>z</a> <Fachbereich>") == ["<Fachbereich>"]


def structure_with(d, change):
    data = json.loads((d.pdir / "structure.json").read_text(encoding="utf-8"))
    change(data)
    (d.out / "structure.json").write_text(json.dumps(data), encoding="utf-8")
    return validators.structure(d)


def test_space_and_project_must_be_the_codes_of_the_project(d):
    assert structure_with(d, lambda s: None) == []
    errors = structure_with(d, lambda s: s.update(space="/TEST_SPACE"))
    assert errors == ["structure: „space“ muss „TEST_SPACE“ sein (nur der Code, ohne Schrägstrich), dort steht „/TEST_SPACE“"]
    assert "„space“" in structure_with(d, lambda s: s.update(space="ANDERER"))[0]
    errors = structure_with(d, lambda s: s["project"].update(code="/TEST_SPACE/AG_NANO"))
    assert errors == ["structure: „project.code“ muss „AG_NANO“ sein (nur der Code, ohne Schrägstrich), dort steht „/TEST_SPACE/AG_NANO“"]


def test_a_missing_setting_is_a_setup_problem_not_a_wrong_structure(d):
    cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    cfg["space"] = ""
    (d.pdir / "project.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    with pytest.raises(validators.NotCheckable):      # _cfg demands all three keys; nothing to compare against
        structure_with(d, lambda s: None)


def put_file_ref(value):
    def change(s):
        s["objects"][0]["props"]["FOR_WHAT"] = value
    return change


@pytest.mark.parametrize("ref", ["../../x", "C:/x", "a/b.txt", "a" + chr(92) + "b.txt", "..", ""])
def test_a_file_reference_must_be_a_plain_name(d, ref):
    errors = structure_with(d, put_file_ref("@file:" + ref))
    assert errors == [f"structure: „@file:{ref}“ ist kein Dateiname im Ergebnis (nur Dateien direkt unter out/)"]


def test_a_file_reference_needs_the_file_in_the_result(d):
    assert structure_with(d, put_file_ref("@file:fehlt.txt")) == [
        "structure: die Datei „fehlt.txt“ aus einem @file:-Feld fehlt unter out/"]
    (d.out / "sop_workflow_plan.txt").write_text("Plan", encoding="utf-8")
    assert structure_with(d, put_file_ref("@file:sop_workflow_plan.txt")) == []


def test_the_name_of_the_signature_may_stay_but_other_placeholders_not(d):
    (d.out / "request").mkdir()
    (d.out / "request" / "issue.md").write_text("## Why\n\nText.\n", encoding="utf-8")
    (d.out / "request" / "mail.txt").write_text("Siehe <Issue-Link>\n\nMit freundlichen Grüßen\n<Name>\n", encoding="utf-8")
    assert validators.request_texts(d) == []
    (d.out / "request" / "mail.txt").write_text("<Fachbereich> <Name>", encoding="utf-8")
    assert validators.request_texts(d) == ["mail.txt: Platzhalter <Fachbereich> ist noch nicht ersetzt"]
    assert validators._placeholders("<Name> <Issue-Link>") == ["<Name>"]
    assert validators._placeholders("<Name> <Issue-Link>", keep=("Issue-Link", "Name")) == []


def test_space_and_project_are_compared_without_regard_to_case(d):
    cfg = yaml.safe_load((d.pdir / "project.yaml").read_text(encoding="utf-8"))
    cfg["space"], cfg["project"] = cfg["space"].lower(), cfg["project"].lower()
    (d.pdir / "project.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    assert structure_with(d, lambda s: None) == []
