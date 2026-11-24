import json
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
    variant = json.loads((ws.project_dir(name) / "design.json").read_text(encoding="utf-8"))["variant"]
    ws.profiles_dir.mkdir()
    (ws.profiles_dir / "fb00.yaml").write_text(yaml.safe_dump(PROFILE, allow_unicode=True), encoding="utf-8")
    for copy, gate_b in (("zweites", True), ("versteckt", True), ("unfertig", False)):
        shutil.copytree(ws.project_dir(name), ws.project_dir(copy))
        s = State.new(ws.project_dir(copy))
        if gate_b:
            s.approve("B", by="anna", text=f"B freigegeben (Variante {variant})", variant=variant)
        s.save()
    (ws.project_dir(name) / "request").mkdir()
    (ws.project_dir(name) / "request" / "issue.md").write_text("# Issue\n", encoding="utf-8")   # checkpoint D covers it
    s = State.new(ws.project_dir(name))
    s.approve("B", by="anna", text=f"B freigegeben (Variante {variant})", variant=variant)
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


@pytest.mark.parametrize("binding", [True, "ja", "true", 1, "y", "yes"])
def test_anything_but_false_makes_the_list_binding(ws, binding):
    p = profiles.for_division(ws, "FB 0.0")
    p.data["llm"] = {"binding": binding, "allowed": ["api_openai"]}
    assert not profiles.provider_allowed(p, "claude_cli") and profiles.provider_allowed(p, "API_OpenAI")


def test_unreadable_binding_list_allows_nothing_and_no_list_allows_everything(ws):
    p = profiles.for_division(ws, "FB 0.0")
    for broken in ("fake", None, {"fake": True}):
        p.data["llm"] = {"binding": True, "allowed": broken}
        assert not profiles.provider_allowed(p, "fake"), broken
    p.data["llm"] = "kaputt"
    assert not profiles.provider_allowed(p, "fake") and profiles.model_overrides(p) == {}
    for open_ in ({"binding": False, "allowed": []}, {"allowed": ["x"]}, {}):
        p.data["llm"] = open_
        assert profiles.provider_allowed(p, "fake"), open_
    p.data.pop("llm")
    assert profiles.provider_allowed(p, "fake") and profiles.provider_allowed(None, "fake")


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


def write_profile(ws, filename, **changes):
    (ws.profiles_dir / filename).write_text(yaml.safe_dump({**PROFILE, **changes}, allow_unicode=True), encoding="utf-8")


def test_rule_for_a_project_follows_the_profile(ws):
    rule = profiles.provider_rule(ws, "fb 0.0")
    assert rule.allowed == frozenset({"fake"}) and rule.permits("fake") and not rule.permits("claude_cli") and not rule.problem
    write_profile(ws, "fb00.yaml", llm={"binding": False, "allowed": ["fake"]})
    assert profiles.provider_rule(ws, "FB 0.0") == profiles.ProviderRule() and profiles.provider_rule(ws, "FB 0.0").permits("claude_cli")


def test_rule_fails_closed_on_an_unreadable_profile(ws):
    (ws.profiles_dir / "zzz.yaml").write_text("division: FB 9.9\n\tllm: x\n", encoding="utf-8")     # a tab: not YAML
    rule = profiles.provider_rule(ws, "FB 0.0")
    assert rule.problem and "zzz.yaml" in rule.problem and not rule.permits("fake")


def test_rule_fails_closed_when_the_division_matches_no_profile_but_binding_rules_exist(ws):
    for spelling in ("Fachbereich 0.0", "0.0", "FB-0.0", ""):
        rule = profiles.provider_rule(ws, spelling)
        assert rule.problem and not rule.permits("fake"), spelling
    write_profile(ws, "fb00.yaml", llm={"binding": False})
    assert profiles.provider_rule(ws, "Fachbereich 0.0") == profiles.ProviderRule()


def test_a_forgotten_copy_cannot_lift_the_rule(ws):
    write_profile(ws, "a_kopie.yaml", llm={})                                   # sorts first, has no rule
    assert profiles.provider_rule(ws, "FB 0.0").allowed == frozenset({"fake"})
    write_profile(ws, "b_zweite.yml", llm={"binding": True, "allowed": ["fake", "api_openai"]})
    assert profiles.provider_rule(ws, "FB 0.0").allowed == frozenset({"fake"})
    write_profile(ws, "c_dritte.yaml", llm={"binding": True, "allowed": ["api_openai"]})
    assert profiles.provider_rule(ws, "FB 0.0").allowed == frozenset() and not profiles.provider_rule(ws, "FB 0.0").permits("fake")


