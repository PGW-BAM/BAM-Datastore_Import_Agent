import pytest

from bam_app.state import NotApproval, State, adopt, detect, is_approval


@pytest.fixture
def pdir(root, name):
    return root / "projects" / name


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


def test_detect_and_adopt_a_variant_2_project(pdir):
    found = detect(pdir)
    assert found["files"]["prd.md"] and found["files"]["design.json"] and found["files"]["structure.json"]
    assert found["step"] == 8
    s = adopt(pdir, approved=["A", "B"], by="anna")
    assert s.gate("A") == "freigegeben" and s.gate("B") == "freigegeben" and s.gate("E") == "offen"
    assert "übernommen" in s.data["gates"]["A"]["text"]
