import os

import pytest

from bam_app.providers.base import Task, write_log


def make(tmp_path):
    work = tmp_path / "work"
    (work / "out").mkdir(parents=True)
    (work / "AUFGABE.md").write_text("x", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md",), tier="mittel",
                max_turns=30, max_cost=2.0, time_limit=60)


def test_writes_and_replaces(tmp_path):
    task = make(tmp_path)
    assert write_log(task, "eins").read_text(encoding="utf-8") == "eins"
    assert write_log(task, "zwei") == task.workdir / "anbieter.json"
    assert (task.workdir / "anbieter.json").read_text(encoding="utf-8") == "zwei"


def test_a_folder_under_the_name_is_replaced(tmp_path):
    task = make(tmp_path)
    (task.workdir / "anbieter.json" / "sub").mkdir(parents=True)
    assert write_log(task, "ok").read_text(encoding="utf-8") == "ok"


def test_hard_link_is_not_written_through(tmp_path):
    task = make(tmp_path)
    outside = tmp_path / "fremd.txt"
    outside.write_text("unberührt", encoding="utf-8")
    try:
        os.link(outside, task.workdir / "anbieter.json")
    except OSError:
        pytest.skip("hard links are not available here")
    write_log(task, "protokoll")
    assert outside.read_text(encoding="utf-8") == "unberührt"
    assert (task.workdir / "anbieter.json").read_text(encoding="utf-8") == "protokoll"


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions")
def test_junction_is_removed_not_followed(tmp_path):
    import _winapi

    task = make(tmp_path)
    outside = tmp_path / "fremd"
    outside.mkdir()
    (outside / "bleibt.txt").write_text("unberührt", encoding="utf-8")
    _winapi.CreateJunction(str(outside), str(task.workdir / "anbieter.json"))
    write_log(task, "protokoll")
    assert sorted(os.listdir(outside)) == ["bleibt.txt"]
    assert (task.workdir / "anbieter.json").is_file()
