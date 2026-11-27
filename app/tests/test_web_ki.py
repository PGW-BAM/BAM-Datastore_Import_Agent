"""KI verbinden: keys (stored under the card's name, never shown, never in any response), presets, models per tier,
Vibe's own key, the Claude sign-in window, default and trial run, the division rules."""

from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from bam_app import settings                                               # noqa: E402
from bam_app.providers import registry                                     # noqa: E402
from web_fakes import Recorder, app_with_fakes, no_real_children, probe    # noqa: E402,F401
from web_kit import url                                                    # noqa: E402

MARKER = "sk-MARKER-0123456789-geheim"
EU = "https://router.eu.requesty.ai/v1"
MODELS = {"ok": True, "models": ["mistral/mistral-small-latest", "mistral/mistral-large-latest", "openai/gpt-x"],
          "address": EU, "preset": "requesty", "sentence": ""}


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


def answers(**extra):
    base = {"probe_all": probe(), "models api_openai": MODELS}
    base.update(extra)
    return base


def post(c, app, token, path, **fields):
    return c.post(url(app, path), data={"_csrf": token, **fields}, follow_redirects=False)


def checked(c, app, token, path="/ki") -> str:
    """The page after a check (what its script does when it opens: POST /ki/pruefen once)."""
    back = "?zurueck=einrichtung" if path.startswith("/einrichtung") else ""
    r = post(c, app, token, "/ki/pruefen" + back)
    assert r.status_code == 303
    return c.get(url(app, path)).text


