"""The app compares the export with the standard itself; a model only chooses. And an inventory project that the
instance does not have stops step 3 with the near names (it was "/BAM_EQUIPMENT/7_2_EQUIPMENT_OPEN", the instance has
"/BAM_EQUIPMENT/7.2_EQUIPMENT_OPEN": openBIS answered with nothing and the design had no device)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import kit

from bam_app import inventar, steps
from bam_app.state import State

CATALOG = {"types": [
    {"root": "ObjectType", "code": "INSTRUMENT.CAMERA", "defs": {"description": "Camera//Kamera"},
     "properties": [{"code": "NAME"}, {"code": "LENS"}], "inherited_properties": [{"code": "SERIAL"}]},
    {"root": "ObjectType", "code": "WELD", "defs": {"description": "Weld"}, "properties": [{"code": "FAT"}],
     "inherited_properties": []},
    {"root": "ObjectType", "code": "SPECIMEN", "defs": {}, "properties": [], "inherited_properties": []},
    {"root": "VocabularyType", "code": "FAT_CLASS", "defs": {}, "terms": [{"code": "C56"}, {"code": "B90"}]},
]}
INV = {"instance": "https://x.example", "collected": "2026-11-30T11:50:27+00:00", "server": {"openbis-version": "20.10"},
       "read_projects": ["/S/OWN", "/EQ/7.2_OPEN"], "projects": ["/EQ/7.2_OPEN", "/EQ/7.3_OPEN"],
       "objectTypes": [{"code": "INSTRUMENT.CAMERA", "properties": [{"code": "NAME"}, {"code": "LENS"}, {"code": "SERIAL"}]},
                       {"code": "WELD", "properties": []}, {"code": "OLD_THING", "description": "alt | mit Strich"}],
       "vocabularies": [{"code": "FAT_CLASS", "terms": ["C56"]}, {"code": "$INTERNAL", "terms": []}],
       "collectionTypes": [], "datasetTypes": [],
       "objects": [{"identifier": "/EQ/7.2_OPEN/CAM1", "type": "INSTRUMENT.CAMERA", "name": "Kamera 1"},
                   {"identifier": "/S/OWN/S1", "type": "SPECIMEN", "name": None}],
       "collections": [{"identifier": "/S/OWN/SERIE_1", "type": "COLLECTION"}]}


def row(text: str, code: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(f"| `{code}` |"))


def test_every_type_of_the_standard_gets_its_state_on_the_instance():
    text = inventar.digest(INV, CATALOG, "/s/own")
    assert "| vorhanden | 3/3 |" in row(text, "INSTRUMENT.CAMERA")               # inherited fields count
    assert "| veraltet | 1/0 | FAT |" in row(text, "WELD")
    assert "| fehlt |" in row(text, "SPECIMEN")
    assert "| veraltet | 2/1 | B90 |" in row(text, "FAT_CLASS")
    assert "alt / mit Strich" in row(text, "OLD_THING") and "$INTERNAL" not in text


def test_devices_and_own_codes_are_listed_apart():
    text = inventar.digest(INV, CATALOG, "/S/OWN")
    devices, own = text.split("## Objekte")[1].split("## Im eigenen Projekt")
    assert "/EQ/7.2_OPEN/CAM1" in devices and "Kamera 1" in devices and "/S/OWN/S1" not in devices
    assert "/S/OWN/SERIE_1" in own and "/S/OWN/S1" in own
    assert "Auf der Instanz nicht vorhanden" in text and "/S/OWN" in text.split("## Typen")[0]


def test_missing_projects_and_their_near_names():
    inv = {**INV, "read_projects": ["/EQ/7_2_OPEN", "/eq/7.2_open"]}
    assert inventar.missing_projects(inv) == ["/EQ/7_2_OPEN"]
    assert inventar.similar_projects("/EQ/7_2_OPEN", inv)[0] == "/EQ/7.2_OPEN"


def flow(root, inv: dict):
    ws = kit.new_project(root)
    prj = ws.load(kit.NEW)
    prj["inventory"].write_text(json.dumps(inv), encoding="utf-8")
    pdir = ws.project_dir(kit.NEW)
    f = SimpleNamespace(ctx=SimpleNamespace(state=State.new(pdir), ws=ws, name=kit.NEW, pdir=pdir), session=None)
    return f, prj


def test_an_inventory_project_the_instance_lacks_stops_with_the_near_name(root):
    f, prj = flow(root, {})
    own = f"/{prj['cfg']['space']}/{prj['cfg']['project']}"
    inv = {**INV, "read_projects": [own, "/EQ/7_2_OPEN"]}          # the own project may be missing: it comes in step 8
    prj["inventory"].write_text(json.dumps(inv), encoding="utf-8")
    stop = steps._digest(f, prj)
    assert stop.kind == "fehler" and "/EQ/7_2_OPEN" in stop.text and "/EQ/7.2_OPEN" in stop.text
    assert own not in stop.text and "project.yaml" in stop.text
    assert not (f.ctx.pdir / "inventar_kurz.md").exists()


def test_the_overview_is_written_for_the_task(root):
    f, prj = flow(root, {})
    own = f"/{prj['cfg']['space']}/{prj['cfg']['project']}"
    prj["inventory"].write_text(json.dumps({**INV, "read_projects": [own, "/EQ/7.2_OPEN"]}), encoding="utf-8")
    assert steps._digest(f, prj) is None
    text = (f.ctx.pdir / "inventar_kurz.md").read_text(encoding="utf-8")
    assert text.startswith("# Ist-Stand der Instanz") and "## Typen des Standards auf der Instanz" in text
    assert steps.SPECS["inventar_auswertung"].inputs == ("prd.md", "inventar_kurz.md")
