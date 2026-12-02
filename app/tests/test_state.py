import json

import pytest

from bam_app.state import FILE, NotApproval, NothingToApprove, State, StateError, adopt, approval_variant, detect, is_approval, sha


@pytest.fixture
def pdir(root, name):
    folder = root / "projects" / name
    if not (folder / "ablauf.md").exists():       # the test project predates the app; projects it creates start with this file
        (folder / "ablauf.md").write_text("| Nr. | Schritt |\n|---|---|\n| 01 | Einwaage |\n", encoding="utf-8")
    return folder


def test_roundtrip_writes_status_md(pdir):
    s = State.new(pdir)
    s.step_done(1, "Katalog v0.17.0")
    s.save()
    again = State.load(pdir)
    assert again.step == 2 and again.data["steps"]["1"]["note"] == "Katalog v0.17.0"
    md = (pdir / "STATUS.md").read_text(encoding="utf-8")
    assert "| 1 | Standard laden | erledigt |" in md and "| ◆ A | PRD freigegeben | offen |" in md


def test_load_returns_none_without_file(pdir):
    assert State.load(pdir) is None


def test_approval_goes_stale_when_the_file_changes(pdir):
    s = State.new(pdir)
    s.approve("A", by="anna", text="A freigegeben")
    assert s.gate("A") == "freigegeben" and s.stale_files("A") == []
    (pdir / "prd.md").write_text("anders", encoding="utf-8")
    assert s.gate("A") == "veraltet" and s.stale_files("A") == ["prd.md"]


def test_change_request_is_not_an_approval(pdir):
    s = State.new(pdir)
    with pytest.raises(NotApproval):
        s.approve("A", by="anna", text="Abschnitt 3: bitte Schritt 04 ergänzen")
    assert s.gate("A") == "offen"


@pytest.mark.parametrize("text,gate,ok", [
    ("A freigegeben", "A", True), ("B approved (variant A)", "B", True), ("  b Freigegeben (Variante C)", "B", True),
    ("B freigegeben", "A", False), ("nicht A freigegeben", "A", False), ("", "A", False)])
def test_is_approval(text, gate, ok):
    assert is_approval(gate, text) is ok


def test_variant_and_skip(pdir):
    s = State.new(pdir)
    s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
    s.skip_gate("C", "nichts zu beantragen")
    assert s.data["gates"]["B"]["variant"] == "A" and s.gate("C") == "entfällt"
    assert "nichts zu beantragen" in s.status_md()


def test_deviation_and_log(pdir):
    s = State.new(pdir)
    s.deviate("structure.patterns", "M1,M4,M5", "M2", "Messungen sind unabhängig voneinander")
    s.log("Projekt angelegt")
    md = s.status_md()
    assert "Messungen sind unabhängig voneinander" in md and "Projekt angelegt" in md


def test_detect_suggests_and_adopt_takes_what_the_person_confirms(pdir):
    found = detect(pdir)
    assert found["files"] == {"prd.md": True, "design.json": True, "gap-report.md": False, "spec.json": True, "structure.json": True}
    assert found["steps"] == [1, 2, 4, 6]
    (pdir / "STATUS.md").write_text("# Status von Variante 2\n\nOffene Fragen: Equipment-Pfade\n", encoding="utf-8")
    s = adopt(pdir, steps=[1, 2, 3, 4], approved=["A", "B", "D"], by="anna")
    assert s.gate("A") == "freigegeben" and s.gate("B") == "freigegeben" and s.gate("E") == "offen" and s.step == 5
    assert s.data["gates"]["A"]["note"] == "übernommen aus Variante 2"
    assert "Offene Fragen" in (pdir / "STATUS.variante2.md").read_text(encoding="utf-8")
    assert "STATUS.variante2.md" in s.data["log"][-1]["text"]
    assert s.gate("D") == "freigegeben"                       # request/issue.md does not exist yet ...
    (pdir / "request").mkdir()
    (pdir / "request" / "issue.md").write_text("# Issue\n", encoding="utf-8")
    assert s.gate("D") == "veraltet"                          # ... once it appears, nobody has approved it
    with pytest.raises(FileExistsError):
        adopt(pdir, steps=[1], approved=[], by="anna")