def test_opening_the_page_starts_nothing_and_asks_its_script_for_a_check(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    assert runner.actions() == []                                # a GET has no effect
    assert "Noch nicht geprüft" in html and "data-pruefen-auto" in html and "/static/ki.js" in html
    assert c.head(url(app, "/ki")).status_code == 200 and runner.actions() == []
    assert runner.actions() == [] and "/static/ki.js" in c.get(url(app, "/einrichtung/ki")).text


def test_the_forms_work_as_a_real_browser_sends_them(tmp_path, keys):
    """Chromium: Origin "null" (no-referrer), Sec-Fetch-Site same-origin, mode navigate; the script's fetch() sends its own origin."""
    import web_kit
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = c.post(url(app, "/ki/schluessel/mistral"), data={"_csrf": token, "api_key": "sk-browser-0123456789"},
               headers=web_kit.browser_form_headers(app), follow_redirects=False)
    assert r.status_code == 303 and keys == {"MISTRAL_API_KEY": "sk-browser-0123456789"}
    r = c.post(url(app, "/ki/pruefen"), headers={**web_kit.browser_script_headers(app), "X-CSRF": token}, follow_redirects=False)
    assert r.status_code == 303


def test_a_check_by_post_shows_all_six_choices_in_two_groups_and_stays_fresh(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = checked(c, app, token)
    assert runner.actions() == ["probe_all"]
    order = [html.index(f'id="karte-{cid}"') for cid in ("requesty", "mistral", "anthropic", "custom", "vibe", "claude")]
    assert order == sorted(order)
    assert html.index("Mit einem Schlüssel") < order[0] < order[3] < html.index("Mit einem Programm auf diesem Rechner") < order[4]
    assert "nicht für vertrauliche Inhalte" in html and "persönlichen Abo" in html
    assert "data-pruefen-auto" not in html and "Noch nicht geprüft" not in html       # fresh: the script asks nothing
    app.state.jobs.clock.now += 121
    html = c.get(url(app, "/ki")).text
    assert runner.actions() == ["probe_all"] and "data-pruefen-auto" in html and "Noch nicht geprüft" not in html


def test_while_the_check_runs_the_page_says_so_and_offers_a_reload(tmp_path):
    from bam_app.web import jobs, views_ki
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    app.state.jobs = jobs.Jobs(runner=runner, clock=app.state.jobs.clock, background=lambda w: None, python="py",
                               on_done=views_ki.remember_models(app))
    html = checked(c, app, token)
    assert "Die Anbieter werden geprüft" in html and "wird geprüft" in html and "data-auftrag=" in html
    assert f'href="{url(app, "/ki")}">Ergebnis anzeigen' in html and "data-pruefen-auto" not in html
    post(c, app, token, "/ki/pruefen")                          # a second request while one runs: no second job
    assert len(runner.calls) == 0 and len([j for j in app.state.jobs._jobs.values()]) == 1


def test_check_again_asks_once_more(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    checked(c, app, token)
    r = post(c, app, token, "/ki/pruefen")
    assert r.status_code == 303
    c.get(r.headers["location"])
    assert runner.actions() == ["probe_all", "probe_all"]


def test_a_requesty_key_is_stored_under_its_name_with_address_and_key_name_together(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse=EU, key_env="MISTRAL_API_KEY")
    assert r.status_code == 303 and r.headers["location"] == url(app, "/ki") + "#karte-requesty"
    assert keys == {"REQUESTY_API_KEY": MARKER}                      # the forged key_env field is ignored
    section = settings.load()["api_openai"]
    assert section == {"base_url": EU, "key_env": "REQUESTY_API_KEY"}
    assert runner.actions() == ["models api_openai"]
    html = c.get(r.headers["location"]).text
    assert "Gespeichert." in html and "verbunden, 3 Modelle verfügbar" in html and "Schlüssel gespeichert" in html
    assert MARKER not in html


def test_the_worldwide_address_of_requesty_can_be_chosen_and_a_foreign_one_cannot(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse="https://router.requesty.ai/v1")
    assert settings.load()["api_openai"]["base_url"] == "https://router.requesty.ai/v1"
    keys.clear()
    r = post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse="https://evil.example/v1")
    assert keys == {} and settings.load()["api_openai"]["base_url"] == "https://router.requesty.ai/v1"
    assert "gehört nicht zur Vorlage" in c.get(r.headers["location"]).text


def test_mistral_and_the_own_endpoint_use_their_own_key_names(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/mistral", api_key=MARKER)
    assert settings.load()["api_openai"] == {"base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY"}
    post(c, app, token, "/ki/schluessel/custom", api_key=MARKER + "x", adresse="https://llm.bam.example/v1",
         key_env="REQUESTY_API_KEY")
    assert settings.load()["api_openai"] == {"base_url": "https://llm.bam.example/v1", "key_env": "BAM_APP_CUSTOM_API_KEY"}
    assert keys == {"MISTRAL_API_KEY": MARKER, "BAM_APP_CUSTOM_API_KEY": MARKER + "x"}


def test_an_own_endpoint_needs_a_safe_address(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/schluessel/custom", api_key=MARKER, adresse="http://llm.example/v1")
    assert keys == {} and "api_openai" not in settings.load() and runner.calls == []
    assert "https://" in c.get(r.headers["location"]).text


def test_anthropic_stores_under_anthropic_api_key(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers(**{"models api_anthropic": {"ok": True, "models": ["claude-x"]}}))
    post(c, app, token, "/ki/schluessel/anthropic", api_key=MARKER, key_env="OTHER_API_KEY")
    assert keys == {"ANTHROPIC_API_KEY": MARKER}
    assert settings.load()["api_anthropic"] == {"key_env": "ANTHROPIC_API_KEY"}
    assert runner.actions() == ["models api_anthropic"]


def test_an_empty_or_malformed_key_is_refused_with_a_sentence(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/schluessel/mistral", api_key="")
    assert "Bitte geben Sie den Schlüssel ein." in c.get(r.headers["location"]).text
    bad = MARKER + " mit Leerzeichen"
    r = post(c, app, token, "/ki/schluessel/mistral", api_key=bad)
    html = c.get(r.headers["location"]).text
    assert "Leerzeichen" in html and MARKER not in html and keys == {}


def test_a_stored_key_is_kept_when_the_field_stays_empty(tmp_path, keys):
    keys["MISTRAL_API_KEY"] = MARKER
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/mistral", api_key="")
    assert keys == {"MISTRAL_API_KEY": MARKER} and settings.load()["api_openai"]["key_env"] == "MISTRAL_API_KEY"


def test_the_key_field_is_a_password_never_prefilled(tmp_path, keys):
    keys["REQUESTY_API_KEY"] = MARKER
    settings.save({"api_openai": {"base_url": EU, "key_env": "REQUESTY_API_KEY"}})
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    assert 'type="password" id="schluessel-requesty" name="api_key" value="" autocomplete="off"' in html
    assert MARKER not in html and "Schlüssel löschen" in html


def test_deleting_a_key_asks_once(tmp_path, keys):
    keys["MISTRAL_API_KEY"] = MARKER
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/schluessel/mistral/loeschen")
    assert keys == {"MISTRAL_API_KEY": MARKER}
    html = c.get(r.headers["location"]).text
    assert "Wirklich löschen?" in html and 'name="bestaetigt" value="ja"' in html
    r = post(c, app, token, "/ki/schluessel/mistral/loeschen", bestaetigt="ja")
    assert keys == {} and "Der Schlüssel ist gelöscht." in c.get(r.headers["location"]).text


def test_unknown_cards_are_404(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    assert post(c, app, token, "/ki/schluessel/gibtsnicht", api_key=MARKER).status_code == 404
    assert post(c, app, token, "/ki/schluessel/claude", api_key=MARKER).status_code == 404


def test_a_marker_key_never_appears_in_any_response_or_job(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers(**{"try api_openai": {"ok": True, "text": "besteht"}}))
    rec = Recorder(c)
    c.get(url(app, "/ki"))
    for card, extra in (("requesty", {"adresse": EU}), ("mistral", {}), ("anthropic", {}),
                        ("custom", {"adresse": "https://llm.bam.example/v1"}), ("custom", {"adresse": "ftp://x"})):
        c.post(url(app, f"/ki/schluessel/{card}"), data={"_csrf": token, "api_key": MARKER, **extra})
        c.post(url(app, f"/ki/schluessel/{card}"), data={"_csrf": token, "api_key": MARKER + " kaputt", **extra})
    c.post(url(app, "/ki/vibe"), data={"_csrf": token, "modus": "eigen", "api_key": MARKER})
    c.post(url(app, "/ki/modelle/custom"), data={"_csrf": token, "leicht": MARKER})
    c.post(url(app, "/ki/schluessel/mistral"), data={"_csrf": token, "api_key": MARKER, "adresse": MARKER})
    c.post(url(app, "/ki/schluessel/mistral"), data={"_csrf": "falsch", "api_key": MARKER})
    for path in ("/ki", "/einrichtung/ki", "/einrichtung/fertig", "/muster"):
        c.get(url(app, path))
    for job in list(app.state.jobs._jobs.values()):
        c.get(url(app, f"/auftrag/{job.id}"))
        assert MARKER not in json.dumps(job.result) and MARKER not in " ".join(job.args)
    everything = rec.everything()
    assert len(rec.responses) > 20 and MARKER not in everything
    assert all(MARKER not in " ".join(argv) for argv, _ in runner.calls)
    assert MARKER in keys.values()                  # it was stored, just never shown


def test_models_only_from_the_last_list_into_the_right_section(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse=EU)
    html = c.get(url(app, "/ki")).text
    assert 'list="modelle-requesty"' in html and '<option value="openai/gpt-x">' in html
    assert "einfache Aufgaben" in html and "schwierige Aufgaben" in html and "stärkere Modell" in html
    r = post(c, app, token, "/ki/modelle/requesty", leicht="mistral/mistral-small-latest", mittel="erfunden", schwer="")
    assert "models" not in settings.load()["api_openai"]
    assert "nur ein Modell aus der Liste" in c.get(r.headers["location"]).text
    post(c, app, token, "/ki/modelle/requesty", leicht="mistral/mistral-small-latest", schwer="openai/gpt-x")
    assert settings.load()["api_openai"]["models"] == {"leicht": "mistral/mistral-small-latest", "schwer": "openai/gpt-x"}
    html = c.get(url(app, "/ki")).text
    assert "kennt die App keinen Preis" in html and "vorsichtig" in html


def test_models_without_a_list_or_for_another_endpoint_are_refused(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse=EU)
    post(c, app, token, "/ki/schluessel/mistral", api_key=MARKER)       # the list was Requesty's
    r = post(c, app, token, "/ki/modelle/mistral", leicht="mistral/mistral-small-latest")
    assert "models" not in settings.load()["api_openai"]
    assert "noch keine Modellliste" in c.get(r.headers["location"]).text


def test_anthropic_models_go_to_their_own_section(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers(**{"models api_anthropic": {"ok": True, "models": ["claude-a", "claude-b"],
                                                                                         "from_table": True}}))
    post(c, app, token, "/ki/schluessel/anthropic", api_key=MARKER)
    post(c, app, token, "/ki/modelle/anthropic", mittel="claude-b")
    assert settings.load()["api_anthropic"]["models"] == {"mittel": "claude-b"}
    assert "api_openai" not in settings.load()


def test_switching_the_preset_clears_the_models_of_the_old_endpoint(tmp_path, keys):
    settings.save({"api_openai": {"base_url": EU, "key_env": "REQUESTY_API_KEY", "models": {"leicht": "openai/gpt-x"}}})
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/schluessel/mistral", api_key=MARKER)
    assert "models" not in settings.load()["api_openai"]


def test_vibe_own_key_on_and_off(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/vibe", modus="eigen", api_key=MARKER, key_env="MISTRAL_API_KEY")
    assert keys == {registry.VIBE_KEY_NAME: MARKER} and settings.load()["vibe_cli"] == {"own_key": True}
    assert "hier gespeicherten Schlüssel" in c.get(r.headers["location"]).text
    post(c, app, token, "/ki/vibe", modus="vibe")
    assert settings.load()["vibe_cli"] == {"own_key": False} and keys == {registry.VIBE_KEY_NAME: MARKER}
    post(c, app, token, "/ki/schluessel/vibe/loeschen", bestaetigt="ja")
    assert keys == {}
    r = post(c, app, token, "/ki/vibe", modus="eigen")
    assert settings.load()["vibe_cli"] == {"own_key": False}
    assert "Bitte geben Sie den Schlüssel ein." in c.get(r.headers["location"]).text


def test_vibe_not_found_shows_the_install_steps(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = checked(c, app, token)
    assert "uv tool install mistral-vibe" in html and "IT-Service" in html


def test_vibe_found_shows_its_version(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(vibe_cli=("bereit", True))))
    assert "Gefunden, Fassung 2.30.0" in checked(c, app, token)


def test_claude_sign_in_starts_exactly_the_login_of_the_found_program(tmp_path, monkeypatch):
    from bam_app.providers import claude_cli
    monkeypatch.setattr(claude_cli.shutil, "which", lambda name: "C:\\Tools\\claude.exe" if name == "claude" else None)
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(claude_cli=("nicht angemeldet", False))))
    html = checked(c, app, token)
    assert "Anmeldung öffnen" in html and "die App sieht die Anmeldung nicht" in html
    r = post(c, app, token, "/ki/claude/anmelden", befehl="cmd /c del")
    assert app.state.open_console.calls == [["C:\\Tools\\claude.exe", "auth", "login"]]
    assert "Melden Sie sich dort an" in c.get(r.headers["location"]).text


def test_claude_sign_in_without_the_program_starts_nothing(tmp_path, monkeypatch):
    from bam_app.providers import claude_cli
    monkeypatch.setattr(claude_cli.shutil, "which", lambda name: None)
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/claude/anmelden")
    assert app.state.open_console.calls == []
    assert "nicht gefunden" in c.get(r.headers["location"]).text


def test_a_ready_card_can_become_the_default_and_run_a_trial(tmp_path, keys):
    keys["MISTRAL_API_KEY"] = MARKER
    settings.save({"api_openai": {"base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY"}})
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(api_openai=("bereit", True)),
                                                             **{"try api_openai": {"ok": True, "text": "api_openai: besteht den Probelauf"}}))
    html = checked(c, app, token)
    assert "Als Standard bestätigen" in html and "wenige Cent" in html
    post(c, app, token, "/ki/standard/mistral")
    cfg = settings.load()
    assert cfg["provider"] == "api_openai" and cfg["api_openai"]["key_env"] == "MISTRAL_API_KEY"
    r = post(c, app, token, "/ki/probelauf/mistral")
    assert runner.actions()[-1] == "try api_openai"
    html = c.get(r.headers["location"]).text
    assert "besteht den Probelauf" in html and "Die App arbeitet zurzeit mit Mistral (API)" in html


def test_a_connected_provider_is_offered_as_the_default_right_away(tmp_path, keys):
    """The step people missed at the first real start: connected, but not yet confirmed as the default. The page's one
    emphasised action is then that confirmation, the card says so too, and the set-up offers it in place of a dead
    'Weiter'."""
    keys["MISTRAL_API_KEY"] = MARKER
    settings.save({"api_openai": {"base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY"}})
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(api_openai=("bereit", True))))
    html = checked(c, app, token)
    top = html[html.index('id="naechster"'):html.index('id="karte-requesty"')]
    assert "Mistral (API) ist verbunden" in top and "knopf-haupt" in top and "Als Standard bestätigen" in top
    assert f'action="{url(app, "/ki/standard/mistral")}"' in top and html.count("knopf-haupt") == 1
    card = card_html(html, "mistral")
    assert "Ein Schritt fehlt noch" in card and "Als Standard bestätigen" in card and "knopf-haupt" not in card
    setup = c.get(url(app, "/einrichtung/ki")).text
    assert "Mistral (API) ist verbunden" in setup and setup.count("knopf-haupt") == 1
    assert f'action="{url(app, "/ki/standard/mistral")}?zurueck=einrichtung"' in setup
    r = post(c, app, token, "/ki/standard/mistral")
    html = c.get(r.headers["location"]).text
    assert "ist verbunden: jetzt bestätigen" not in html and "Ein Schritt fehlt noch" not in html      # done: no offer
    assert "Die App arbeitet zurzeit mit Mistral (API)" in html and html.count("knopf-haupt") == 1


def test_the_default_of_another_preset_switches_the_address_with_its_key_name(tmp_path, keys):
    settings.save({"api_openai": {"base_url": "https://api.mistral.ai/v1", "key_env": "MISTRAL_API_KEY"}})
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    post(c, app, token, "/ki/standard/requesty")
    assert settings.load()["api_openai"] == {"base_url": EU, "key_env": "REQUESTY_API_KEY"}


# --- nothing is chosen before the person chooses; cards open on demand --------------------------------------------

def card_html(html: str, cid: str) -> str:
    start = html.rindex("<article", 0, html.index(f'id="karte-{cid}"'))
    return html[start:html.index("</article>", start)]


def form_block_open(card: str) -> bool:
    tag = card[card.index('<details class="mehr karte-mehr"'):].split(">", 1)[0]
    return " open" in tag


def test_a_fresh_machine_shows_no_provider_as_chosen(tmp_path):
    from bam_app.web import views_ki
    assert settings.load()["provider"] == "claude_cli" and views_ki.chosen_provider() is None
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(claude_cli=("nicht angemeldet", False))))
    html = c.get(url(app, "/ki")).text
    assert "Einen Anbieter wählen" in html and "empfiehlt die App einen API-Schlüssel" in html
    assert "Noch kein Anbieter gewählt" not in html and 'class="leer"' not in html          # one block, not two saying the same
    assert "arbeitet zurzeit mit" not in html and "fertig einrichten" not in html
    assert f'href="{url(app, "/ki")}#karten"' in html and html.count("knopf-haupt") == 1
    assert "marke-standard" not in html
    setup = c.get(url(app, "/einrichtung/fertig")).text
    assert "noch nicht gewählt" in setup