def test_no_profiles_at_all_means_no_rule(root):
    assert profiles.provider_rule(Workspace(root), "FB 0.0") == profiles.ProviderRule()


def test_problems_tell_the_steward_what_is_wrong(ws):
    write_profile(ws, "fb00.yaml", llm={"binding": "ja", "allowed": ["fake", "Claude-CLI", 3]})
    write_profile(ws, "kopie.yaml")
    write_profile(ws, "x.yaml", division="FB 1.1", llm="kaputt")
    write_profile(ws, "y.yaml", division="FB 2.2", llm={"binding": True, "allowed": "fake"})
    found = "\n".join(profiles.problems(ws))
    assert "fb00.yaml: „llm.binding“ sollte true oder false sein; 'ja' zählt als verbindlich" in found
    assert "unbekannten Anbieter 'Claude-CLI'" in found and "unbekannten Anbieter 3" in found
    assert "fb00.yaml, kopie.yaml: mehrere Profile" in found
    assert "x.yaml: „llm“ ist nicht lesbar" in found and "y.yaml: „llm.allowed“ ist keine Liste" in found


def test_bad_date_or_wrong_shapes_in_one_project_do_not_break_the_lists(ws, name):
    (ws.profiles_dir / "datum.yaml").write_text("division: FB 8.8\nupdated: 2026-13-01\n", encoding="utf-8")
    assert "datum.yaml: nicht lesbar" in "\n".join(profiles.problems(ws))
    (ws.project_dir("zweites") / "project.yaml").write_text("division: FB 0.0\nstart: 2026-02-30\n", encoding="utf-8")
    (ws.project_dir("versteckt") / "status.json").write_text('{"version": 1, "gates": {"B": "approved"}}', encoding="utf-8")
    (ws.project_dir("unfertig") / "status.json").write_text('{"version": 1, "steps": []}', encoding="utf-8")
    (ws.projects_dir / "-alt").mkdir()
    (ws.projects_dir / "-alt" / "project.yaml").write_text("division: FB 0.0\n", encoding="utf-8")
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0")] == [name]
    assert {b["project"] for b in profiles.building_blocks(ws, "FB 0.0")["object_types"]} == {name, "versteckt", "unfertig"}


def test_precedent_must_still_show_the_variant_that_was_approved(ws, name):
    design_file = ws.project_dir(name) / "design.json"
    design = json.loads(design_file.read_text(encoding="utf-8"))
    assert [x["project"] for x in profiles.precedents(ws, "FB 0.0", exclude="zweites")][0] == name
    s = State.load(ws.project_dir(name))
    s.data["gates"]["B"]["variant"] = "ZZ"                      # approved another variant than the design now names
    s.save()
    assert name not in [x["project"] for x in profiles.precedents(ws, "FB 0.0")]
    s.data["gates"]["B"]["variant"] = design["variant"]
    s.save()
    design_file.write_text(json.dumps({**design, "variant": "gibt_es_nicht"}), encoding="utf-8")
    s.approve("B", by="anna", text="B freigegeben")             # re-approved, but the design names no existing variant
    s.save()
    assert name not in [x["project"] for x in profiles.precedents(ws, "FB 0.0")]


def test_statuses_of_building_blocks(ws, name):
    def status():
        return {b["status"] for b in profiles.building_blocks(ws, "FB 0.0")["object_types"] if b["project"] == name}

    assert status() == {"beantragt"}
    (ws.project_dir(name) / "request" / "issue.md").write_text("# Issue, nachträglich geändert\n", encoding="utf-8")
    assert status() == {"beantragt"}                            # sent, then edited: still requested
    s = State.load(ws.project_dir(name))
    s.step_done(7, "bereit")
    s.save()
    assert status() == {"geliefert"}
    (ws.project_dir(name) / "spec.json").write_text(json.dumps({"object_types": [{"code": ["X"]}, {"code": " A.B "}, {"code": 7}], "vocabularies": "x"}), encoding="utf-8")
    assert [b["code"] for b in profiles.building_blocks(ws, "FB 0.0")["object_types"] if b["project"] == name] == ["A.B"]


RAW = "division: FB 7.2\nllm:\n  binding: true\n  allowed: [api_openai]\n"


