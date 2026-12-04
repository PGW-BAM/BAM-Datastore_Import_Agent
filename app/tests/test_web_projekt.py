"""The start page, a new project, the project page with every stop of a run, the review page in its frame (/r/<token>)
and the live notices. The page logic runs against a FakeRuns (web_fakes.py); one test at the end walks through a real
worker in replay mode, by HTTP requests only."""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import kit                                                                   # noqa: E402
from test_web_design import MISSING_TEXT, check_page                          # noqa: E402
from web_fakes import FakeRuns, Recorder, app_with_runs, no_real_children, stop  # noqa: E402,F401
from web_kit import url                                                       # noqa: E402

from bam_app.state import State                                              # noqa: E402
from bam_app.web import security                                             # noqa: E402

TOKEN = "MARKER-OPENBIS-TOKEN-4711"
PASSWORD = "MARKER-PASSWORD-0815"
USER = "marker-user-4242"
EVIL = '<script>alert(1)</script>"><img src=x onerror=alert(2)>'


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


@pytest.fixture
def site(root):
    """A work folder with the finished project synthese and the new project neu; an app with a FakeRuns."""
    kit.new_project(root)
    app, c, token, runs = app_with_runs(root)
    return app, c, token, runs, root


def post(c, app, csrf, path, **fields):
    return c.post(url(app, path), data={"_csrf": csrf, **fields}, follow_redirects=False)


def page(c, app, name=kit.NEW) -> str:
    r = c.get(url(app, f"/projekt/{name}"))
    assert r.status_code == 200, r.text
    assert not MISSING_TEXT.search(r.text), MISSING_TEXT.search(r.text)
    check_page(r.text)
    return r.text


def emphasised(html: str) -> int:
    return html.count("knopf-haupt") + html.count("knopf-achtung")


def hidden(html: str, name: str) -> str:
    found = re.search(rf'<input type="hidden" name="{name}" value="([^"]*)"', html)
    return found.group(1) if found else ""


# --- start page -------------------------------------------------------------------------------------------------------

def test_the_start_page_lists_the_projects_with_where_they_stand(site):
    app, c, token, runs, root = site
    html = c.get(url(app, "/")).text
    check_page(html)
    assert 'id="projekt-neu"' in html and 'id="projekt-synthese"' in html
    assert "Synthese von Silber-Nanopartikeln" in html and "Noch nicht begonnen" in html     # the new one has no state yet
    assert f'href="{url(app, "/projekt/neu")}"' in html and f'href="{url(app, "/neues-projekt")}"' in html
    assert emphasised(html) == 1 and not MISSING_TEXT.search(html)


def test_the_start_page_shows_a_running_run_a_foreign_lock_and_an_open_checkpoint(site):
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    pdir = root / "projects" / "synthese"
    (pdir / ".lock").write_text(json.dumps({"user": "berta", "since": "2026-11-26T09:15:00", "host": "x", "pid": 1}),
                                encoding="utf-8")
    html = c.get(url(app, "/")).text
    card_neu = html[html.index('id="projekt-neu"'):]
    card_neu = card_neu[:card_neu.index("</article>")]
    assert "läuft gerade" in card_neu
    card = html[html.index('id="projekt-synthese"'):]
    assert "gesperrt von berta seit 2026-11-26 09:15:00" in card[:card.index("</article>")]


def test_an_open_checkpoint_is_a_pill_on_the_start_page_and_open_in_the_step_bar(site):
    app, c, token, runs, root = site
    pdir = root / "projects" / kit.NEW
    s = State.new(pdir)
    s.step_done(1)
    s.data["shown"] = {"_dir": str(pdir.resolve()), "A": {"prd.md": None}}
    s.save()
    html = c.get(url(app, "/")).text
    card = html[html.index('id="projekt-neu"'):]
    assert "Prüfpunkt A offen" in card[:card.index("</article>")]
    project = page(c, app)
    assert 'class="schritt pruefpunkt ist-offen"' in project and 'class="schritt ist-fertig"' in project
    assert "Schritt 2 von 8" in project


def test_the_empty_start_page_has_one_way_new_project(tmp_path):
    (tmp_path / "projects").mkdir()
    app, c, token, runs = app_with_runs(tmp_path)
    html = c.get(url(app, "/")).text
    assert "Noch keine Projekte" in html and emphasised(html) == 1
    assert re.search(rf'<a class="knopf knopf-haupt" href="{re.escape(url(app, "/neues-projekt"))}">Neues Projekt</a>', html)


def test_problems_of_profiles_appear_as_a_quiet_notice(site):
    app, c, token, runs, root = site
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "kaputt.yaml").write_text("division: [x\n", encoding="utf-8")
    html = c.get(url(app, "/")).text
    assert "Hinweise zu den Profilen und Einstellungen" in html and "kaputt.yaml" in html and "notiz-hinweis" in html


# --- a new project ----------------------------------------------------------------------------------------------------

NEW = {"kurzname": "silber_nano", "titel": "Silber-Nanopartikel", "titel_en": "Silver nanoparticles", "fachbereich": "FB 0.0",
       "instanz": "https://openbis.example.org", "space": "test_space", "projektcode": "ag_nano",
       "inventar": "/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN\n\n /X/Y \n"}