@pytest.mark.parametrize("content", ['provider = "claude_cli"\n', 'provider = "irgendwas"\n', "kaputt = [\n", ""])
def test_the_chosen_provider_is_what_the_file_names(tmp_path, content):
    from bam_app.web import views_ki
    settings.FILE.parent.mkdir(parents=True, exist_ok=True)
    settings.FILE.write_text(content, encoding="utf-8")
    assert views_ki.chosen_provider() == ("claude_cli" if content.startswith('provider = "claude_cli"') else None)


def test_a_written_provider_is_shown_as_chosen(tmp_path):
    settings.save({"provider": "claude_cli"})
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(claude_cli=("nicht angemeldet", False))))
    html = c.get(url(app, "/ki")).text
    assert "Die App arbeitet zurzeit mit Claude Code" in html and "Claude Code fertig einrichten" in html
    assert form_block_open(card_html(html, "claude"))                  # the chosen provider's block is open


def test_cards_are_calm_their_form_blocks_closed_by_default(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, answers(probe_all=probe(vibe_cli=("bereit", True))))
    html = checked(c, app, token)
    for cid in ("requesty", "mistral", "anthropic", "custom", "vibe", "claude"):
        card = card_html(html, cid)
        assert not form_block_open(card), cid
        before = card[:card.index('<details class="mehr karte-mehr"')]
        assert 'name="api_key"' not in before and before.count("<button") <= 1, cid     # at most one action outside
        assert "knopf-haupt" not in card, cid
    assert "Einrichten" in card_html(html, "mistral") and "Als Standard bestätigen" in card_html(html, "vibe")


