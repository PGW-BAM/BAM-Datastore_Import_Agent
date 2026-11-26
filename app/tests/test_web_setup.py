"""The set-up pages: work folder (with the folder dialog as a job), KI verbinden in the set-up frame, done page with the
desktop shortcut; set_workspace."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from bam_app import settings                                        # noqa: E402
from web_fakes import Shortcut, app_with_fakes, no_real_children, probe   # noqa: E402,F401
from web_kit import url                                             # noqa: E402


@pytest.fixture(autouse=True)
def _guard(no_real_children):
    yield


class Runs:
    def __init__(self, workspace, active):
        self.workspace, self._active = Path(workspace), active

    def active(self):
        return self._active

    def stop_all(self):
        pass


def post(c, app, token, path, **fields):
    return c.post(url(app, path), data={"_csrf": token, **fields}, follow_redirects=False)


def test_without_a_workspace_the_start_page_sends_to_the_set_up():
    app, c, token, runner = app_with_fakes(None)
    r = c.get(url(app, "/"), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/einrichtung")
    r = c.get(url(app, "/einrichtung"), follow_redirects=False)
    assert r.headers["location"] == url(app, "/einrichtung/ordner")


def test_with_a_workspace_the_start_page_shows(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    assert c.get(url(app, "/"), follow_redirects=False).status_code == 200


def test_the_folder_page_proposes_the_folder_in_the_user_profile(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "Profil"))
    app, c, token, runner = app_with_fakes(None)
    html = c.get(url(app, "/einrichtung/ordner")).text
    assert str(tmp_path / "Profil" / "BAM_DataStore_Arbeitsordner") in html
    assert "Ordner auswählen" in html and "Übernehmen und weiter" in html and 'class="schritte schritte-kurz"' in html


def test_the_folder_page_shows_the_saved_folder(tmp_path):
    settings.save({"workspace": str(tmp_path / "Gespeichert")})
    app, c, token, runner = app_with_fakes(None)
    assert str(tmp_path / "Gespeichert") in c.get(url(app, "/einrichtung/ordner")).text


def test_the_folder_dialog_starts_only_in_a_local_folder(tmp_path, monkeypatch):
    """The start folder comes from a form: a UNC path would make the machine contact that host just by being looked at."""
    from bam_app.web import pick_folder
    home = tmp_path / "Home"
    home.mkdir()
    monkeypatch.setattr(pick_folder.Path, "home", classmethod(lambda cls: home))
    probed = []
    real = pick_folder.Path.is_dir
    monkeypatch.setattr(pick_folder.Path, "is_dir", lambda self: probed.append(str(self)) or real(self))
    here = tmp_path / "Hier"
    here.mkdir()
    assert pick_folder.start_folder(str(here)) == str(here)
    assert pick_folder.start_folder(str(here / "neu")) == str(here)                  # not there yet: its parent
    assert pick_folder.start_folder(None) == pick_folder.start_folder("") == str(home)
    probed.clear()
    for hostile in ("\\\\server\\share\\ordner", "//server/share/ordner", "\\\\?\\UNC\\server\\share", "\\\\127.0.0.1\\c$",
                    "//evil.example/x", "ordner\x00x"):
        assert pick_folder.start_folder(hostile) == str(home), hostile
    assert not any(p.startswith(("\\\\", "//")) or "server" in p or "evil" in p for p in probed), probed   # never even looked at
    assert pick_folder.is_local_folder(str(here)) and not pick_folder.is_local_folder(str(here / "x"))


def test_the_folder_form_works_as_a_real_browser_sends_it(tmp_path):
    """Chromium: Origin "null" (no-referrer), Sec-Fetch-Site same-origin, mode navigate. The test client sends none of it."""
    import web_kit
    app, c, token, runner = app_with_fakes(None)
    r = c.post(url(app, "/einrichtung/ordner"), data={"_csrf": token, "ordner": str(tmp_path / "Browser")},
               headers=web_kit.browser_form_headers(app), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/einrichtung/ki")


def test_a_folder_is_created_saved_and_effective_at_once(tmp_path):
    app, c, token, runner = app_with_fakes(None)
    target = tmp_path / "Neu" / "Arbeitsordner"
    r = post(c, app, token, "/einrichtung/ordner", ordner=str(target))
    assert r.status_code == 303 and r.headers["location"] == url(app, "/einrichtung/ki")
    assert (target / "projects").is_dir() and (target / "profiles").is_dir() and (target / ".gitignore").is_file()
    assert settings.load()["workspace"] == str(target)
    assert app.state.config.workspace == target
    assert "Der Arbeitsordner ist eingerichtet." in c.get(r.headers["location"]).text
    assert c.get(url(app, "/"), follow_redirects=False).status_code == 200


def test_an_existing_gitignore_is_kept(tmp_path):
    (tmp_path / "ws").mkdir()
    (tmp_path / "ws" / ".gitignore").write_text("eigen\n", encoding="utf-8")
    app, c, token, runner = app_with_fakes(None)
    post(c, app, token, "/einrichtung/ordner", ordner=str(tmp_path / "ws"))
    assert (tmp_path / "ws" / ".gitignore").read_text(encoding="utf-8") == "eigen\n"


def test_userprofile_in_the_field_is_expanded(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    app, c, token, runner = app_with_fakes(None)
    post(c, app, token, "/einrichtung/ordner", ordner="%USERPROFILE%\\BAM_DataStore_Arbeitsordner")
    assert settings.load()["workspace"] == str(tmp_path / "BAM_DataStore_Arbeitsordner")


@pytest.mark.parametrize("value", ["relativ\\ordner", "C:\\", "C:\\a\\..\\b", "C:\\con\\x", "C:\\a\x01b", ""])
def test_every_refusal_shows_as_a_sentence_at_the_field(tmp_path, value):
    app, c, token, runner = app_with_fakes(None)
    r = post(c, app, token, "/einrichtung/ordner", ordner=value)
    assert r.status_code == 303 and r.headers["location"] == url(app, "/einrichtung/ordner")
    html = c.get(r.headers["location"]).text
    assert 'class="feld-fehler"' in html and 'aria-invalid="true"' in html
    if value:
        assert "Es wurde nichts gespeichert." in html or "nicht möglich" in html
    assert "workspace" not in settings.load() and app.state.config.workspace is None


def test_the_sentences_of_settings_save_are_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "save", lambda changes, path=None: ["Die Einstellungsdatei config.toml ist kein gültiges TOML."])
    app, c, token, runner = app_with_fakes(None)
    r = post(c, app, token, "/einrichtung/ordner", ordner=str(tmp_path / "ws"))
    assert "kein gültiges TOML" in c.get(r.headers["location"]).text
    assert app.state.config.workspace is None


def test_a_file_in_place_of_the_folder_is_refused(tmp_path):
    (tmp_path / "datei").write_text("x", encoding="utf-8")
    app, c, token, runner = app_with_fakes(None)
    r = post(c, app, token, "/einrichtung/ordner", ordner=str(tmp_path / "datei"))
    assert "eine Datei, kein Ordner" in c.get(r.headers["location"]).text


def test_the_typed_value_comes_back_after_a_refusal(tmp_path):
    app, c, token, runner = app_with_fakes(None)
    r = post(c, app, token, "/einrichtung/ordner", ordner="nur-relativ")
    assert 'value="nur-relativ"' in c.get(r.headers["location"]).text


def test_set_workspace_is_refused_while_a_run_is_active(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path / "alt")
    app.state.runs = Runs(tmp_path / "alt", active=True)
    assert "nicht wechseln" in app.state.set_workspace(tmp_path / "neu")
    r = post(c, app, token, "/einrichtung/ordner", ordner=str(tmp_path / "neu"))
    assert "nicht wechseln" in c.get(r.headers["location"]).text
    assert app.state.config.workspace == tmp_path / "alt" and not (tmp_path / "neu").exists()


def test_set_workspace_replaces_the_runs_of_the_old_folder(tmp_path):
    from bam_app.web.runs import Runs as RealRuns
    app, c, token, runner = app_with_fakes(tmp_path / "alt")
    assert isinstance(app.state.runs, RealRuns) and app.state.runs.workspace == tmp_path / "alt"   # made with the folder
    old = app.state.runs = Runs(tmp_path / "alt", active=False)
    assert app.state.set_workspace(tmp_path / "neu") == ""
    assert app.state.runs is not old and isinstance(app.state.runs, RealRuns)
    assert app.state.runs.workspace == tmp_path / "neu" and app.state.config.workspace == tmp_path / "neu"
    same = app.state.runs = Runs(tmp_path / "neu", active=False)
    assert app.state.set_workspace(tmp_path / "neu") == "" and app.state.runs is same      # the same folder: kept


def test_replay_and_offline_come_only_from_the_configuration(tmp_path):
    from web_kit import make_app
    app = make_app(tmp_path, replay=tmp_path / "abspielen", offline=True)
    assert app.state.runs.replay == tmp_path / "abspielen" and app.state.runs.offline is True
    assert app.state.set_workspace(tmp_path / "anders") == ""
    assert app.state.runs.replay == tmp_path / "abspielen" and app.state.runs.offline is True
    plain = make_app(tmp_path)
    assert plain.state.runs.replay is None and plain.state.runs.offline is False
    assert make_app(None).state.runs is None


def test_the_folder_dialog_is_a_job_and_its_result_fills_the_field(tmp_path):
    chosen = str(tmp_path / "Gewählt")
    app, c, token, runner = app_with_fakes(None, {"pick_folder": {"ok": True, "path": chosen}})
    r = post(c, app, token, "/einrichtung/ordner/dialog", ordner=str(tmp_path / "Start"))
    assert r.status_code == 303 and "/einrichtung/ordner?auftrag=" in r.headers["location"]
    assert runner.calls[0][0][3:] == ["-m", "bam_app.web.pick_folder", str(tmp_path / "Start")]
    assert runner.calls[0][1] == 300.0
    html = c.get(r.headers["location"]).text
    assert f'value="{chosen}"' in html
    assert "workspace" not in settings.load()            # chosen, not yet taken


def test_a_running_folder_dialog_shows_progress_and_a_way_without_script(tmp_path):
    from bam_app.web import jobs, views_ki
    app, c, token, runner = app_with_fakes(None)
    app.state.jobs = jobs.Jobs(runner=runner, clock=app.state.jobs.clock, background=lambda w: None, python="py",
                               on_done=views_ki.remember_models(app))
    r = post(c, app, token, "/einrichtung/ordner/dialog", ordner="")
    html = c.get(r.headers["location"]).text
    assert 'class="verlauf"' in html and "data-auftrag=" in html and 'data-ziel="feld-ordner"' in html
    assert "Auswahl übernehmen" in html


def test_the_ki_step_is_the_ki_page_in_the_set_up_frame(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path, {"probe_all": probe()})
    html = c.get(url(app, "/einrichtung/ki")).text
    assert "Schritt 2 von 3" in html and "Requesty" in html and "Claude Code" in html
    assert "Später einrichten" in html and "disabled" in html            # Weiter waits for a ready provider
    assert '?zurueck=einrichtung"' in html


def test_weiter_is_enabled_when_the_chosen_provider_is_ready(tmp_path):
    settings.save({"provider": "vibe_cli"})
    app, c, token, runner = app_with_fakes(tmp_path, {"probe_all": probe(vibe_cli=("bereit", True))})
    assert f'href="{url(app, "/einrichtung/fertig")}">Weiter' not in c.get(url(app, "/einrichtung/ki")).text   # not checked yet
    c.post(url(app, "/ki/pruefen") + "?zurueck=einrichtung", data={"_csrf": token}, follow_redirects=False)  # what ki.js does
    html = c.get(url(app, "/einrichtung/ki")).text
    assert f'href="{url(app, "/einrichtung/fertig")}">Weiter' in html


def test_a_post_from_the_set_up_frame_goes_back_there(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    r = c.post(url(app, "/ki/pruefen") + "?zurueck=einrichtung", data={"_csrf": token}, follow_redirects=False)
    assert r.headers["location"] == url(app, "/einrichtung/ki")


def test_the_done_page_lists_folder_and_provider_and_offers_the_shortcut(tmp_path):
    settings.save({"provider": "api_openai", "api_openai": {"base_url": "https://router.eu.requesty.ai/v1",
                                                             "key_env": "REQUESTY_API_KEY"}})
    app, c, token, runner = app_with_fakes(tmp_path)
    html = c.get(url(app, "/einrichtung/fertig")).text
    assert str(tmp_path) in html and "Requesty" in html and "Zur Startseite" in html
    assert "Verknüpfung auf dem Desktop anlegen" in html
    r = post(c, app, token, "/einrichtung/verknuepfung")
    assert r.status_code == 303 and app.state.shortcut.created == 1
    html = c.get(r.headers["location"]).text
    assert "liegt jetzt auf dem Desktop" in html and "liegt schon auf dem Desktop" in html


def test_a_failing_shortcut_says_why(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    app.state.shortcut = Shortcut(problem="Windows PowerShell ist nicht erreichbar.")
    r = post(c, app, token, "/einrichtung/verknuepfung")
    assert "Windows PowerShell ist nicht erreichbar." in c.get(r.headers["location"]).text


def test_without_the_shortcut_module_there_is_no_button(tmp_path):
    app, c, token, runner = app_with_fakes(tmp_path)
    app.state.shortcut = False
    html = c.get(url(app, "/einrichtung/fertig")).text
    assert url(app, "/einrichtung/verknuepfung") not in html and "Verknüpfung anlegen" not in html    # (the word is also in the banner of an ended app)


def test_the_set_up_needs_the_form_token(tmp_path):
    app, c, token, runner = app_with_fakes(None)
    r = c.post(url(app, "/einrichtung/ordner"), data={"ordner": str(tmp_path / "x")}, follow_redirects=False)
    assert r.status_code == 403 and not (tmp_path / "x").exists()