def test_unfilled_template_does_not_count(pdir):
    (pdir / "prd.md").write_text("# PRD: <Titel> (<Fachbereich>)\n", encoding="utf-8")
    found = detect(pdir)
    assert found["files"]["prd.md"] is False and 2 not in found["steps"]


def test_hash_ignores_line_endings_bom_and_json_layout(tmp_path):
    a, b, c = tmp_path / "a.md", tmp_path / "b.md", tmp_path / "c.md"
    a.write_bytes("# Titel\nZeile  \nÄ\n".encode("utf-8"))
    b.write_bytes(b"\xef\xbb\xbf" + "# Titel\r\nZeile  \r\nÄ\r\n".encode("utf-8"))
    c.write_bytes("# Titel\nZeile\nÄ\n".encode("utf-8"))                 # two trailing spaces are a line break in Markdown
    assert sha(a) == sha(b) != sha(c) and sha(a).startswith("sha256n:")
    x, y, z, bad = tmp_path / "x.json", tmp_path / "y.json", tmp_path / "z.json", tmp_path / "bad.json"
    x.write_text('{"a": 1, "b": [1, 2]}', encoding="utf-8")
    y.write_bytes(b'{\r\n  "b": [1, 2],\r\n  "a": 1\r\n}\r\n')
    z.write_text('{"a": 2, "b": [1, 2]}', encoding="utf-8")
    bad.write_text("{kein json", encoding="utf-8")
    assert sha(x) == sha(y) != sha(z) and sha(bad).startswith("sha256n:")


def test_approval_survives_a_line_ending_change(pdir):
    s = State.new(pdir)
    s.approve("A", by="anna", text="A freigegeben")
    lf = (pdir / "prd.md").read_bytes().replace(b"\r\n", b"\n")
    (pdir / "prd.md").write_bytes(lf)
    assert b"\r\n" not in (pdir / "prd.md").read_bytes() and s.gate("A") == "freigegeben"
    (pdir / "prd.md").write_bytes(lf.replace(b"\n", b"\r\n"))
    assert b"\r\n" in (pdir / "prd.md").read_bytes() and s.gate("A") == "freigegeben"
    (pdir / "prd.md").write_bytes(lf + b"Nachtrag\n")
    assert s.gate("A") == "veraltet"


@pytest.mark.parametrize("text,ok", [
    ("A freigegeben", True), ("A approved.", True), ("A: freigegeben", True), ("Prüfpunkt A freigegeben", True),
    ("◆ A freigegeben", True), ("A ist freigegeben!", True), ("a approved (variant B)", True),
    ("A freigegeben, aber bitte noch Abschnitt 3 ändern", False), ("A approved, but change section 3", False),
    ("A freigegeben?", False), ("A freigegeben: nein", False), ("A nicht freigegeben", False),
    ("Bitte A freigeben", False), ("AB freigegeben", False)])
def test_only_a_plain_approval_counts(text, ok):
    assert is_approval("A", text) is ok


def test_unknown_gate_and_variant_from_the_text():
    assert not is_approval("Z", "Z freigegeben")
    assert approval_variant("B", "B freigegeben (Variante C)") == "C"
    assert approval_variant("B", "B approved") is None and approval_variant("B", "bitte ändern") is None


def test_variant_is_taken_from_the_text_when_not_given(pdir):
    s = State.new(pdir)
    s.approve("B", by="anna", text="B approved (variant A)")
    assert s.data["gates"]["B"]["variant"] == "A"


def test_nothing_to_approve_when_a_covered_file_is_missing(pdir):
    s = State.new(pdir)
    with pytest.raises(NothingToApprove, match="gap-report.md"):
        s.approve("C", by="anna", text="C freigegeben")
    assert s.gate("C") == "offen"


def test_gate_with_two_files_and_a_deleted_file(pdir):
    (pdir / "gap-report.md").write_text("# Abgleich\n", encoding="utf-8")
    s = State.new(pdir)
    s.approve("C", by="anna", text="C freigegeben", note="mit Hinweis")
    assert s.gate("C") == "freigegeben" and sorted(s.data["gates"]["C"]["files"]) == ["gap-report.md", "spec.json"]
    assert "mit Hinweis" in s.status_md()
    (pdir / "spec.json").unlink()
    assert s.gate("C") == "veraltet" and s.stale_files("C") == ["spec.json"]


