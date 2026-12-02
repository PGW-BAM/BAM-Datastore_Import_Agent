"""Behaviour checks for tools/catalog_candidates.py (needs generated/catalog.json).

Run:  python -m pytest evals/candidates -q
"""
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import catalog_candidates as cc  # noqa: E402


@pytest.fixture(scope="module")
def search():
    return cc.CandidateSearch()


def codes(rows):
    return [r["code"] for r in rows]


def test_units_are_extracted_and_degree_is_normalised():
    assert cc.units("Thickness [mm]") == {"mm"}
    assert cc.units("Winkelverzug [°]") == {"deg"}


def test_known_words_are_not_split_unknown_compounds_are(search):
    assert cc.decompound("pruefmaschine") == []  # in the catalog as a word
    assert "fehler" in cc.decompound("nahtfehler")
    assert "beschreibung" in cc.decompound("freitextbeschreibung")


def test_generic_parent_follows_specific_hit(search):
    rows = search.search("Measuring amplifier", "inventory_type", k=10)
    top = codes(rows)
    assert top[0] == "INSTRUMENT.MEASURING_AMPLIFIER"
    assert "INSTRUMENT" in top[:3]


def test_vocabulary_terms_make_the_type_findable(search):
    # "adhesive" is only a term of AUXILIARY_MATERIAL_TYPE, not text of AUXILIARY_MATERIAL itself
    assert "AUXILIARY_MATERIAL" in codes(search.search("adhesive", "inventory_type", k=5))


def test_small_pools_are_returned_completely(search):
    rows = search.search("photos", "dataset_type", k=3)
    assert len(rows) == len(search.pools["DatasetType"])


def test_data_type_mismatch_is_flagged(search):
    rows = search.search("Start time", "property", k=10, data_type="TIMESTAMP")
    flagged = [r for r in rows if any("data type" in n for n in r.get("notes", []))]
    assert all(r["data_type"] not in ("TIMESTAMP", "DATE") for r in flagged)


def test_bilingual_german_half_matches(search):
    # OPERATOR's German description contains "Person ... die Messung durchführt"
    assert "OPERATOR" in codes(search.search("Person, die die Messung durchführt", "property", k=5))


def test_requirements_output_is_compact_valid_json(search):
    req = json.loads((ROOT / "generated/welded_fatigue_v2/requirements.json").read_text(encoding="utf-8"))
    result = cc.run_needs(search, cc.needs_from_requirements(req), k=5)
    parsed = json.loads(cc.dump_compact(result))
    assert parsed["catalog_sha"] == search.meta["sha"]
    used = {c[0] for n in parsed["needs"] for c in n["candidates"]}
    assert used <= set(parsed["entries"])  # every candidate is described (once)
    # small pools are complete in entries even beyond the per-need top-k
    assert len([c for c in parsed["entries"] if c in {d["code"] for d in search.pools["DatasetType"]}]) == \
        len(search.pools["DatasetType"])


def test_design_choice_is_always_resolvable(search):
    design = json.loads((ROOT / "generated/welded_fatigue_v2/design.json").read_text(encoding="utf-8"))
    parsed = json.loads(cc.dump_compact(cc.run_needs(search, cc.needs_from_design(design), k=8)))
    for n in parsed["needs"]:
        status = n.get("design_choice_status", "")
        if status.startswith("catalog entry"):
            assert n["design_choice"] in parsed["entries"], n["id"]
    strain = next(n for n in parsed["needs"] if n["id"].startswith("inventory:Strain gauge"))
    assert strain["design_choice"] == "AUXILIARY_MATERIAL"
    # the line number follows the bam-masterdata version the catalog was built from
    assert re.fullmatch(r".*object_types\.py:\d+", parsed["entries"]["AUXILIARY_MATERIAL"]["ref"])
