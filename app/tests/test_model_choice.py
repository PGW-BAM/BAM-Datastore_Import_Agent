"""Which model works: by the tier of the task (the default) or one tier's model for every task (settings: model_choice).

Asked for after the first real start, 2026-11-27. The limits (turns, cost, time) stay those of the task."""

from __future__ import annotations

import json

import pytest

from bam_app import settings, steps, tasks, tiers
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, TaskSpec, run_task
from bam_app.workspace import Workspace

SPEC = TaskSpec(id="prd", inputs=("prd.md",), outputs=("note.md",), check=lambda d: [])


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    (folder / "prd.md").write_text("Anweisung.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Nichts erfinden.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def write(task):
    (task.out / "note.md").write_text("ok", encoding="utf-8")


def test_the_tier_of_the_model_is_the_tasks_own_or_the_fixed_one():
    assert tiers.MODEL_CHOICES == settings.MODEL_CHOICES == ("nach_aufgabe", "leicht", "mittel", "schwer")
    for task_tier in tiers.TIERS:
        assert tiers.model_tier(task_tier, "nach_aufgabe") == task_tier
        assert tiers.model_tier(task_tier, None) == tiers.model_tier(task_tier, "unbekannt") == task_tier
        for fixed in tiers.TIERS:
            assert tiers.model_tier(task_tier, fixed) == fixed


def test_a_fixed_choice_changes_the_model_and_not_the_limits(root, name):
    ws = Workspace(root)
    for choice, model in (("nach_aufgabe", "mittel"), ("leicht", "leicht"), ("schwer", "schwer")):
        ctx = Ctx(ws=ws, name=name, provider=FakeProvider(write), state=State.new(ws.project_dir(name)), model_choice=choice)
        assert run_task(ctx, SPEC).ok
        task = ctx.provider.calls[0]
        assert (task.tier, task.max_turns, task.max_cost, task.time_limit) == (model, 30, 2.0, 900), choice
        run = json.loads((task.workdir / "lauf.json").read_text(encoding="utf-8"))
        assert (run["tier"], run["model_tier"]) == ("mittel", model)       # the task's tier stays what the page shows


def test_the_setting_is_read_checked_and_saved():
    assert "model_choice" not in settings.load()
    assert settings.save({"model_choice": "schwer"}) == [] and settings.load()["model_choice"] == "schwer"
    assert settings.save({"model_choice": "riesig"}) != [] and settings.load()["model_choice"] == "schwer"
    assert settings.save({"model_choice": None}) == [] and "model_choice" not in settings.load()
    settings.FILE.write_text('model_choice = "riesig"\n', encoding="utf-8")
    assert "model_choice" not in settings.load() and any("model_choice" in p for p in settings.problems())


def test_a_flow_takes_the_choice_from_the_settings(root, name, monkeypatch):
    seen = {}
    monkeypatch.setattr(tasks, "Ctx", lambda **kw: seen.update(kw) or (_ for _ in ()).throw(RuntimeError("genug")))
    for saved, expected in ((None, "nach_aufgabe"), ("leicht", "leicht")):
        settings.save({"model_choice": saved})
        with pytest.raises(RuntimeError):
            steps.open_flow(Workspace(root), name, FakeProvider(write), user="x")
        assert seen["model_choice"] == expected
    with pytest.raises(RuntimeError):
        steps.open_flow(Workspace(root), name, FakeProvider(write), user="x", model_choice="schwer")
    assert seen["model_choice"] == "schwer"


# --- the page ----------------------------------------------------------------------------------------------------

def test_the_page_offers_the_choice_and_saves_it(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from web_fakes import app_with_fakes
    from web_kit import url
    app, c, token, _runner = app_with_fakes(tmp_path, {})
    html = c.get(url(app, "/ki")).text
    section = html[html.index('id="karte-modellwahl"'):]
    assert section.count('type="radio"') == 4 and "Je nach Aufgabe (empfohlen)" in section and "Immer das starke Modell" in section
    assert 'value="nach_aufgabe" checked' in section and "knopf-haupt" not in section
    r = c.post(url(app, "/ki/modellwahl"), data={"_csrf": token, "modellwahl": "schwer"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#karte-modellwahl")
    assert settings.load()["model_choice"] == "schwer"
    html = c.get(r.headers["location"]).text
    assert "Die Modellwahl ist gespeichert" in html and 'value="schwer" checked' in html and 'value="nach_aufgabe" checked' not in html
    r = c.post(url(app, "/ki/modellwahl"), data={"_csrf": token, "modellwahl": "riesig"}, follow_redirects=False)
    assert settings.load()["model_choice"] == "schwer" and "kennt die App nicht" in c.get(r.headers["location"]).text
    assert c.post(url(app, "/ki/modellwahl"), data={"modellwahl": "leicht"}, follow_redirects=False).status_code == 403
    setup = c.get(url(app, "/einrichtung/ki")).text
    assert 'id="karte-modellwahl"' in setup and f'action="{url(app, "/ki/modellwahl")}?zurueck=einrichtung"' in setup