def test_the_new_project_form_works_as_a_real_browser_sends_it(site):
    """Chromium: Origin "null" (no-referrer), Sec-Fetch-Site same-origin, mode navigate. The test client sends none of it."""
    import web_kit
    app, c, token, runs, root = site
    r = c.post(url(app, "/neues-projekt"), data={"_csrf": token, **NEW}, headers=web_kit.browser_form_headers(app),
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/projekt/silber_nano")
    r = c.post(url(app, "/neues-projekt"), data={"_csrf": token, **NEW}, follow_redirects=False,
               headers={**web_kit.browser_form_headers(app), "Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_a_new_project_is_created_and_the_project_page_follows(site):
    app, c, token, runs, root = site
    html = c.get(url(app, "/neues-projekt")).text
    check_page(html)
    assert emphasised(html) == 1 and 'pattern="[a-z][a-z0-9_]{1,40}"' in html and "feld-regel" in html
    r = post(c, app, token, "/neues-projekt", **NEW)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/projekt/silber_nano")
    cfg = kit.Workspace(root).load("silber_nano")["cfg"]
    assert cfg["space"] == "TEST_SPACE" and cfg["inventory_projects"] == ["/BAM_EQUIPMENT/TEST_EQUIPMENT_OPEN", "/X/Y"]
    html = c.get(r.headers["location"]).text
    assert "Das Projekt ist angelegt" in html and "Silber-Nanopartikel" in html and 'class="kopf-titel">Silber-Nanopartikel' in html
    assert 'class="kopf-fach">FB 0.0' in html


@pytest.mark.parametrize("change, field, sentence", [
    ({"kurzname": "Silber Nano"}, "kurzname", "passt nicht zur Regel"),
    ({"kurzname": "con"}, "kurzname", "reservierten"),
    ({"kurzname": "synthese"}, "kurzname", "gibt es schon"),
    ({"titel": ""}, "titel", "Bitte ausfüllen."),
    ({"space": "   "}, "space", "Bitte ausfüllen."),
])
def test_a_refused_project_shows_the_error_at_its_field_and_keeps_the_values(site, change, field, sentence):
    app, c, token, runs, root = site
    before = kit.Workspace(root).project_names()
    r = post(c, app, token, "/neues-projekt", **{**NEW, **change})
    assert r.status_code == 303 and r.headers["location"] == url(app, "/neues-projekt")
    html = c.get(r.headers["location"]).text
    check_page(html)
    assert f'id="feld-{field}-fehler"' in html and sentence in html
    assert 'value="Silver nanoparticles"' in html and "Das Projekt wurde nicht angelegt." in html
    assert kit.Workspace(root).project_names() == before


def test_the_divisions_and_instances_of_the_profiles_are_offered(site):
    app, c, token, runs, root = site
    (root / "profiles").mkdir(exist_ok=True)
    (root / "profiles" / "fb72.yaml").write_text(
        "division: FB 7.2\ninstances:\n  haupt: {url: 'https://main.example.org', role: user}\n", encoding="utf-8")
    html = c.get(url(app, "/neues-projekt")).text
    check_page(html)
    assert '<option value="FB 7.2">' in html and '<option value="https://main.example.org">FB 7.2 · haupt</option>' in html
    r = post(c, app, token, "/neues-projekt", **{**NEW, "instanz": "", "instanz_wahl": "https://main.example.org"})
    assert r.headers["location"] == url(app, "/projekt/silber_nano")
    assert kit.Workspace(root).load("silber_nano")["cfg"]["instance"] == "https://main.example.org"


# --- names from the address ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["gibt_es_nicht", "%2E%2E", "..%2Fsynthese", "neu%00", "NEU", ".work", "-x"])
def test_a_name_the_work_folder_does_not_have_is_404_for_every_route(site, name):
    app, c, token, runs, root = site
    for path in ("", "/ereignisse"):
        assert c.get(url(app, f"/projekt/{name}{path}")).status_code == 404, path
    for path in ("/weiter", "/antwort", "/abbrechen", "/groesse"):
        assert post(c, app, token, f"/projekt/{name}{path}").status_code == 404, path
    assert runs.started == [] and runs.cancelled == [] and runs.answers == []


# --- no run, or the last one ended -----------------------------------------------------------------------------------

def test_without_a_run_the_one_action_is_go_on_and_it_starts_the_worker(site):
    app, c, token, runs, root = site
    html = page(c, app)
    assert emphasised(html) == 1 and "Weiterarbeiten" in html and 'name="anbieter"' in html
    assert html.count('<section class="naechster') == 1 and 'href="' + url(app, "/") + '"' in html
    assert c.get(url(app, "/projekt/neu/weiter")).status_code == 405                # never by GET
    r = post(c, app, token, "/projekt/neu/weiter")
    assert r.status_code == 303 and r.headers["location"] == url(app, "/projekt/neu") + "#naechster"
    assert runs.started == [("neu", None)]
    post(c, app, token, "/projekt/neu/weiter", anbieter="api_openai")
    assert runs.started[-1] == ("neu", "api_openai")
    r = post(c, app, token, "/projekt/neu/weiter", anbieter="--evil")
    assert runs.started[-1] == ("neu", "api_openai") and "kennt die App nicht" in c.get(r.headers["location"]).text
    runs.start_error = "Der Fachbereich lässt den KI-Anbieter nicht zu."
    r = post(c, app, token, "/projekt/neu/weiter")
    assert "lässt den KI-Anbieter nicht zu" in c.get(r.headers["location"]).text


@pytest.mark.parametrize("code, title, extra", [
    (0, "Fertig", "Weiterarbeiten"), (1, "Es ist ein Problem aufgetreten", "Erneut versuchen"),
    (3, "Das Projekt wird gerade bearbeitet", "später"), (130, "Abgebrochen", "Weiterarbeiten"),
    (70, "Unerwarteter Fehler der App", "Bitte melden Sie den Fehler"),
])
def test_the_end_of_the_last_run_is_told_by_its_code(site, code, title, extra):
    app, c, token, runs, root = site
    runs.ended(kit.NEW, code=code, text="Der Satz des Laufs.")
    html = page(c, app)
    assert title in html and extra in html and "Der Satz des Laufs." in html and emphasised(html) == 1


def test_waiting_for_the_team_shows_the_follow_up_to_copy(site):
    app, c, token, runs, root = site
    runs.ended(kit.NEW, code=2, text="Es fehlt noch etwas.\nNachfrage zum Kopieren ins Issue: Bitte X nachliefern.",
               stop=stop("admin", 4, text="Es fehlt noch etwas.", data={"followup": "Bitte X nachliefern."}))
    html = page(c, app)
    assert "Jetzt ist das Data-Store-Team am Zug" in html and 'class="kopierblock-text" id="nachfrage"' in html
    assert html.count("Bitte X nachliefern.") == 1 and 'data-kopieren="nachfrage"' in html


def test_code_2_without_a_follow_up_is_a_problem_not_the_teams_turn(site):
    """Exit code 2 also means "this run could not start" (AI provider not ready, not allowed, unknown): that is a
    problem for the person to fix, never "now it is the Data Store team's turn"."""
    app, c, token, runs, root = site
    runs.ended(kit.NEW, code=2, text="Der KI-Anbieter claude_cli ist nicht bereit: nicht angemeldet.")
    html = page(c, app)
    assert "Es ist ein Problem aufgetreten" in html and "Data-Store-Team am Zug" not in html
    assert "Sobald das Team geliefert hat" not in html and "nicht angemeldet" in html


# --- running ------------------------------------------------------------------------------------------------------------

def lauf(root, number, task, started, **extra):
    folder = root / "projects" / kit.NEW / ".work" / f"{number:03d}-{task}"
    folder.mkdir(parents=True)
    (folder / "lauf.json").write_text(json.dumps({"task": task, "started": started, **extra}), encoding="utf-8")
    return folder


def test_while_the_run_works_the_page_shows_task_part_tier_events_and_offers_to_cancel(site):
    app, c, token, runs, root = site
    now = time.time()
    runs.working(kit.NEW, events=tuple(f"Ereignis {i}" for i in range(20)), started=now - 75)
    lauf(root, 1, "prd", "2020-01-01T00:00:00", part="", tier="mittel")
    lauf(root, 2, "struktur", time.strftime("%Y-%m-%dT%H:%M:%S"), part="Teil 2 von 4", tier="schwer")
    html = page(c, app)
    assert "Struktur entwerfen, Teil 2 von 4" in html and "Stufe schwer" in html
    assert "Ereignis 19" in html and "Ereignis 11" not in html                       # the latest only
    assert '<noscript><meta http-equiv="refresh" content="5"></noscript>' in html and emphasised(html) == 0
    assert 'data-seit="7' in html                                                     # 75 s and a little
    stamp = hidden(html, "lauf")
    assert stamp == f"{runs.view(kit.NEW).started:.6f}"
    r = post(c, app, token, "/projekt/neu/abbrechen", lauf=stamp)                     # asks once
    html = c.get(r.headers["location"]).text
    assert runs.cancelled == [] and "wirklich abbrechen" in html and "Ja, abbrechen" in html and hidden(html, "lauf") == stamp
    post(c, app, token, "/projekt/neu/abbrechen", bestaetigt="ja", lauf=stamp)
    assert runs.cancelled == ["neu"]


def test_an_old_tab_cannot_cancel_the_run_that_works_now(site):
    app, c, token, runs, root = site
    runs.working(kit.NEW, started=1000.0)
    old = hidden(page(c, app), "lauf")
    runs.working(kit.NEW, started=2000.0)                                            # another run started since
    for fields in ({"lauf": old, "bestaetigt": "ja"}, {"lauf": old}, {"bestaetigt": "ja"}, {"lauf": "", "bestaetigt": "ja"}):
        r = post(c, app, token, "/projekt/neu/abbrechen", **fields)
        assert "früheren Stand" in c.get(r.headers["location"]).text, fields
    assert runs.cancelled == []


def test_after_cancel_go_on_is_offered_only_once_the_run_has_ended(site):
    app, c, token, runs, root = site
    path = embedded(root)
    started = time.time() - 5
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=str(path), data={"shown": {}}), started=started)
    post(c, app, token, "/projekt/neu/abbrechen", bestaetigt="ja", lauf=f"{started:.6f}")
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=str(path), data={"shown": {}}), started=started)
    html = page(c, app)                                   # still open while it ends: no answer form, no frame
    assert "Der Lauf wird beendet" in html and "Weiterarbeiten" not in html and 'id="pruefseite"' not in html
    assert 'name="seq"' not in html and "Abbrechen</button>" not in html
    runs.ended(kit.NEW, code=130, text="Abgebrochen. Der Stand des Projekts ist gespeichert.", started=started)
    html = page(c, app)
    assert "Abgebrochen" in html and "Weiterarbeiten" in html and "Der Lauf wird beendet" not in html
    runs.start_error = "Der vorige Lauf wird noch beendet. Bitte gleich noch einmal versuchen."
    r = post(c, app, token, "/projekt/neu/weiter")
    assert "Der vorige Lauf wird noch beendet." in c.get(r.headers["location"]).text


