"""The design tokens live in tools/bam_tokens.css (shared with the app's web interface). Moving them out of
render_review.py must not change a single character of any generated page, and the embedding switch
(--embedded) must add to the page only, never change the plain output.
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_review as rr  # noqa: E402
from test_second_project import NAME, make_repo  # noqa: E402

# sha256 of the HTML of every view of the test project (tools/tests/fixtures/synthese), taken before the tokens moved.
# Nothing in these pages varies from run to run (no dates, no absolute paths), so nothing is neutralised
# except the line endings: write_text gives CRLF on Windows, so the text is compared with LF.
HASHES = {
    "antrag": "e90d41213cf6c4efb86db18c27706c45764e35e92bf079e1bc872d661ad87324",
    "prd": "c937b7d126f194df6e7eb506dcbe3e7ac070ba1c620bf23579c8a26e8ccbd038",
    "struktur": "1c9dcee04c1ecb504f62d3b344d451fc6f2c7118f3ea178a4dbf1e8e71052fec",
    "trockenlauf": "2bfa718f599df144188d8b18bf80337fe2533825149d95c064a09a8cc45c7e4d",
}
TOKENS = ROOT / "tools" / "bam_tokens.css"
CRLF = chr(13) + chr(10)


def render(tmp: Path, view: str, *extra: str) -> str:
    repo = tmp / "repo"
    if not repo.exists():
        make_repo(repo)
    out = tmp / f"{view}.html"
    assert rr.main([NAME, view, "--repo", str(repo), "--out", str(out), *extra]) == 0
    return out.read_bytes().decode("utf-8").replace(CRLF, chr(10))


def test_every_view_is_covered():
    assert set(HASHES) == set(rr.VIEWS)


def test_pages_are_character_for_character_unchanged(tmp_path):
    got = {v: hashlib.sha256(render(tmp_path, v).encode("utf-8")).hexdigest() for v in sorted(rr.VIEWS)}
    assert got == HASHES


def test_tokens_live_in_the_css_file_only():
    css = TOKENS.read_text(encoding="utf-8")
    assert css.startswith("/* BAM Design System")
    assert ":root{color-scheme:light;" in css and "--bam-petrol:#002832" in css
    assert "box-sizing" not in css and "body{" not in css
    src = (ROOT / "tools" / "render_review.py").read_text(encoding="utf-8")
    assert "--bam-petrol:" not in src.replace("var(--bam-petrol)", "")
    assert not re.search(r"--bam-petrol\s*:\s*#", src)
    assert "#002832" not in src and "color-scheme" not in src


def test_missing_token_file_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr(rr, "TOKENS_CSS", tmp_path / "gibt-es-nicht.css")
    with pytest.raises(rr.TokenFileError, match="Design-Token"):
        rr.page("T", "<p>x</p>", False)


def test_embedded_is_the_plain_page_with_the_apps_wording_and_one_script(tmp_path):
    for view in sorted(rr.VIEWS):
        plain = render(tmp_path, view)
        emb = render(tmp_path, view, "--embedded")
        assert "bam-review" not in plain
        assert "window.parent.postMessage" in emb and 'm.source="bam-review"' in emb
        for kind in ("ready", "height", "answer", "ResizeObserver"):
            assert kind in emb
        assert f'var VIEW="{view}";' in emb
        # the embedded page is the plain page, with the wording for the app, plus exactly one script block at the end
        head, tail = emb.split("<script>" + rr.EMBED_JS.replace("@@VIEW@@", f'"{view}"') + "</script>\n")
        expected = plain
        for old, new in rr.EMBED_WORDING:
            expected = expected.replace(old, new)
        assert head + tail == expected


def test_the_embedded_page_does_not_speak_of_a_chat_or_of_copying_the_answer(tmp_path):
    """In the app there is no chat to paste into: the frame hands the text to the app, which shows it as a proposal."""
    seen = ""
    for view in sorted(rr.VIEWS):
        plain = render(tmp_path, view)
        emb = render(tmp_path, view, "--embedded")
        seen += plain
        for word in ("Chat", "chat", "Text kopieren", "Copy text", "kopierten Text", "copied text"):
            assert word not in emb, (view, word)
    for old, new in rr.EMBED_WORDING:          # the table cannot rot: every old wording is still in some plain page
        assert old in seen, old
        assert old != new and "Chat" not in new and "chat" not in new


def test_only_the_answer_buttons_hand_a_text_to_the_app():
    """Other copy buttons of a page (texts for an issue or a mail) must not arrive in the app as the answer, and the
    placeholder shown while parts are unanswered is not an answer. The sending part D of the request page is removed
    in the app: the app has its own step for sending, after C, and "D gesendet" in the answer of C led to a loop."""
    js = rr.EMBED_JS
    assert "querySelectorAll(\"button[data-copy='#out']\")" in js and "#out-d" not in js
    assert 'getElementById("send")' in js and "removeChild(send)" in js
    assert 'querySelectorAll("button[data-copy]")' not in js
    assert "Bitte zuerst alle Teile beantworten" in js and "Please answer every part first" in js
    assert js.index("WAIT.test") < js.index('type:"answer"')


def test_embedded_python_parameter(tmp_path):
    body = "<p>x</p>"
    assert "bam-review" not in rr.page("T", body, False)
    assert "bam-review" not in rr.page("T", body, False, embedded=False)
    emb = rr.page("T", body, False, embedded=True, view="prd")
    assert 'bam-review' in emb and '"prd"' in emb
