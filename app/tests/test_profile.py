import shutil

import pytest
import yaml

from bam_app import profile as profiles
from bam_app.state import State
from bam_app.workspace import Workspace

PROFILE = {
    "division": "FB 0.0", "bam_oe": "TEST_OE", "maintainers": ["Anna Beispiel"],
    "recommendations": [{"key": "structure.patterns", "value": ["M3", "M4"],
                         "reason": "Charge entsteht aus der Synthese", "source": "synthese"}],
    "precedents": {"pin": ["synthese"], "hide": ["versteckt"]},
    "glossary": [{"de": "Charge", "en": "batch"}],
    "llm": {"allowed": ["fake"], "binding": True, "default": "fake", "models": {"api_anthropic": {"schwer": "claude-fable-5-2"}}},
}


@pytest.fixture
def ws(root, name):
    ws = Workspace(root)
    ws.profiles_dir.mkdir()
    (ws.profiles_dir / "fb00.yaml").write_text(yaml.safe_dump(PROFILE, allow_unicode=True), encoding="utf-8")
    for copy, gate_b in (("zweites", True), ("versteckt", True), ("unfertig", False)):
        shutil.copytree(ws.project_dir(name), ws.project_dir(copy))
        s = State.new(ws.project_dir(copy))
        if gate_b:
            s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
        s.save()
    (ws.project_dir(name) / "request").mkdir()
    (ws.project_dir(name) / "request" / "issue.md").write_text("# Issue\n", encoding="utf-8")   # checkpoint D covers it
    s = State.new(ws.project_dir(name))
    s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
    s.approve("D", by="anna", text="D freigegeben", note="gesendet: https://example.org/1")
    s.save()
    return ws


def test_profile_by_division(ws):
    p = profiles.for_division(ws, "fb 0.0")
    assert p.data["bam_oe"] == "TEST_OE"
    assert profiles.for_division(ws, "FB 9.9") is None


def test_precedents_pinned_first_hidden_and_unapproved_left_out(ws):
    p = profiles.for_division(ws, "FB 0.0")
    found = profiles.precedents(ws, "FB 0.0", p, exclude="neu")
    assert [x["project"] for x in found] == ["synthese", "zweites"]
    assert found[0]["pinned"] and found[0]["variant"] and found[0]["name_de"]
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0", None, exclude="zweites")] == ["synthese", "versteckt"]


def test_building_blocks_carry_their_status(ws):
    blocks = profiles.building_blocks(ws, "FB 0.0", exclude="zweites")
    by = {(b["code"], b["project"]): b["status"] for b in blocks["object_types"]}
    assert by[("SAMPLE.NANOPARTICLE_BATCH", "synthese")] == "beantragt"
    assert by[("SAMPLE.NANOPARTICLE_BATCH", "unfertig")] == "entwurf"
    assert all(b["project"] != "zweites" for b in blocks["object_types"])
    assert blocks["vocabularies"]


def test_binding_provider_list(ws):
    p = profiles.for_division(ws, "FB 0.0")
    assert profiles.provider_allowed(p, "fake") and not profiles.provider_allowed(p, "claude_cli")
    assert profiles.provider_allowed(None, "claude_cli")
    p.data["llm"]["binding"] = False
    assert profiles.provider_allowed(p, "claude_cli")
    assert profiles.model_overrides(p) == {"api_anthropic": {"schwer": "claude-fable-5-2"}}


def test_recommendations_as_text(ws):
    text = profiles.recommendations_md(profiles.for_division(ws, "FB 0.0"))
    assert "structure.patterns: M3, M4" in text and "Charge entsteht aus der Synthese" in text
    assert "Charge = batch" in text
    assert profiles.recommendations_md(None) == ""


def test_broken_files_of_others_are_skipped_not_fatal(ws, name):
    (ws.profiles_dir / "aaa_kaputt.yaml").write_text("division: [unclosed", encoding="utf-8")
    (ws.profiles_dir / "liste.yaml").write_text("- a\n- b\n", encoding="utf-8")
    (ws.profiles_dir / "ohne.yaml").write_text("bam_oe: X\n", encoding="utf-8")
    assert profiles.for_division(ws, "FB 0.0").data["bam_oe"] == "TEST_OE"
    assert profiles.problems(ws) == ["aaa_kaputt.yaml: nicht lesbar (kein gültiges YAML oder kein Objekt)",
                                     "liste.yaml: nicht lesbar (kein gültiges YAML oder kein Objekt)", "ohne.yaml: „division“ fehlt"]
    (ws.project_dir("zweites") / "design.json").write_text("{kaputt", encoding="utf-8")
    (ws.project_dir("versteckt") / "status.json").write_text('{"version": 1, "st', encoding="utf-8")
    (ws.project_dir("unfertig") / "project.yaml").write_text("division: [unclosed", encoding="utf-8")
    (ws.project_dir(name) / "spec.json").write_text("[]", encoding="utf-8")
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0")] == [name]
    blocks = profiles.building_blocks(ws, "FB 0.0")
    assert {b["project"] for b in blocks["object_types"]} == {"zweites", "versteckt"}
    assert {b["status"] for b in blocks["object_types"]} == {"entwurf"}


def test_binding_list_that_cannot_be_read_allows_nothing(ws):
    p = profiles.for_division(ws, "FB 0.0")
    for broken in ("fake", None, {"fake": True}):
        p.data["llm"] = {"binding": True, "allowed": broken}
        assert not profiles.provider_allowed(p, "fake"), broken
    p.data["llm"] = "kaputt"
    assert profiles.provider_allowed(p, "fake") and profiles.model_overrides(p) == {}
    p.data["llm"] = {"binding": "ja", "allowed": []}                # only a real true makes the list binding
    assert profiles.provider_allowed(p, "fake")


def test_malformed_recommendations_and_no_division(ws):
    p = profiles.for_division(ws, "FB 0.0")
    p.data["recommendations"] = ["text", {"value": 1}, {"key": "a.b", "value": None}, {"key": "c", "value": 3, "reason": "weil"}]
    p.data["glossary"] = [{"de": "Charge"}, "x", {"de": "Probe", "en": "specimen"}]
    text = profiles.recommendations_md(p)
    assert "- a.b: ." in text and "- c: 3. Grund: weil" in text and "Probe = specimen" in text and "Charge =" not in text
    p.data["recommendations"], p.data["glossary"] = "kaputt", None
    assert profiles.recommendations_md(p) == ""
    assert profiles.for_division(ws, "") is None and profiles.precedents(ws, "") == []
    assert profiles.building_blocks(ws, None) == {"object_types": [], "vocabularies": []}