def test_save_keeps_a_backup_and_load_falls_back_to_it(pdir):
    s = State.new(pdir)
    s.log("erster Stand")
    s.save()
    s.log("zweiter Stand")
    s.save()
    assert State.load(pdir).recovered is False
    assert (pdir / (FILE + ".bak")).is_file() and not (pdir / (FILE + ".tmp")).exists()
    (pdir / FILE).write_text('{"version": 1, "st', encoding="utf-8")       # cut off while writing
    again = State.load(pdir)
    assert again.recovered and [e["text"] for e in again.data["log"]][0] == "erster Stand"
    assert "Sicherung wiederhergestellt" in again.data["log"][-1]["text"]
    (pdir / (FILE + ".bak")).write_text("", encoding="utf-8")
    with pytest.raises(StateError, match="beschädigt"):
        State.load(pdir)


def test_newer_version_is_refused_and_missing_keys_are_filled(pdir):
    (pdir / FILE).write_text(json.dumps({"version": 2}), encoding="utf-8")
    with pytest.raises(StateError, match="neueren Version"):
        State.load(pdir)
    (pdir / FILE).write_text(json.dumps({"version": 1, "steps": {"1": {"state": "done"}}}), encoding="utf-8")
    s = State.load(pdir)
    assert s.step == 2 and s.data["deviations"] == [] and s.gate("A") == "offen" and "Verlauf" in s.status_md()


def test_step_with_skipped_steps_and_finished(pdir):
    s = State.new(pdir)
    assert not s.finished
    for n in (1, 2, 3, 4, 5):
        s.step_done(n)
    s.step_done(6, skipped=True)
    s.step_done(7, skipped=True)
    assert s.step == 8 and not s.finished
    s.step_done(8)
    assert s.step == 8 and s.finished


def test_status_table_survives_pipes_and_line_breaks(pdir):
    s = State.new(pdir)
    s.step_done(1, "a | b\nc")
    s.approve("A", by="an|na", text="A freigegeben", note="x\ny")
    s.log("eins | zwei\ndrei")
    rows = [line for line in s.status_md().splitlines() if line.startswith("|")]
    assert all(line.replace("\\|", "").count("|") == 6 for line in rows)
    assert "- " + s.data["log"][0]["date"] + ": eins \\| zwei drei" in s.status_md()
    md = s.status_md()
    assert md.index("| ◆ E |") < md.index("| 8 |")              # the dry-run approval comes before "anlegen"


def test_version_that_is_not_a_number_is_a_damaged_file(pdir):
    for bad in ('"eins"', "null", "true"):
        (pdir / FILE).write_text('{"version": ' + bad + "}", encoding="utf-8")
        with pytest.raises(StateError, match="beschädigt"):
            State.load(pdir)


def test_variant_in_text_and_argument_must_agree(pdir):
    s = State.new(pdir)
    with pytest.raises(NotApproval):
        s.approve("B", by="anna", text="B freigegeben (Variante C)", variant="A")
    assert s.gate("B") == "offen"
    s.approve("B", by="anna", text="B freigegeben (Variante A)", variant="A")
    assert s.data["gates"]["B"]["variant"] == "A"


@pytest.mark.parametrize("bad", ['{"version": 1, "steps": []}', '{"version": 1, "gates": {"B": "approved"}}',
                                 '{"version": 1, "gates": null}', '{"version": 1, "log": "x"}', '{"version": 1, "steps": {"1": 3}}'])
def test_wrong_shape_is_a_damaged_file(pdir, bad):
    (pdir / FILE).write_text(bad, encoding="utf-8")
    with pytest.raises(StateError, match="beschädigt"):
        State.load(pdir)


def test_approval_of_a_goes_stale_when_ablauf_md_changes(pdir):
    (pdir / "ablauf.md").write_text("| Nr. | Schritt |\n|---|---|\n| 01 | Einwaage |\n", encoding="utf-8")
    s = State.new(pdir)
    s.approve("A", by="anna", text="A freigegeben")
    assert s.gate("A") == "freigegeben"
    (pdir / "ablauf.md").write_text("| Nr. | Schritt |\n|---|---|\n| 01 | Anderes |\n", encoding="utf-8")
    assert s.gate("A") == "veraltet" and s.stale_files("A") == ["ablauf.md"]
