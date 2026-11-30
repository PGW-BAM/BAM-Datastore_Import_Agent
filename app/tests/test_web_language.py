"""The project language in the browser: the form asks once, the project pages follow, the global pages stay German."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import kit                                                                   # noqa: E402
from test_web_design import MISSING_TEXT, check_page                          # noqa: E402
from web_fakes import app_with_runs, no_real_children                         # noqa: E402,F401
from web_kit import url                                                       # noqa: E402

from bam_app.web import texts                                                 # noqa: E402

NEW = {"kurzname": "silver_nano", "titel": "Silber-Nanopartikel", "titel_en": "Silver nanoparticles", "fachbereich": "FB 0.0",
       "instanz": "https://openbis.example.org", "space": "test_space", "projektcode": "ag_nano", "inventar": ""}


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


@pytest.fixture
def site(root):
    kit.new_project(root)
    app, c, token, runs = app_with_runs(root)
    return app, c, token, runs, root


def _post(c, app, token, **fields):
    return c.post(url(app, "/neues-projekt"), data={"_csrf": token, **fields}, follow_redirects=False)


def test_the_form_offers_both_languages_german_first(site):
    app, c, token, runs, root = site
    html = c.get(url(app, "/neues-projekt")).text
    check_page(html)
    assert 'name="sprache"' in html and 'value="de" checked' in html and 'value="en"' in html
    assert "Sprache / Language" in html and '<html lang="de"' in html


def test_an_english_project_shows_english_pages(site):
    app, c, token, runs, root = site
    r = _post(c, app, token, sprache="en", **NEW)
    assert r.status_code == 303
    assert kit.Workspace(root).load("silver_nano")["cfg"]["language"] == "en"
    html = c.get(r.headers["location"]).text
    assert not MISSING_TEXT.search(html)
    check_page(html)
    assert '<html lang="en"' in html
    assert texts.TEXTS_EN["muster.cpA"].replace("\N{SOFT HYPHEN}", "") in html.replace("\N{SOFT HYPHEN}", "")
    assert texts.TEXTS["muster.cpA"].replace("\N{SOFT HYPHEN}", "") not in html.replace("\N{SOFT HYPHEN}", "")
    start = c.get(url(app, "/")).text            # the global pages stay German
    assert '<html lang="de"' in start and texts.TEXTS["start.heading"] in start


def test_a_project_without_a_choice_is_german(site):
    app, c, token, runs, root = site
    r = _post(c, app, token, **NEW)
    assert r.status_code == 303 and kit.Workspace(root).load("silver_nano")["cfg"]["language"] == "de"
    assert '<html lang="de"' in c.get(r.headers["location"]).text


def test_an_unknown_language_is_refused(site):
    app, c, token, runs, root = site
    _post(c, app, token, sprache="fr", **NEW)
    assert "silver_nano" not in kit.Workspace(root).project_names()