@pytest.mark.parametrize("content", ["kein json", "[1, 2]", '{"task": 5, "started": "gestern"}', None])
def test_a_lauf_json_that_cannot_be_used_just_says_working(site, content):
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    folder = root / "projects" / kit.NEW / ".work" / "001-prd"
    folder.mkdir(parents=True)
    if content is None:
        (folder / "lauf.json").mkdir()                                                # not a file at all
    else:
        (folder / "lauf.json").write_text(content, encoding="utf-8")
    assert "verlauf-text\">arbeitet<" in page(c, app)


def test_a_lauf_json_behind_a_link_is_not_read(site, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows junctions")
    import _winapi
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    outside = tmp_path / "draussen" / "001-struktur"
    outside.mkdir(parents=True)
    (outside / "lauf.json").write_text(json.dumps({"task": "struktur"}), encoding="utf-8")
    (root / "projects" / kit.NEW / ".work").mkdir()
    _winapi.CreateJunction(str(outside), str(root / "projects" / kit.NEW / ".work" / "001-struktur"))
    assert "Struktur entwerfen" not in page(c, app)


# --- the stops ------------------------------------------------------------------------------------------------------------

def test_the_consent_and_the_unlock_question_are_answered_with_their_id_and_seq(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, confirm={"id": "consent", "text": "Diese Angaben gehen an den Anbieter.\nEinverstanden? (ja/nein)"}, seq=3)
    html = page(c, app)
    assert "<p>Diese Angaben gehen an den Anbieter.</p>" in html and "Einverstanden" in html and "Nicht jetzt" in html
    assert hidden(html, "seq") == "3" and hidden(html, "id") == "consent" and emphasised(html) == 1
    post(c, app, token, "/projekt/neu/antwort", seq="3", id="consent", entscheidung="ja")
    assert runs.answers == [("neu", {"ok": True, "id": "consent"}, 3)]
    runs.waiting(kit.NEW, confirm={"id": "unlock", "text": "Gesperrt von anna seit gestern."}, seq=4)
    html = page(c, app)
    assert "Sperre aufheben" in html and "Gesperrt von anna seit gestern." in html
    post(c, app, token, "/projekt/neu/antwort", seq="4", id="unlock", entscheidung="nein")
    assert runs.answers[-1] == ("neu", {"ok": False, "id": "unlock"}, 4)


def test_questions_become_one_form_with_suggestions(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("fragen", 2, text="Runde 1", data={"fragen": [
        {"id": "ablauf", "frage": "Beschreiben Sie Ihren Ablauf."},
        {"id": "waage", "frage": "Welche Waage?", "vorschlag": "Analysenwaage"},
        "kaputt", {"frage": "ohne id"}]}))
    html = page(c, app)
    assert 'name="antwort-0"' in html and 'name="antwort-1"' in html and 'name="antwort-2"' not in html
    assert 'placeholder="Analysenwaage"' in html and 'data-vorschlag="vorschlag-1"' in html and "Übernehmen (Tab)" in html
    assert ">Vorschlag" not in html and 'tabindex="-1"' in html
    assert emphasised(html) == 1 and "Antworten senden" in html and hidden(html, "seq") == "2"
    post(c, app, token, "/projekt/neu/antwort", seq="2", **{"antwort-0": "Wir wiegen.", "antwort-1": "", "antwort-9": "x"})
    assert runs.answers == [("neu", {"answers": {"ablauf": "Wir wiegen.", "waage": ""}}, 2)]
    # the second, quiet button sends the answers and ends the interview (first real start, 2026-11-27)
    assert 'name="ende" value="1"' in html and "Senden und Interview beenden" in html
    runs.waiting(kit.NEW, stop("fragen", 3, data={"fragen": [{"id": "ablauf", "frage": "Beschreiben Sie Ihren Ablauf."}]}))
    post(c, app, token, "/projekt/neu/antwort", seq="3", ende="1", **{"antwort-0": "Genug."})
    assert runs.answers[-1] == ("neu", {"answers": {"ablauf": "Genug."}, "ende": True}, 3)


def test_an_old_seq_shows_the_sentence_and_changes_nothing_and_the_typed_text_comes_back(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("fragen", 5, data={"fragen": [{"id": "a", "frage": "?"}]}))
    r = post(c, app, token, "/projekt/neu/antwort", seq="4", **{"antwort-0": "Mein Text"})
    html = c.get(r.headers["location"]).text
    assert runs.answers == [] and "früheren Stand" in html and ">Mein Text</textarea>" in html
    for bad in ("", "x", "-1", "9" * 30):
        post(c, app, token, "/projekt/neu/antwort", seq=bad, **{"antwort-0": "x"})
    assert runs.answers == []


def test_a_double_submit_is_harmless(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("freigabe", 7, gate="A", data={"shown": {}}))
    for _ in range(2):
        r = post(c, app, token, "/projekt/neu/antwort", seq="7", text="A freigegeben", freigeben="ja")
        assert r.status_code == 303
    assert runs.answers == [("neu", {"text": "A freigegeben"}, 7)]
    assert "keine Antwort erwartet" in c.get(r.headers["location"]).text


def test_a_refused_answer_of_the_worker_is_an_error_above_the_same_form(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("senden", 3, error="Das ist kein Link auf ein Issue.",
                               data={"issue": "## Summary", "mail": "Hallo", "url": "https://github.com/x/issues/new"}))
    html = page(c, app)
    assert html.index("Das ist kein Link auf ein Issue.") < html.index('name="link"')
    assert "notiz-fehler" in html


def test_the_choice_of_an_earlier_project_derives_the_mode_like_the_console(site):
    app, c, token, runs, root = site
    precedents = [{"project": "synthese", "title": "Synthese", "name_de": "Prozesslinie", "summary_de": "fünf Schritte"},
                  {"project": "zweit", "title": "Zweit", "name_de": "Flach"}]
    for fields, expected in (({"wahl": "0", "notiz": ""}, {"pick": "synthese", "mode": "adopt", "note": ""}),
                             ({"wahl": "1", "notiz": "ohne DLS"}, {"pick": "zweit", "mode": "adapt", "note": "ohne DLS"}),
                             ({"wahl": "neu", "notiz": "anders"}, {"pick": None, "mode": "new", "note": "anders"}),
                             ({"notiz": ""}, {"pick": None, "mode": "new", "note": ""}),
                             ({"wahl": "7", "notiz": ""}, {"pick": None, "mode": "new", "note": ""})):
        runs.waiting(kit.NEW, stop("vorprojekt", 6, data={"precedents": precedents}))
        html = page(c, app)
        assert 'id="wahl-vor-0"' in html and 'id="wahl-vor-neu"' in html and "Neu entwerfen" in html and emphasised(html) == 1
        assert "checked" not in html[html.index('id="wahl-vor-0"') - 200:html.index("Neu entwerfen")]   # nothing chosen yet
        post(c, app, token, "/projekt/neu/antwort", seq="6", **fields)
        assert runs.answers[-1] == ("neu", expected, 6), fields


def test_sending_shows_blocks_to_copy_a_new_tab_link_and_takes_the_link(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("senden", 8, data={"issue": "## Summary\nNeu", "mail": "Hallo Team", "url": "https://github.com/BAMresearch/bam-masterdata/issues/new"}))
    html = page(c, app)
    assert 'id="issue-text"' in html and 'id="mail-text"' in html and 'data-kopieren="issue-text"' in html
    assert ('href="https://github.com/BAMresearch/bam-masterdata/issues/new" target="_blank" rel="noopener noreferrer"' in html)
    assert emphasised(html) == 1 and "Link speichern" in html
    post(c, app, token, "/projekt/neu/antwort", seq="8", link=" https://github.com/BAMresearch/bam-masterdata/issues/42 ")
    assert runs.answers == [("neu", {"link": "https://github.com/BAMresearch/bam-masterdata/issues/42"}, 8)]
    assert "Ohne Issue weiter (Vorführung)" in html and "nicht gesendet" in html
    runs.waiting(kit.NEW, stop("senden", 9, data={"issue": "i", "mail": "m", "url": "https://github.com/BAMresearch/bam-masterdata/issues/new"}))
    post(c, app, token, "/projekt/neu/antwort", seq="9", ohne_issue="ja", link="egal")
    assert runs.answers[-1] == ("neu", {"ohne_issue": True}, 9)


@pytest.mark.parametrize("address", ["javascript:alert(1)", "http://x", "https://a b", "/projekt/neu"])
def test_an_issue_address_that_is_not_https_gets_no_link(site, address):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("senden", 8, data={"issue": "i", "mail": "m", "url": address}))
    assert "Neues Issue öffnen" not in page(c, app)


