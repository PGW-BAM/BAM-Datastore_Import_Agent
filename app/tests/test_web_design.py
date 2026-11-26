"""The design rules of the pages: tokens only, no |safe, every template on the base, every form with its token, every
input with a label, addresses of session pages only through url(), and the pattern page /muster."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from test_web_server import colour_or_font_literals          # noqa: E402
from web_fakes import app_with_fakes, no_real_children        # noqa: E402,F401
from web_kit import url                                       # noqa: E402

WEB = Path(__file__).resolve().parents[1] / "bam_app" / "web"
TEMPLATES = sorted((WEB / "templates").rglob("*.html"))
STATIC = sorted(p for p in (WEB / "static").rglob("*") if p.is_file())
VIEWS = sorted(WEB.glob("views_*.py"))
PARTIALS = {"_ui.html", "_ki_karten.html"}          # macros and included parts: they do not extend the base


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


def test_every_page_template_extends_the_base():
    for path in TEMPLATES:
        text = path.read_text(encoding="utf-8")
        if path.name == "base.html":
            continue
        if path.name in PARTIALS:
            assert "{% extends" not in text and path.name.startswith("_"), path.name
            continue
        assert text.lstrip().startswith('{% extends "base.html" %}'), path.name


def test_partials_start_with_an_underscore_and_are_known():
    assert {p.name for p in TEMPLATES if p.name.startswith("_")} == PARTIALS


def test_no_colour_font_safe_or_inline_code_in_any_new_file():
    for path in TEMPLATES + STATIC:
        if path.suffix in (".html", ".css", ".js"):
            text = path.read_text(encoding="utf-8")
            assert colour_or_font_literals(text) == [], path.name
            assert not re.search(r"\|\s*safe\b|Markup\(|autoescape\s+false", text), path.name
    for path in TEMPLATES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)", text), path.name
        assert not re.search(r"<style\b|\sstyle\s*=|\son[a-z]+\s*=|javascript:", text, re.I), path.name
    for path in list(WEB.glob("*.py")):
        assert "Markup(" not in path.read_text(encoding="utf-8"), path.name


LITERAL_PAGE = re.compile(r"""(?:href|action|src|formaction)\s*=\s*["']/(?!static/)""")
LITERAL_REDIRECT = re.compile(r"""RedirectResponse\(\s*f?["']/|\burl\s*=\s*f?["']/""")


def test_the_address_rule_scanner_finds_what_it_should():
    assert LITERAL_PAGE.search('<a href="/ki">') and LITERAL_PAGE.search("<form action='/x'>")
    assert LITERAL_PAGE.search('<img src="/bild">') and LITERAL_PAGE.search('<button formaction="/y">')
    assert not LITERAL_PAGE.search('<link href="/static/app.css">') and not LITERAL_PAGE.search('<a href="{{ url(\'/ki\') }}">')
    assert LITERAL_REDIRECT.search('RedirectResponse("/ki", status_code=303)') and LITERAL_REDIRECT.search('x(url="/ki")')
    assert not LITERAL_REDIRECT.search('redirect(request, "/ki")')


def test_session_pages_are_only_addressed_through_the_helper():
    for path in TEMPLATES + VIEWS:
        text = path.read_text(encoding="utf-8")
        assert not LITERAL_PAGE.search(text), path.name
        assert not LITERAL_REDIRECT.search(text), path.name
    for path in STATIC:
        if path.suffix == ".js":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r"""fetch\(\s*["']/""", text), path.name         # addresses come from the page


class Forms(HTMLParser):
    """Collects forms (with their hidden _csrf), inputs and labels of a page."""

    def __init__(self):
        super().__init__()
        self.forms, self.inputs, self.labels, self.ids, self.wrapped = [], [], set(), [], 0
        self._form = None
        self._label_depth = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "form":
            self._form = {"method": (a.get("method") or "get").lower(), "csrf": False}
            self.forms.append(self._form)
        elif tag == "label":
            self._label_depth += 1
            if a.get("for"):
                self.labels.add(a["for"])
        elif tag in ("input", "select", "textarea"):
            kind = (a.get("type") or "text").lower()
            if kind == "hidden":
                if a.get("name") == "_csrf" and self._form is not None and a.get("value"):
                    self._form["csrf"] = True
                return
            self.inputs.append({"id": a.get("id"), "type": kind, "name": a.get("name"), "value": a.get("value"),
                                "autocomplete": a.get("autocomplete"), "in_label": self._label_depth > 0})

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "label":
            self._label_depth -= 1


def check_page(html: str) -> Forms:
    parsed = Forms()
    parsed.feed(html)
    for f in parsed.forms:
        if f["method"] == "post":
            assert f["csrf"], "a form without its token"
    for i in parsed.inputs:
        assert i["id"] and (i["id"] in parsed.labels or i["in_label"]), f"an input without a label: {i}"
        if i["type"] == "password":
            assert i["autocomplete"] == "off" and not i["value"], i
    assert len(parsed.ids) == len(set(parsed.ids)), sorted({x for x in parsed.ids if parsed.ids.count(x) > 1})
    return parsed


def test_muster_renders_every_component(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    r = c.get(url(app, "/muster"))
    assert r.status_code == 200 and "[" + "muster." not in r.text and "[ki." not in r.text
    for cls in ("schritte", "pruefpunkt", "ist-offen", "ist-frei", "ist-aktuell", "ist-fertig", "naechster", "knopf-haupt",
                "knopf-leise", "knopf-link", "knopf-gefahr", "marke-bereit", "marke-wartet", "marke-empfohlen", "marke-fehlt",
                "marke-fehler", "karte", "feld-fehler", "wahl-karte", 'type="password"', "notiz-hinweis", "notiz-vorsicht",
                "notiz-fehler", "notiz-erfolg", "<details", "verlauf", "leer", "fakten", "<table"):
        assert cls in r.text, cls
    check_page(r.text)
    assert runner.calls == []


def test_the_footer_links_the_pattern_page_in_small_type(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    html = c.get(url(app, "/einrichtung/ordner")).text
    assert f'<span class="fuss-klein"><a href="{url(app, "/muster")}">' in html


def test_the_session_prefix_reaches_links_forms_and_redirects(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    app.state.prefix = "/s/abc"
    from bam_app.web import pages
    assert pages.url(app, "/ki") == "/s/abc/ki" and url(app, "/ki") == "/s/abc/ki"
    html = app.state.jinja.from_string('<a href="{{ url(\'/ki\') }}">').render()
    assert html == '<a href="/s/abc/ki">'


@pytest.mark.parametrize("path", ["/einrichtung/ordner", "/einrichtung/ki", "/einrichtung/fertig", "/ki", "/muster"])
def test_every_page_has_one_emphasised_action_tokens_and_labels(tmp_path, path):
    app, c, token, runner = app_with_fakes(tmp_path)
    r = c.get(url(app, path))
    assert r.status_code == 200, r.text
    assert not re.search(r"\[(?:app|nav|ki|setup|flash|pill|muster|steps|done|start|error|frame|next|progress)\.[a-z0-9_.]+\]",
                         r.text), "a missing text"
    check_page(r.text)
    if path != "/muster":
        assert r.text.count("knopf-haupt") == 1, path
    assert 'class="kopf"' in r.text and 'class="band"' in r.text