def rule_for(root, text, filename="fb72.yaml", division="FB 7.2"):
    ws = Workspace(root)
    ws.profiles_dir.mkdir(exist_ok=True)
    (ws.profiles_dir / filename).write_text(text, encoding="utf-8")
    return ws, profiles.provider_rule(ws, division)


def test_raw_yaml_baseline(root):
    ws, rule = rule_for(root, RAW)
    assert rule.allowed == frozenset({"api_openai"}) and not rule.problem and profiles.problems(ws) == []
    assert profiles.for_division(ws, "FB 7.2").data["llm"]["binding"] is True


@pytest.mark.parametrize("text", [
    "division: FB 7.2\nllm:\n  bindend: true\n  allowed: [api_openai]\n",                           # German key
    "division: FB 7.2\nllm:\n  Binding: true\n  allowed: [api_openai]\n",                           # capitalised key
    "division: FB 7.2\nLLM:\n  binding: true\n  allowed: [api_openai]\n",                           # capitalised section
    "division: FB 7.2\nllm:\nbinding: true\nallowed: [api_openai]\n",                               # children not indented
    "division: FB 7.2\nllm:\n  binding: true\n  allowed: [api_openai]\nllm:\n  models: {}\n",       # second llm block
    "division: FB 7.2\nllm:\n  binding: true\n  binding: false\n  allowed: [api_openai]\n",         # key twice
    "divison: FB 7.2\nllm:\n  binding: true\n  allowed: [api_openai]\n",                            # typo in division
])
def test_a_typo_never_opens_the_door(root, text):
    ws, rule = rule_for(root, text)
    assert rule.problem and "fb72.yaml" in rule.problem
    assert not rule.permits("claude_cli") and not rule.permits("api_openai")
    assert any(p.startswith("fb72.yaml:") for p in profiles.problems(ws))


def test_empty_binding_counts_as_binding(root):
    _ws, rule = rule_for(root, "division: FB 7.2\nllm:\n  binding:\n  allowed: [api_openai]\n")
    assert rule.allowed == frozenset({"api_openai"}) and not rule.permits("claude_cli")


def test_misnamed_profile_file_blocks_and_is_reported(root):
    ws, rule = rule_for(root, RAW, filename="fb72.yaml.txt")
    assert rule.problem and "fb72.yaml.txt" in rule.problem and not rule.permits("claude_cli")
    assert any(p.startswith("fb72.yaml.txt: wird nicht gelesen") for p in profiles.problems(ws))


def test_upper_case_ending_is_read(root):
    _ws, rule = rule_for(root, RAW, filename="FB72.YAML")
    assert rule.allowed == frozenset({"api_openai"}) and not rule.problem


def test_typo_in_another_divisions_profile_blocks_only_that_division(root):
    ws, _ = rule_for(root, RAW)
    (ws.profiles_dir / "fb11.yaml").write_text("division: FB 1.1\nllm:\n  bindend: true\n", encoding="utf-8")
    assert profiles.provider_rule(ws, "FB 7.2").allowed == frozenset({"api_openai"}) and not profiles.provider_rule(ws, "FB 7.2").problem
    assert "fb11.yaml" in profiles.provider_rule(ws, "FB 1.1").problem
    assert any(p.startswith("fb11.yaml: unbekannter Eintrag „llm.bindend“") for p in profiles.problems(ws))


def test_notes_and_all_documented_keys_are_accepted(root):
    text = ("division: FB 7.2\nbam_oe: X\nmaintainers: [A]\ninstances: {}\ninventory_projects: []\nstandard: {ref: main}\n"
            "recommendations: []\nprecedents: {}\nglossary: []\ninterview_extra: []\nnotes: frei\n"
            "llm: {binding: false, allowed: [], default: api_openai, models: {}}\n")
    ws, rule = rule_for(root, text)
    assert rule == profiles.ProviderRule() and profiles.problems(ws) == []


def test_typo_plus_division_mismatch_still_fails_closed(root):
    text = "division: FB 7.2\nllm:\n  bindend: true\n  allowed: [api_openai]\n"
    _ws, rule = rule_for(root, text, division="Fachbereich 7.2")
    assert rule.problem and not rule.permits("claude_cli")


def test_editor_backups_are_not_profiles(root):
    ws, _ = rule_for(root, RAW)
    for backup in ("fb72.yaml~", "fb72.yaml.bak", "fb72.yaml.orig"):
        (ws.profiles_dir / backup).write_text("kaputt: [", encoding="utf-8")
    assert profiles.provider_rule(ws, "FB 7.2").allowed == frozenset({"api_openai"}) and profiles.problems(ws) == []
