"""The review page for checkpoint B renders from the FB 7.2 example files (offline)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import render_review as rr  # noqa: E402


def test_struktur_page_renders_fb72(tmp_path):
    out = tmp_path / "struktur.html"
    assert rr.main(["fb72_welded_fatigue", "struktur", "--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>") and "</html>" in html
    for part in ("Prüfpunkt B", "SAMPLE.WELDED_FATIGUE_SPECIMEN", "Strain Gauge Application", "Serientabelle",
                 "Stumpfstoß", "Text kopieren", 'data-item="aufbau"', "FB 7.2", "S-N tests on welded joints",
                 "Kette wie bisher auf dev1", "(empfohlen)"):
        assert part in html, part
    assert "<title>Strukturvorschlag · Wöhlerversuche an Schweißverbindungen</title>" in html
    assert html.count('class="fb"') == 7  # build-up, steps, 2 forms, table, lists, terms


def test_before_step_8_the_series_table_shows_the_examples_of_the_design():
    m = rr.Model(ROOT, "fb72_welded_fatigue")
    m.structure = {}
    cols = m.design["layout"]["series_table"]
    html = rr.view_struktur(m)
    assert "nur zur Information" in html and "structure.json (fiktiv)" not in html
    assert 'data-item="tabelle"' not in html and not rr.series_values_shown(m)     # nothing to see, nothing to confirm
    cols[0]["examples"] = ["S1-01", "S1-02", "S1-03"]
    cols[1]["examples"] = ["Bruch <b>"]
    html = rr.view_struktur(m)
    assert "erfundene Beispiele aus dem Entwurf" in html and "S1-03" in html and "Bruch &lt;b&gt;" in html
    assert 'data-item="tabelle"' in html and rr.series_values_shown(m)
    table = html.split("So sieht die Serientabelle aus")[1].split("</table>")[0]
    assert table.count("<tr>") == 4          # the head and three example rows


def test_fragment_has_no_document_wrapper(tmp_path):
    out = tmp_path / "f.html"
    rr.main(["fb72_welded_fatigue", "struktur", "--fragment", "--out", str(out)])
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<title>") and "<html" not in html and "<body" not in html


def test_every_new_name_is_bilingual():
    m = rr.Model(ROOT, "fb72_welded_fatigue")
    html = rr.view_struktur(m)
    assert m.missing == set(), f"names without German: {sorted(m.missing)}"
    for pair in ("Geschweißte Ermüdungsprobe", "Welded fatigue specimen", "Herkunftsblech", "Source sheet",
                 "Probenidentifikation", "Specimen Identification", "Hoch", "High"):
        assert pair in html, pair
    assert "nur EN" in html  # standard fields without German are shown, not flagged as gaps


def test_new_properties_carry_property_label_de():
    import json
    spec = json.loads((ROOT / "generated" / "welded_fatigue_v2" / "spec.json").read_text(encoding="utf-8"))
    m = rr.Model(ROOT, "fb72_welded_fatigue")
    for t in spec["object_types"]:
        for p in t["properties"]:
            if p["code"] in m.new_codes:
                assert p.get("label_de"), p["code"]


def test_prd_page_a_and_markdown_versions(tmp_path):
    out = tmp_path / "prd.html"
    assert rr.main(["fb72_welded_fatigue", "prd", "--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    for part in ("Prüfpunkt A", 'data-gate="A"', "Vorqualitätsprüfung der Schweißnaht", "ZEISS GOM ATOS 5",
                 "Hinweise des Agenten", "WELDING.WELD_TYPE"):
        assert part in html, part
    assert html.count('class="step test"') == 12  # the workflow table becomes 12 step cards
    for view in ("prd", "struktur", "antrag", "trockenlauf"):
        o = tmp_path / f"{view}.html"
        assert rr.main(["fb72_welded_fatigue", view, "--out", str(o)]) == 0
        md = o.with_suffix(".md").read_text(encoding="utf-8")
        assert md.startswith("# Wöhlerversuche an Schweißverbindungen / S-N tests on welded joints"), view
        assert "<" not in md.split("\n")[0] and "freigegeben" in md
    assert "(empfohlen / recommended)" in (tmp_path / "struktur.md").read_text(encoding="utf-8")


def test_the_request_page_lists_every_warning_and_asks_about_terms_apart_from_the_check(tmp_path):
    out = tmp_path / "antrag.html"
    assert rr.main(["fb72_welded_fatigue", "antrag", "--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    check = html.split("Automatische Prüfung")[1].split("</section>")[0]
    terms = html.split("Begriffe in beiden Sprachen")[1].split("</section>")[0]
    assert 'class="fb"' not in check and 'data-item="begriffe"' in terms       # the check is information only
    m = rr.Model(ROOT, "fb72_welded_fatigue")
    texts = ((m.request or {}).get("checker") or {}).get("warning_texts", [])
    for w in texts:                                                           # every warning is there to read
        assert rr.E(w) in check, w


def test_markdown_reader():
    blocks = rr.md_blocks("Text **fett**\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- x\n- y\n\n1. eins\n   weiter\n")
    assert [b[0] for b in blocks] == ["p", "table", "ul", "ol"]
    assert blocks[1][2] == [["1", "2"]] and blocks[3][1] == ["eins weiter"]
    assert rr.split_top("a, b (x, y), –") == ["a", "b (x, y)"]
