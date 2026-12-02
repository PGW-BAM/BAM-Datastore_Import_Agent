"""Looking back at an approved checkpoint from the step bar, the confirmation of a change, and the overview.

Looking and the confirmation page never write; only "Ja, ändern" notes the change (and starts the run)."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

import kit                                                                   # noqa: E402
from test_web_design import MISSING_TEXT, check_page                          # noqa: E402
from web_fakes import app_with_runs, no_real_children, stop                   # noqa: E402,F401
from web_kit import url                                                       # noqa: E402

from bam_app.state import State                                              # noqa: E402

PAGE = ("<!doctype html><html><head><title>PRD</title></head><body><section>Ablauf 01 Einwaage</section>"
        "<div class=\"fb\" data-item=\"x\">passt</div><section class=\"answer\" data-gate=\"A\">Antwort</section></body></html>")


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


@pytest.fixture
def site(root):
    """The project neu with checkpoint A approved and its review page as shown."""
    ws = kit.new_project(root)
    pdir = ws.project_dir(kit.NEW)
    (pdir / "prd.md").write_text((ws.project_dir("synthese") / "prd.md").read_text(encoding="utf-8"), encoding="utf-8")
    (pdir / "ablauf.md").write_text("# Ablauf\n\n| Nr. | Schritt | Was passiert |\n|---|---|---|\n"
                                    "| 01 | Einwaage / Weighing | wiegen |\n", encoding="utf-8")
    (pdir / "review" / "embedded").mkdir(parents=True)
    (pdir / "review" / "embedded" / "prd.html").write_text(PAGE, encoding="utf-8")
    (pdir / "interview.md").write_text(
        "# Interview\n\n## Runde 1: Ablauf in eigenen Worten (2026-11-27)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n"
        "| Beschreiben Sie Ihren Ablauf. | Einwaage, Synthese | Person |\n\n"
        "## Runde 2: 01 Einwaage / Weighing (2026-11-27)\n\n| Frage | Antwort | Quelle |\n|---|---|---|\n"
        "| Welche Waage benutzen Sie? | Analysenwaage | Person |\n| Wie genau? | offen | – |\n", encoding="utf-8")
    s = State.new(pdir)
    s.approve("A", by="anna", text="A freigegeben")
    s.step_done(2, "prd.md")
    s.save()
    app, c, token, runs = app_with_runs(root)
    return app, c, token, runs, pdir


def post(c, app, csrf, path, **fields):
    return c.post(url(app, path), data={"_csrf": csrf, **fields}, follow_redirects=False)


def get(c, app, path) -> str:
    r = c.get(url(app, path))
    assert r.status_code == 200, r.text
    assert not MISSING_TEXT.search(r.text), MISSING_TEXT.search(r.text)
    check_page(r.text)
    return r.text


def status(pdir) -> bytes:
    return (pdir / "status.json").read_bytes()


def test_an_approved_checkpoint_in_the_step_bar_leads_to_the_look_back(site):
    app, c, token, runs, pdir = site
    html = get(c, app, f"/projekt/{kit.NEW}")
    look = url(app, f"/projekt/{kit.NEW}/rueckblick/A")
    assert f'href="{look}"' in html and url(app, f"/projekt/{kit.NEW}/rueckblick/B") not in html
    assert f'href="{url(app, f"/projekt/{kit.NEW}/uebersicht")}"' in html


def test_looking_shows_the_page_as_approved_and_changes_nothing(site):
    app, c, token, runs, pdir = site
    before = status(pdir)
    html = get(c, app, f"/projekt/{kit.NEW}/rueckblick/A")
    assert "Nur ansehen" in html and "Freigegeben am" in html and "anna" in html and "Etwas ändern" in html
    src = re.search(r'<iframe[^>]* src="(/r/[^"]+)"', html).group(1)
    frame = c.get(src)
    assert frame.status_code == 200 and "Ablauf 01 Einwaage" in frame.text
    assert ".fb,section.answer,#send{display:none!important}" in frame.text      # nothing on it looks answerable
    assert status(pdir) == before and runs.started == [] and runs.cancelled == []


def test_the_confirmation_names_the_consequences_and_writes_nothing(site):
    app, c, token, runs, pdir = site
    before = status(pdir)
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/pruefen", aenderung="Bitte Schritt 03 streichen")
    assert r.status_code == 200
    html = r.text
    assert "Ja, ändern" in html and "Abbrechen" in html and "Bitte Schritt 03 streichen" in html
    assert "Bleibt das Ergebnis gleich" in html
    assert status(pdir) == before and runs.started == []


def test_an_empty_change_goes_back_without_a_confirmation(site):
    app, c, token, runs, pdir = site
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/pruefen", aenderung="   ")
    assert r.status_code == 303 and r.headers["location"].endswith("/rueckblick/A#aendern")
    assert "Bitte beschreiben Sie" in c.get(r.headers["location"]).text


def confirm_form(c, app, token) -> dict:
    html = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/pruefen", aenderung="Bitte Schritt 03 streichen").text
    stand = re.search(r'name="stand" value="([^"]+)"', html).group(1)
    return {"aenderung": "Bitte Schritt 03 streichen", "stand": stand, "bestaetigt": "ja"}


def test_only_the_confirmed_change_is_noted_and_the_run_starts(site):
    app, c, token, runs, pdir = site
    fields = confirm_form(c, app, token)
    before = status(pdir)
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/aendern", **{**fields, "bestaetigt": "nein"})
    assert status(pdir) == before and "nicht bestätigt" in c.get(r.headers["location"]).text
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/aendern", **fields)
    s = State.load(pdir)
    assert s.data["change"]["gate"] == "A" and s.data["change"]["text"] == "Bitte Schritt 03 streichen"
    assert s.gate("A") == "freigegeben"                          # withdrawn only when the run has revised the PRD
    assert runs.started == [(kit.NEW, None)] and r.headers["location"].endswith(f"/projekt/{kit.NEW}")
    assert "vorgemerkt" in c.get(r.headers["location"]).text


def test_a_working_run_is_never_interrupted_and_a_waiting_one_is_ended_first(site):
    app, c, token, runs, pdir = site
    fields = confirm_form(c, app, token)
    before = status(pdir)
    runs.working(kit.NEW)
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/aendern", **fields)
    assert status(pdir) == before and runs.cancelled == [] and "arbeitet gerade" in c.get(r.headers["location"]).text
    runs.waiting(kit.NEW, stop("fragen", 5, data={"fragen": []}))
    post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/aendern", **fields)
    assert runs.cancelled == [kit.NEW] and State.load(pdir).data["change"]["gate"] == "A"


def test_a_form_for_an_older_approval_is_refused(site):
    app, c, token, runs, pdir = site
    fields = confirm_form(c, app, token)
    s = State.load(pdir)
    s.approve("A", by="bert", text="A freigegeben")              # approved again in between, with other words on record
    s.data["gates"]["A"]["date"] = "2000-01-01"
    s.save()
    r = post(c, app, token, f"/projekt/{kit.NEW}/rueckblick/A/aendern", **fields)
    assert "change" not in State.load(pdir).data and "inzwischen geändert" in c.get(r.headers["location"]).text


@pytest.mark.parametrize("gate", ["B", "D", "Z"])
def test_no_look_back_at_what_is_not_approved_or_has_no_page(site, gate):
    app, c, token, runs, pdir = site
    r = c.get(url(app, f"/projekt/{kit.NEW}/rueckblick/{gate}"), follow_redirects=False)
    assert r.status_code == (404 if gate in "DZ" else 303)


def test_the_answers_of_the_interview_are_shown_at_a_and_a_correction_prefills_the_change(site):
    app, c, token, runs, pdir = site
    before = status(pdir)
    html = get(c, app, f"/projekt/{kit.NEW}/rueckblick/A")
    assert "Ihre Antworten im Interview" in html and "Welche Waage benutzen Sie?" in html and "Analysenwaage" in html
    assert "(nicht beantwortet)" in html and "Runde 2: 01 Einwaage / Weighing" in html
    assert "?korrektur=2.1#aendern" in html
    html = get(c, app, f"/projekt/{kit.NEW}/rueckblick/A?korrektur=2.1")
    field = re.search(r'<textarea[^>]*name="aenderung"[^>]*>([^<]*)</textarea>', html).group(1)
    assert "„Welche Waage benutzen Sie?“ (Runde 2) korrigieren" in field and "Bisher: „Analysenwaage“" in field
    assert "<details" in html.split('id="aendern"')[0][-200:] and 'id="aendern" open' in html
    assert status(pdir) == before                                       # prefilling is still only looking


def settings(c, app, token, **fields):
    return post(c, app, token, f"/projekt/{kit.NEW}/einstellungen/pruefen", **fields)


def test_new_settings_are_confirmed_first_then_written_and_the_instance_is_read_again(site):
    app, c, token, runs, pdir = site
    yaml_before, state_before = (pdir / "project.yaml").read_bytes(), status(pdir)
    r = settings(c, app, token, space="TEST_SPACE", inventar="/BAM_EQUIPMENT/7.2_EQUIPMENT_OPEN")
    assert r.status_code == 200 and "Projekteinstellungen ändern" in r.text and "liest die Instanz neu" in r.text
    assert (pdir / "project.yaml").read_bytes() == yaml_before and status(pdir) == state_before
    stand = re.search(r'name="stand" value="([^"]+)"', r.text).group(1)
    r = post(c, app, token, f"/projekt/{kit.NEW}/einstellungen/aendern", space="TEST_SPACE",
             inventar="/BAM_EQUIPMENT/7.2_EQUIPMENT_OPEN", stand=stand, bestaetigt="ja")
    assert r.headers["location"].endswith(f"/projekt/{kit.NEW}")
    import yaml
    cfg = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
    assert cfg["inventory_projects"] == ["/BAM_EQUIPMENT/7.2_EQUIPMENT_OPEN"] and cfg["title"]          # the rest stays
    assert "Projekteinstellungen geändert" in " ".join(e["text"] for e in State.load(pdir).data["log"])
    assert runs.started == [(kit.NEW, None)]


@pytest.mark.parametrize("space, inventar, sentence", [
    ("7.2 PGERARDS", "", "kein gültiger openBIS-Code"),
    ("TEST_SPACE", "", "dieselben wie bisher"),
])
def test_settings_that_cannot_be_used_or_change_nothing_are_not_offered_for_confirmation(site, space, inventar, sentence):
    app, c, token, runs, pdir = site
    import yaml
    cfg = yaml.safe_load((pdir / "project.yaml").read_text(encoding="utf-8"))
    inventar = inventar or "\n".join(cfg.get("inventory_projects") or [])
    r = settings(c, app, token, space=space, inventar=inventar)
    assert r.status_code == 303 and r.headers["location"].endswith("/uebersicht#einstellungen")
    html = c.get(r.headers["location"]).text
    assert sentence in html and 'id="einstellungen" open' in html


def test_the_overview_shows_what_is_decided(site):
    app, c, token, runs, pdir = site
    html = get(c, app, f"/projekt/{kit.NEW}/uebersicht")
    assert "Übersicht: was beschlossen ist" in html and "anna" in html and "A freigegeben" in html
    assert url(app, f"/projekt/{kit.NEW}/rueckblick/A") in html and "Einwaage" in html