def test_a_card_with_a_message_opens_its_block(tmp_path, keys):
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    r = post(c, app, token, "/ki/schluessel/anthropic", api_key="")
    html = c.get(r.headers["location"]).text
    assert form_block_open(card_html(html, "anthropic")) and not form_block_open(card_html(html, "mistral"))


def test_a_card_named_by_the_address_is_opened_by_script(tmp_path):
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "bam_app" / "web" / "static" / "karten.js").read_text(encoding="utf-8")
    assert "location.hash" in js and "karte-mehr" in js and "hashchange" in js
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    assert '<script src="/static/karten.js" defer>' in c.get(url(app, "/ki")).text


def test_the_program_cards_show_the_caution_and_keep_the_terms_in_a_block(tmp_path):
    from bam_app import __main__ as cli_main
    from bam_app.web.texts import t
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    for cid in ("vibe", "claude"):
        card = card_html(html, cid)
        caution = card[card.index('class="notiz notiz-vorsicht"'):].split("</div>", 1)[0]
        assert cli_main.CLI_NOTICE in caution, cid
        terms = card[card.index("Hinweis zu persönlichen Abos") - 200:]
        assert terms.index("<details") < terms.index("Hinweis zu persönlichen Abos")
        assert t("ki.personal_note") in card and t(f"ki.privacy.cli_{cid}") in card
        ziel = card[card.index('class="karte-ziel"'):].split("</div>", 1)[0]
        assert ziel.count("<span>") == 1, cid