def test_the_openbis_sign_in_has_two_ways_and_the_secret_only_reaches_the_answer(site, caplog):
    app, c, token, runs, root = site
    recorder = Recorder(c)
    runs.waiting(kit.NEW, stop("openbis", 9, text="Bitte anmelden.", data={"instance": "https://openbis.example.org", "action": "lesen"}))
    html = page(c, app)
    assert "https://openbis.example.org" in html and 'id="weg-token"' in html and 'id="weg-passwort"' in html
    assert 'type="password" id="feld-token"' in html and "nicht gespeichert" in html and emphasised(html) == 1
    post(c, app, token, "/projekt/neu/antwort", seq="9", weg="token", token=TOKEN, benutzer=USER, passwort=PASSWORD)
    assert runs.answers[-1] == ("neu", {"token": TOKEN}, 9)
    runs.waiting(kit.NEW, stop("openbis", 10, data={"instance": "https://x"}))
    post(c, app, token, "/projekt/neu/antwort", seq="10", weg="passwort", token="", benutzer=USER, passwort=PASSWORD)
    assert runs.answers[-1] == ("neu", {"user": USER, "password": PASSWORD}, 10)
    # refused, stale, and refused by the worker: the secret is never echoed
    runs.waiting(kit.NEW, stop("openbis", 11, data={"instance": "https://x"}))
    r = post(c, app, token, "/projekt/neu/antwort", seq="10", weg="token", token=TOKEN)
    c.get(r.headers["location"])
    runs.refusal = "Die Anmeldung ging nicht."
    r = post(c, app, token, "/projekt/neu/antwort", seq="11", weg="passwort", benutzer=USER, passwort=PASSWORD)
    c.get(r.headers["location"])
    runs.waiting(kit.NEW, stop("openbis", 12, error="Anmeldung abgelehnt: ***", data={"instance": "https://x"}))
    page(c, app)
    everything = recorder.everything()
    for secret in (TOKEN, PASSWORD):
        assert secret not in everything and secret not in caplog.text
        assert secret not in repr(app.state.flash._notes)
    assert USER not in repr(app.state.flash._notes)


