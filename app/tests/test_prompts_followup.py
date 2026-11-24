from pathlib import Path

import pytest

PROMPTS = Path(__file__).resolve().parents[1] / "bam_app" / "prompts"

EXPECT = {
    "antragstexte.md": ["2. Schreiben Sie out/request/issue.md (englisch): im Abschnitt „Why“",
                        "„New object types“ und „New vocabularies“",
                        "Zwei Ausnahmen in der Mail bleiben stehen", "`<Issue-Link>` und `<Name>`",
                        "5. Die vorbefüllten Tabellen bleiben, wie sie sind"],
    "datenmodell.md": ['"vocabulary": "CODE_DES_VORHANDENEN_VOKABULARS"', "Ohne ERWEITERN-Zeilen gibt es die Datei nicht.",
                       "9. Die Dateien enthalten nur Importe aus `bam_masterdata`"],
    "objektliste.md": ["sind nur die Codes, ohne Schrägstrich", "Andere Dateien als diese dürfen in `@file:` nicht stehen."],
    "_regeln.md": ["nach Code und nach Bedeutung (wenn die Datei unter den Eingaben steht)"],
}


@pytest.mark.parametrize("fname", list(EXPECT))
def test_the_prompt_has_the_new_wording(fname):
    raw = (PROMPTS / fname).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8")
    for part in EXPECT[fname]:
        assert part in text, part
    assert len(text) > 200


def test_the_review_prompt_knows_the_reason_of_a_revision():
    text = (PROMPTS / "gegenpruefung.md").read_text(encoding="utf-8")
    assert ("   Gibt es in/anlass_ueberarbeitung.md, wurde das Ergebnis aus diesem Anlass überarbeitet; es muss zum jetzigen "
            "Stand der Eingaben passen.") in text


def test_old_wording_is_gone():
    assert "Einzige Ausnahme" not in (PROMPTS / "antragstexte.md").read_text(encoding="utf-8")