def test_the_vibe_key_field_belongs_to_the_second_choice(tmp_path):
    from pathlib import Path
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    card = card_html(c.get(url(app, "/ki")).text, "vibe")
    own = card[card.index('class="nur-eigen"'):]
    assert own.index('id="schluessel-vibe"') < own.index("Schlüssel speichern") < own.index('class="aktionen nur-vibe"')
    css = (Path(__file__).resolve().parents[1] / "bam_app" / "web" / "static" / "app.css").read_text(encoding="utf-8")
    block = css[css.index("@supports selector(:has(*))"):]
    assert '.vibe-wahl:not(:has(input[value="eigen"]:checked)) .nur-eigen{display:none}' in block
    assert '.vibe-wahl:has(input[value="eigen"]:checked) .nur-vibe{display:none}' in block
    assert ".nur-eigen{display:none}" not in css[:css.index("@supports selector(:has(*))")]   # visible without :has


PROFILE = """division: FB 7.2
llm:
  allowed: [api_openai]
  binding: true
  endpoints:
    api_openai: "https://api.mistral.ai/v1"
"""


def test_a_binding_division_disables_what_it_does_not_allow_and_says_so(tmp_path, keys):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "fb72.yaml").write_text(PROFILE, encoding="utf-8")
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    assert "Vorgabe des Fachbereichs FB 7.2" in html and "https://api.mistral.ai" in html
    for cid in ("requesty", "anthropic", "custom", "vibe", "claude"):
        card = html[html.index(f'id="karte-{cid}"'):].split("</article>")[0]
        assert "ist-aus" in html[html.rindex("<article", 0, html.index(f'id="karte-{cid}"')):html.index(f'id="karte-{cid}"')]
        assert "lässt diese Wahl zu" in card and 'name="api_key"' not in card, cid
    mistral = html[html.index('id="karte-mistral"'):].split("</article>")[0]
    assert 'name="api_key"' in mistral
    r = post(c, app, token, "/ki/schluessel/requesty", api_key=MARKER, adresse=EU)
    assert keys == {} and "lässt diese Wahl nicht zu" in c.get(r.headers["location"]).text
    post(c, app, token, "/ki/claude/anmelden")
    assert app.state.open_console.calls == []


def test_a_non_binding_division_allows_everything(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "fb72.yaml").write_text("division: FB 7.2\nllm:\n  allowed: [api_openai]\n  binding: false\n",
                                                     encoding="utf-8")
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    assert "Vorgabe des Fachbereichs" not in html and "ist-aus" not in html


def test_an_unreadable_profile_allows_nothing(tmp_path):
    (tmp_path / "profiles").mkdir()
    (tmp_path / "profiles" / "kaputt.yaml").write_text("division: [unklar\n", encoding="utf-8")
    app, c, token, runner = app_with_fakes(tmp_path, answers())
    html = c.get(url(app, "/ki")).text
    assert "sicher lesen" in html and html.count("ist-aus") == 6