def test_the_confirmation_to_create_carries_the_plan_and_is_the_one_warning_button(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("openbis", 13, text="Anlegen auf https://x im Space S: 12 Objekte.\nWirklich anlegen?",
                               data={"instance": "https://x", "confirm": True, "plan": "plan-abc"}))
    html = page(c, app)
    assert "12 Objekte." in html and "knopf-achtung" in html and "Ja, jetzt anlegen" in html and emphasised(html) == 1
    assert hidden(html, "plan") == "plan-abc" and "knopf-haupt" not in html
    post(c, app, token, "/projekt/neu/antwort", seq="13", plan="plan-abc", entscheidung="ja")
    assert runs.answers[-1] == ("neu", {"confirm": True, "plan": "plan-abc"}, 13)
    runs.waiting(kit.NEW, stop("openbis", 14, data={"instance": "https://x", "confirm": True, "plan": "plan-abc"}))
    post(c, app, token, "/projekt/neu/antwort", seq="14", plan="plan-abc", entscheidung="nein")
    assert runs.answers[-1] == ("neu", {"confirm": False}, 14)


def test_everything_from_a_stop_a_say_or_an_event_is_escaped(site):
    app, c, token, runs, root = site
    data = {"fragen": [{"id": EVIL, "frage": EVIL, "vorschlag": EVIL}], "precedents": [{"project": EVIL, "title": EVIL}],
            "issue": EVIL, "mail": EVIL, "url": EVIL, "instance": EVIL, "plan": EVIL, "followup": EVIL}
    views = [lambda k: runs.waiting(kit.NEW, stop(k, 1, text=EVIL, error=EVIL, gate=EVIL, data=data), says=(EVIL,))
             for k in ("fragen", "vorprojekt", "senden", "openbis", "freigabe")]
    views.append(lambda k: runs.waiting(kit.NEW, confirm={"id": EVIL, "text": EVIL}))
    views.append(lambda k: runs.working(kit.NEW, events=(EVIL,), says=(EVIL,)))
    views.append(lambda k: runs.ended(kit.NEW, code=2, text=EVIL, stop=stop("admin", 2, text=EVIL, data=data)))
    views.append(lambda k: runs.ended(kit.NEW, code=70, text=EVIL))
    for make in views:
        make(None)
        html = page(c, app)
        assert "<script>alert" not in html and "<img src=x" not in html and "&lt;script&gt;" in html


# --- the review page in its frame --------------------------------------------------------------------------------------

REVIEW = "<!doctype html><title>Prüfseite A</title><p>Der Inhalt der Prüfseite</p>"


def embedded(root, text=REVIEW, name="prd.html") -> Path:
    folder = root / "projects" / kit.NEW / "review" / "embedded"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def frame_src(html: str) -> str:
    found = re.search(r'<iframe id="pruefseite" class="pruefseite" sandbox="allow-scripts" title="Prüfseite" src="([^"]*)"', html)
    return found.group(1) if found else ""


def test_the_frame_shows_the_open_review_page_under_r_never_under_the_prefix(site):
    app, c, token, runs, root = site
    path = embedded(root)
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=str(path), page=str(path.parent.parent / "prd.html"),
                               data={"shown": {}}))
    html = page(c, app)
    src = frame_src(html)
    assert src.startswith("/r/") and app.state.prefix not in src and "allow-same-origin" not in html
    assert "/static/pruefseite.js" in html and "Links in der Prüfseite öffnen sich nicht" in html
    assert "A freigegeben" in html and emphasised(html) == 1 and 'id="feld-antwort-text"' in html
    assert html.count(src) == 1                                       # the token appears nowhere but in the src
    for _ in range(2):                                                # a reload of the frame works
        r = c.get(src)
        assert r.status_code == 200 and "Der Inhalt der Prüfseite" in r.text
        assert r.headers["content-security-policy"] == security.SANDBOX_CSP and r.headers["x-frame-options"] == "SAMEORIGIN"
        assert r.headers["cache-control"] == "no-store" and app.state.prefix not in r.text
    assert frame_src(page(c, app)) == src                             # the page again: the same token
    post(c, app, token, "/projekt/neu/antwort", seq="4", text="A freigegeben", freigeben="ja")
    assert c.get(src).status_code == 404                              # answered: gone


@pytest.mark.parametrize("text, ticked, sent, refusal", [
    ("A freigegeben", "", None, "setzen Sie bitte das Häkchen „Ich gebe Prüfpunkt A frei“"),   # approval without the tick
    ("Bitte Abschnitt 3 ändern", "ja", None, "Ihr Text enthält Änderungswünsche"),         # tick with a change request
    ("A freigegeben", "ja", "A freigegeben", ""),                                          # approval with the tick
    ("", "ja", "A freigegeben", ""),                                                       # tick, empty field
    ("Bitte Abschnitt 3 ändern", "", "Bitte Abschnitt 3 ändern", ""),                      # a change request as before
    ("  a FREIGEGEBEN. ", "", None, "Häkchen"),                                            # what the core counts as one
    ("B freigegeben", "ja", None, "Änderungswünsche"),                                     # another checkpoint's words
    ("D gesendet: https://x/1\nA freigegeben", "ja", "A freigegeben", ""),                 # the sending line of an older page
    ("D gesendet", "ja", "A freigegeben", ""),                                             # is no change request: no loop
    ("D gesendet", "", None, "Häkchen"),
    ("", "", None, "Häkchen"),                                                             # nothing at all: say what is missing
])
def test_an_approval_needs_the_tick_of_the_page_itself(site, text, ticked, sent, refusal):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", data={"shown": {}}))
    html = page(c, app)
    box = re.search(r'<input type="checkbox" id="feld-freigeben" name="freigeben" value="ja"[^>]*>', html).group(0)
    assert "checked" not in box and 'for="feld-freigeben">Ich gebe Prüfpunkt A frei<' in html
    r = post(c, app, token, "/projekt/neu/antwort", seq="4", text=text, **({"freigeben": ticked} if ticked else {}))
    html = c.get(r.headers["location"]).text
    if sent is None:
        assert runs.answers == [] and refusal in html
        assert f">{text}</textarea>" in html                          # the text stays in the field
        assert "checked" not in re.search(r'<input type="checkbox" id="feld-freigeben"[^>]*>', html).group(0)
    else:
        assert runs.answers == [("neu", {"text": sent}, 4)]


