import json
import shutil

import pytest

from bam_app import tasks, tiers
from bam_app.catalog import SPECS, parts_datenmodell, parts_objektliste, parts_struktur
from bam_app.providers.fake import FakeProvider, replay
from bam_app.state import State
from bam_app.tasks import Ctx, run_task
from bam_app.workspace import Workspace


def test_every_task_has_a_tier_and_an_instruction():
    assert set(SPECS) == set(tiers.BASE)
    for task_id in list(SPECS) + ["gegenpruefung", "_regeln"]:
        text = (tasks.PROMPTS / f"{task_id}.md").read_text(encoding="utf-8")
        assert len(text) > 200, task_id
    for spec in SPECS.values():
        assert spec.outputs and spec.check is not None, spec.id


def test_every_repo_input_exists():
    from bam_app import backend

    for spec in SPECS.values():
        for item in spec.inputs:
            if item.startswith("@repo:"):
                src = item[6:].rstrip("?").partition("=")[0]
                for lang in ("", "_en"):            # "{lang}": a file per language of a project, both must be there
                    assert (backend.REPO / src.replace("{lang}", lang)).is_file(), item


def test_parts_of_struktur_follow_the_types_of_the_skeleton(tmp_path):
    out = tmp_path / "o1"
    out.mkdir()
    (out / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.X"}, {"code": "EXPERIMENTAL_STEP.Y"}]}), encoding="utf-8")
    labels, outs = [], []
    while (part := parts_struktur(tmp_path, outs)) is not None:
        labels.append(part.label)
        outs.append(out)
    assert labels == ["Varianten und Gerüst", "Objekttyp SAMPLE.X", "Objekttyp EXPERIMENTAL_STEP.Y", "Zusammenführen"]


def test_parts_of_datenmodell_and_objektliste_follow_the_design(root, name):
    pdir = root / "projects" / name
    design = json.loads((pdir / "design.json").read_text(encoding="utf-8"))
    labels, outs = [], []
    while (part := parts_datenmodell(pdir, outs)) is not None:
        labels.append(part.label)
        outs.append(pdir)
    assert labels == [f"Typ {t['code']}" for t in design["object_types"]] + ["Vokabulare"]
    labels, outs = [], []
    while (part := parts_objektliste(pdir, outs)) is not None:
        labels.append(part.label)
        outs.append(pdir)
    assert labels == ["Gerüst"] + [f"Serie {c['code']}" for c in design["layout"]["collections"]]


def test_a_large_project_fits_into_the_cap_on_parts(tmp_path):
    out = tmp_path / "o1"
    out.mkdir()
    types = [{"code": f"SAMPLE.T{i:02d}"} for i in range(30)]
    (out / "design.json").write_text(json.dumps({"object_types": types, "layout": {"collections": [{"code": f"C{i}"} for i in range(30)]}}),
                                     encoding="utf-8")
    for parts in (parts_struktur, parts_datenmodell, parts_objektliste):
        outs = []
        while parts(out, outs) is not None:
            outs.append(out)
            assert len(outs) < 100, parts.__name__
        assert len(outs) <= tasks.MAX_PARTS, (parts.__name__, len(outs))


@pytest.mark.parametrize("task_id", ["struktur", "objektliste"])
def test_replayed_fixture_passes_the_real_checks(root, name, tmp_path, task_id):
    ws = Workspace(root)
    source = tmp_path / "fertig"
    shutil.copytree(ws.project_dir(name), source)
    (source / "design.md").write_text("# Struktur\n\n| Ablaufschritt | Objekt | Sektion | Dateien |\n|---|---|---|---|\n", encoding="utf-8")
    (ws.project_dir(name) / "ablauf.md").write_text("| Nr. | Schritt |\n|---|---|\n| 01 | Einwaage / Weighing |\n", encoding="utf-8")
    (ws.project_dir(name) / "requirements.json").write_text("{}", encoding="utf-8")
    ctx = Ctx(ws=ws, name=name, provider=FakeProvider(replay(source)), state=State.new(ws.project_dir(name)))
    res = run_task(ctx, SPECS[task_id])
    assert res.ok, res.errors
    assert res.runs == 1


UNUSABLE = [
    json.dumps({"object_types": ["SAMPLE.X"]}).encode(),
    b"[1, 2]",
    json.dumps({"object_types": {"a": 1}}).encode(),
    json.dumps({"object_types": [{"name": "x"}]}).encode(),
    b"\xff\xfe",
    b"{kaputt",
]


@pytest.mark.parametrize("raw", UNUSABLE)
def test_an_unusable_skeleton_leads_to_one_complete_run(tmp_path, raw):
    out = tmp_path / "o1"
    out.mkdir()
    (out / "design.json").write_bytes(raw)
    labels, outs = [], []
    while (part := parts_struktur(tmp_path, outs)) is not None:
        labels.append(part.label)
        outs.append(out)
        assert len(outs) < 5
    assert labels == ["Varianten und Gerüst", "Vollständig ausarbeiten"]


def test_a_skeleton_with_a_byte_order_mark_is_read(tmp_path):
    out = tmp_path / "o1"
    out.mkdir()
    (out / "design.json").write_text(json.dumps({"object_types": [{"code": "A.B"}, {"code": "C.D"}]}), encoding="utf-8-sig")
    labels, outs = [], []
    while (part := parts_struktur(tmp_path, outs)) is not None:
        labels.append(part.label)
        outs.append(out)
    assert labels == ["Varianten und Gerüst", "Objekttyp A.B", "Objekttyp C.D", "Zusammenführen"]


@pytest.mark.parametrize("content", ["[]", '{"layout": "x"}', '{"object_types": "x", "layout": {"collections": 5}}'])
def test_the_other_part_functions_survive_a_strange_design(tmp_path, content):
    (tmp_path / "design.json").write_text(content, encoding="utf-8")
    for parts in (parts_datenmodell, parts_objektliste):
        outs, labels = [], []
        while (part := parts(tmp_path, outs)) is not None:
            labels.append(part.label)
            outs.append(tmp_path)
            assert len(outs) < 5
        assert labels in (["Vokabulare"], ["Gerüst"])


def test_a_type_part_of_datenmodell_says_what_to_do_without_a_new_row(tmp_path):
    (tmp_path / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.X"}]}), encoding="utf-8")
    note = parts_datenmodell(tmp_path, []).note
    assert "Steht SAMPLE.X im Abgleich (in/gap-report.md) nicht unter NEU, ändern Sie in diesem Teil nichts." in note