def test_a_message_of_the_frame_never_writes_the_answer_field():
    js = (Path(__file__).resolve().parents[1] / "bam_app" / "web" / "static" / "pruefseite.js").read_text(encoding="utf-8")
    branch = js[js.index('data.type === "answer"'):]
    assert "field.value" not in branch and ".value =" not in branch            # it only fills the proposal block
    handler = js[js.index('take.addEventListener("click"'):js.index('window.addEventListener("message"')]
    assert "field.value = proposal" in handler and "data-ersetzen" in handler   # the person's press, asking once first


def test_a_token_ends_with_the_run_and_after_fifteen_minutes(site):
    app, c, token, runs, root = site
    path = embedded(root)
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=str(path), data={"shown": {}}))
    src = frame_src(page(c, app))
    runs.ended(kit.NEW, code=130, text="Abgebrochen.", stop=stop("freigabe", 4, gate="A", embedded_page=str(path)))
    assert c.get(src).status_code == 404
    runs.waiting(kit.NEW, stop("freigabe", 5, gate="A", embedded_page=str(path), data={"shown": {}}))
    src = frame_src(page(c, app))
    assert c.get(src).status_code == 200
    app.state.config.clock.now += 15 * 60
    assert c.get(src).status_code == 404


def test_at_most_twenty_review_pages_are_kept(site):
    from bam_app.web import review_docs
    store = review_docs.Store(lambda: 0.0)
    tokens = [store.put(f"p{i}", 1, "x") for i in range(25)]
    assert len(store) == 20 and store.get(tokens[0]) is None and store.get(tokens[-1]) is not None
    assert store.put("p24", 1, "x") == tokens[-1]


@pytest.mark.parametrize("case", ["missing", "outside", "no_stop", "other_kind", "too_big", "relative_escape", "not_html"])
def test_only_the_open_stops_file_from_the_expected_folder_is_ever_framed(site, tmp_path, case):
    app, c, token, runs, root = site
    path = embedded(root)
    given = str(path)
    if case == "missing":
        given = str(path.with_name("trockenlauf.html"))
    elif case == "outside":
        other = tmp_path / "fremd.html"
        other.write_text("fremd", encoding="utf-8")
        given = str(other)
    elif case == "too_big":
        path.write_text("x" * (5 * 1024 * 1024 + 1), encoding="utf-8")
    elif case == "relative_escape":
        given = str(path.parent / ".." / ".." / ".." / "synthese" / "review" / "embedded" / "prd.html")
        embedded(root.parent / "ws" if False else root, name="prd.html")
    elif case == "not_html":
        other = path.with_name("status.json")
        other.write_text("{}", encoding="utf-8")
        given = str(other)
    if case == "no_stop":
        runs.working(kit.NEW)
    elif case == "other_kind":
        runs.waiting(kit.NEW, stop("senden", 4, embedded_page=given, data={"issue": "", "mail": "", "url": ""}))
    else:
        runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=given, data={"shown": {}}))
    html = page(c, app)
    assert frame_src(html) == "" and "/r/" not in html
    assert len(app.state.review_docs) == 0


@pytest.mark.parametrize("planted", ["review", "embedded", "file"])
def test_a_link_on_the_way_to_the_review_page_is_never_followed(site, tmp_path, planted):
    if os.name != "nt":
        pytest.skip("Windows junctions")
    import _winapi
    app, c, token, runs, root = site
    outside = tmp_path / "draussen"
    (outside / "embedded").mkdir(parents=True)
    (outside / "embedded" / "prd.html").write_text(REVIEW, encoding="utf-8")
    (outside / "prd.html").write_text(REVIEW, encoding="utf-8")
    review = root / "projects" / kit.NEW / "review"
    if planted == "review":
        _winapi.CreateJunction(str(outside), str(review))
    elif planted == "embedded":
        review.mkdir()
        _winapi.CreateJunction(str(outside / "embedded"), str(review / "embedded"))
    else:
        (review / "embedded").mkdir(parents=True)
        try:
            os.symlink(outside / "prd.html", review / "embedded" / "prd.html")
        except OSError:
            pytest.skip("no right to create a symbolic link")
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", embedded_page=str(review / "embedded" / "prd.html"), data={"shown": {}}))
    html = page(c, app)
    assert frame_src(html) == "" and "lässt sich hier nicht anzeigen" in html


def test_without_script_the_answer_field_is_empty_and_says_what_to_type(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="B", data={"shown": {}}))
    html = page(c, app)
    assert "Nur für Änderungswünsche" in html and "(„B freigegeben“)" in html and '></textarea>' in html
    assert 'id="antwort-anzeige" hidden' in html


def test_the_frame_script_follows_the_rules():
    js = (Path(__file__).resolve().parents[1] / "bam_app" / "web" / "static" / "pruefseite.js").read_text(encoding="utf-8")
    assert "event.source !== frame.contentWindow" in js and 'event.origin !== "null"' in js and 'data.source !== "bam-review"' in js
    assert "(erscheint, sobald alle Teile beantwortet sind)" in js and "50000" in js and "20000" in js and "200" in js
    assert ".postMessage(" not in js and ".submit(" not in js and "innerHTML" not in js
    assert not re.search(r"\.focus\(|scrollIntoView|scrollTo|scrollBy|scrollTop", js)      # the arrival moves nothing
    css = (Path(__file__).resolve().parents[1] / "bam_app" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    bar = css[css.index(".neues-leiste{"):].split("}", 1)[0]
    assert "position:fixed" in bar                       # "Es gibt Neues" never pushes the answer form down


# --- the size class -----------------------------------------------------------------------------------------------------

def sized(root, cls="mittel"):
    pdir = root / "projects" / kit.NEW
    s = State.new(pdir)
    s.data["size"] = {"class": cls, "measured": cls, "steps": 9, "values": 30, "new_objects": "ja", "set_by": "app"}
    s.save()


def test_the_size_is_shown_and_moved_by_one_class_with_a_reason(site):
    app, c, token, runs, root = site
    sized(root)
    html = page(c, app)
    assert "Projektgröße: mittel (gezählt: mittel)" in html and "Größe anpassen" in html
    assert hidden(html, "stand") == "mittel/mittel"
    r = post(c, app, token, "/projekt/neu/groesse", richtung="groesser", grund="", stand="mittel/mittel")
    html = c.get(r.headers["location"]).text
    assert "Bitte geben Sie eine Begründung an." in html and State.load(root / "projects" / kit.NEW).data["size"]["class"] == "mittel"
    r = post(c, app, token, "/projekt/neu/groesse", richtung="groesser", grund="Viele Zwischenprodukte.", stand="mittel/mittel")
    html = c.get(r.headers["location"]).text
    s = State.load(root / "projects" / kit.NEW)
    assert s.data["size"]["class"] == "groß" and s.data["deviations"][-1]["reason"] == "Viele Zwischenprodukte."
    assert "Die Projektgröße ist geändert." in html and "Projektgröße: groß" in html and hidden(html, "stand") == "groß/mittel"
    r = post(c, app, token, "/projekt/neu/groesse", richtung="kleiner", grund="aus einem alten Fenster", stand="mittel/mittel")
    assert "früheren Stand" in c.get(r.headers["location"]).text                  # an old tab moves nothing
    assert State.load(root / "projects" / kit.NEW).data["size"]["class"] == "groß"
    r = post(c, app, token, "/projekt/neu/groesse", richtung="groesser", grund="Noch größer.", stand="groß/mittel")
    html = c.get(r.headers["location"]).text
    assert "die größte Größe" in html and "Die Projektgröße wurde nicht geändert." in html
    assert len(State.load(root / "projects" / kit.NEW).data["deviations"]) == 1


def test_the_size_is_not_moved_while_a_run_works_or_the_project_is_locked(site):
    app, c, token, runs, root = site
    sized(root)
    runs.working(kit.NEW)
    r = post(c, app, token, "/projekt/neu/groesse", richtung="kleiner", grund="x")
    assert "Solange die App am Projekt arbeitet" in c.get(r.headers["location"]).text
    runs.ended(kit.NEW)
    (root / "projects" / kit.NEW / ".lock").write_text("{}", encoding="utf-8")
    r = post(c, app, token, "/projekt/neu/groesse", richtung="kleiner", grund="x", stand="mittel/mittel")
    assert "gerade gesperrt" in c.get(r.headers["location"]).text
    assert State.load(root / "projects" / kit.NEW).data["size"]["class"] == "mittel"


# --- history, files, navigation ---------------------------------------------------------------------------------------

def test_history_and_files_are_below_and_nothing_links_to_the_file_system(site):
    app, c, token, runs, root = site
    (root / "projects" / kit.NEW / "prd.md").write_text("# PRD", encoding="utf-8")
    runs.ended(kit.NEW, says=("Erste Meldung", "[hinweis] Zweite Meldung"))
    html = page(c, app)
    assert html.index("Erste Meldung") < html.index("Zweite Meldung") and "Verlauf (2 Meldungen)" in html
    assert "<dt>Anforderungen (PRD)</dt><dd>prd.md</dd>" in html and "<dt>Ablauf</dt>" in html and "file:" not in html
    assert 'class="kopf-titel">' in html and f'href="{url(app, "/")}" aria-current="page"' in html


# --- live updates -------------------------------------------------------------------------------------------------------

def test_the_page_names_its_event_stream_and_its_state(site):
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    html = page(c, app)
    assert f'data-ereignisse="{url(app, "/projekt/neu/ereignisse")}"' in html and 'data-stand="working.' in html
    assert "/static/projekt.js" in html


def test_the_event_stream_sends_a_state_per_change_keeps_alive_and_unsubscribes(site):
    from bam_app.web import views_projekt
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    clock = [0.0]
    gone = [False]

    async def disconnected():
        return gone[0]

    async def sleep(seconds):
        clock[0] += seconds

    async def collect():
        out = []
        gen = views_projekt.event_stream(app, kit.NEW, disconnected, sleep=sleep, clock=lambda: clock[0])
        async for chunk in gen:
            out.append(chunk)
            if len(out) == 2:                                       # the first state: something happens
                runs.waiting(kit.NEW, stop("fragen", 3, data={"fragen": []}))
                runs.subscribed[-1][1].put({"type": "changed"})
            if any(x.startswith(":") for x in out):
                gone[0] = True
        return out

    out = asyncio.run(collect())
    states = [x for x in out if x.startswith("data:")]
    assert out[0].startswith("retry:") and len(states) == 2
    assert states[0].startswith("data: working.") and states[1].startswith("data: waiting.3.3")
    assert any(x == ": da\n\n" for x in out)
    assert len(runs.unsubscribed) == 1 and runs.unsubscribed[0][1] is runs.subscribed[0][1]


def test_the_event_route_is_an_event_stream_that_ends_with_the_server(site):
    app, c, token, runs, root = site
    app.state.stopping = True
    r = c.get(url(app, "/projekt/neu/ereignisse"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["content-security-policy"] == security.CSP and len(runs.unsubscribed) == 1


def test_when_the_browser_leaves_the_stream_the_server_ends_it_and_unsubscribes(site):
    """The test client buffers a whole response, so this talks ASGI directly: the client goes away after the first
    event, and the route must end (not hang) and unsubscribe."""
    from web_kit import PORT
    app, c, token, runs = site[:4]
    runs.working(kit.NEW)
    cookie = c.cookies.get(security.SESSION_COOKIE)
    path = url(app, "/projekt/neu/ereignisse")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
             "headers": [(b"host", f"127.0.0.1:{PORT}".encode()), (b"cookie", f"{security.SESSION_COOKIE}={cookie}".encode())],
             "server": ("127.0.0.1", PORT), "client": ("127.0.0.1", 50000)}
    sent = []

    async def walk():
        first_event = asyncio.Event()

        async def receive():
            await first_event.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            sent.append(message)
            if message["type"] == "http.response.body" and b"data:" in message.get("body", b""):
                first_event.set()

        await asyncio.wait_for(app(scope, receive, send), 10)

    asyncio.run(walk())
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 200
    assert any(b"data: working." in m.get("body", b"") for m in sent)
    assert len(runs.subscribed) == 1 and len(runs.unsubscribed) == 1
    assert runs.unsubscribed[0][1] is runs.subscribed[0][1]


def test_state_changes_only_in_post(site):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("freigabe", 4, gate="A", data={"shown": {}}))
    for path in ("/weiter", "/antwort", "/abbrechen", "/groesse"):
        assert c.get(url(app, f"/projekt/neu{path}")).status_code == 405
    assert c.get(url(app, "/neues-projekt")).status_code == 200 and kit.Workspace(root).project_names() == ["neu", "synthese"]
    assert runs.started == runs.answers == runs.cancelled == []


@pytest.mark.parametrize("address, accepted", [
    ("https://github.com/BAMresearch/bam-masterdata/issues/new", True),
    ("https://github.com/BAMresearch/bam-masterdata/issues/new?template=x.md&title=Neu", True),
    ("https://GitHub.com/BAMresearch/bam-masterdata/issues/new", True),
    ("https://github.com/BAMresearch/bam-masterdata/issues", True),
    ("https://github.com.evil.example/BAMresearch/bam-masterdata/issues/new", False),
    ("https://user@github.com/BAMresearch/bam-masterdata/issues/new", False),
    ("https://github.com:444/BAMresearch/bam-masterdata/issues/new", False),
    ("https://github.com/BAMresearch/bam-masterdata/issues/../../evil/repo", False),
    ("https://github.com/BAMresearch/bam-masterdata/issues/%2e%2e/%2e%2e/evil", False),
    ("https://github.com/BAMresearch/bam-masterdata/issuesx", False),
    ("https://github.com/evil/bam-masterdata/issues/new", False),
    ("http://github.com/BAMresearch/bam-masterdata/issues/new", False),
    ("https://github.com//BAMresearch/bam-masterdata/issues/new", False),
    ("https://github.com/BAMresearch/bam-masterdata/issues/new\\@evil.example", False),
])
def test_the_new_issue_link_goes_only_to_the_issues_of_bam_masterdata(site, address, accepted):
    app, c, token, runs, root = site
    runs.waiting(kit.NEW, stop("senden", 8, data={"issue": "i", "mail": "m", "url": address}))
    html = page(c, app)
    assert ("Neues Issue öffnen" in html) is accepted
    if not accepted:
        assert "führt nicht zu den Issues von bam-masterdata" in html and "notiz-vorsicht" in html
        assert f'href="{address}"' not in html


def test_at_most_ten_event_streams_per_project(site):
    from bam_app.web import views_projekt
    app, c, token, runs, root = site
    runs.working(kit.NEW)
    slots = [views_projekt._take_slot(app, kit.NEW) for _ in range(views_projekt.MAX_STREAMS)]
    assert all(slots)
    r = c.get(url(app, "/projekt/neu/ereignisse"))
    assert r.status_code == 429 and "sehr vielen Fenstern" in r.text and runs.subscribed == []
    assert views_projekt._take_slot(app, "synthese") is not None                  # per project
    slots[0].release()
    slots[0].release()                                                             # given back once only
    assert app.state.stream_counts[kit.NEW] == views_projekt.MAX_STREAMS - 1
    app.state.stopping = True                                                      # the stream ends at once
    assert c.get(url(app, "/projekt/neu/ereignisse")).status_code == 200
    assert app.state.stream_counts[kit.NEW] == views_projekt.MAX_STREAMS - 1       # its place was given back


def test_the_demonstration_mode_says_so_on_every_page_and_that_openbis_is_real(root, tmp_path):
    from web_kit import signed_in
    kit.new_project(root)
    app, c, token = signed_in(workspace=root, replay=tmp_path / "abspielen", offline=True)
    runs = FakeRuns(root)
    app.state.runs = runs
    for path in ("/", "/ki", "/muster", "/neues-projekt", "/projekt/neu", "/gibt-es-nicht"):
        assert "Vorführmodus: Die Ergebnisse sind vorbereitet, es arbeitet kein KI-Anbieter." in c.get(url(app, path)).text, path
    assert "Die Anmeldung und das Anlegen sind echt." not in c.get(url(app, "/projekt/neu")).text
    runs.waiting(kit.NEW, stop("openbis", 3, data={"instance": "https://x"}))
    assert "Die Anmeldung und das Anlegen sind echt." in c.get(url(app, "/projekt/neu")).text
    runs.waiting(kit.NEW, stop("openbis", 4, data={"instance": "https://x", "confirm": True, "plan": "p"}))
    assert "Die Anmeldung und das Anlegen sind echt." in c.get(url(app, "/projekt/neu")).text
    plain, c2, _ = signed_in(workspace=root)
    assert "Vorführmodus" not in c2.get(url(plain, "/")).text


# --- one walk with a real worker -----------------------------------------------------------------------------------------

def test_a_real_run_goes_from_go_on_through_the_first_questions_to_the_next_stop(root, tmp_path, monkeypatch):
    from test_web_worker import environment, replay_folder
    from web_kit import signed_in
    for key, value in environment(tmp_path).items():
        monkeypatch.setenv(key, value)
    kit.new_project(root)
    app, c, token = signed_in(workspace=root, replay=replay_folder(root, tmp_path), offline=True)
    try:
        def until(condition, seconds=90):
            deadline = time.monotonic() + seconds
            while True:
                html = c.get(url(app, "/projekt/neu")).text
                if condition(html):
                    return html
                assert time.monotonic() < deadline, html[-3000:]
                time.sleep(0.3)

        assert "Weiterarbeiten" in until(lambda h: True)
        assert post(c, app, token, "/projekt/neu/weiter").status_code == 303
        html = until(lambda h: 'name="antwort-0"' in h)
        check_page(html)
        r = post(c, app, token, "/projekt/neu/antwort", seq=hidden(html, "seq"), **{"antwort-0": "Wir wiegen, lösen, rühren."})
        assert r.status_code == 303
        assert "früheren Stand" not in c.get(r.headers["location"]).text
        html = until(lambda h: 'id="pruefseite"' in h)
        assert "Prüfpunkt A" in html and 'id="feld-antwort-text"' in html
        frame = c.get(frame_src(html))
        assert frame.status_code == 200 and frame.headers["content-security-policy"] == security.SANDBOX_CSP
        assert "bam-review" in frame.text
        stamp = re.search(r'data-lauf="([^"]*)"', html).group(1)
        post(c, app, token, "/projekt/neu/abbrechen", bestaetigt="ja", lauf=stamp)
        html = until(lambda h: "Abgebrochen" in h)
        assert c.get(frame_src(html) or "/r/" + "x" * 30).status_code == 404
        assert not (root / "projects" / kit.NEW / ".lock").exists()
    finally:
        app.state.runs.stop_all()
