import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from bam_app import standard


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
                   check=True, capture_output=True)


@pytest.fixture
def origin(root, name, tmp_path):
    """A local repository that plays GitHub."""
    repo = tmp_path / "origin"
    v0 = repo / "bam_masterdata" / "datamodel" / "v0"
    v0.mkdir(parents=True)
    shutil.copy(root / "projects" / name / "datamodel" / "vocabularies.py", v0 / "vocabularies.py")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "first")
    return repo


def commit_change(origin):
    (origin / "bam_masterdata" / "datamodel" / "v0" / "more.py").write_text("X = 1\n", encoding="utf-8")
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "second")


def test_first_update_clones_and_builds(origin, tmp_path):
    ws = tmp_path / "arbeitsordner"
    up = standard.update(ws, clone=tmp_path / "clone", ref="main", url=str(origin))
    assert up.fresh and up.rebuilt and len(up.sha) == 40 and up.ref == "main"
    assert json.loads((ws / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == up.sha
    assert standard.age(up.checked_at) < 60


def test_unchanged_commit_builds_nothing(origin, tmp_path):
    ws, clone, built = tmp_path / "arbeitsordner", tmp_path / "clone", []
    standard.update(ws, clone=clone, url=str(origin))
    up = standard.update(ws, clone=clone, url=str(origin), build=lambda c, r: built.append(1))
    assert up.fresh and not up.rebuilt and built == []


def test_new_commit_is_fetched_and_rebuilt(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    first = standard.update(ws, clone=clone, url=str(origin))
    commit_change(origin)
    second = standard.update(ws, clone=clone, url=str(origin))
    assert second.rebuilt and second.sha != first.sha


def test_without_connection_the_old_state_stays(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    first = standard.update(ws, clone=clone, url=str(origin))
    origin.rename(tmp_path / "weg")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert not up.fresh and up.sha == first.sha and up.reason and up.checked_at == ""


def test_no_clone_and_no_connection(tmp_path):
    up = standard.update(tmp_path / "arbeitsordner", clone=tmp_path / "clone", url=str(tmp_path / "gibt_es_nicht"))
    assert not up.fresh and up.sha == "" and up.reason


def test_unknown_ref(origin, tmp_path):
    up = standard.update(tmp_path / "arbeitsordner", clone=tmp_path / "clone", ref="v9.9.9", url=str(origin))
    assert not up.fresh and "v9.9.9" in up.reason


def test_index_diff_and_what_touches_a_project(tmp_path):
    old = {"types": [{"code": "SAMPLE", "properties": [{"code": "$NAME"}], "terms": []},
                     {"code": "LEVEL", "properties": [], "terms": [{"code": "LOW"}]},
                     {"code": "GONE", "properties": [], "terms": []},
                     {"code": None, "properties": [], "terms": []}]}
    new = {"types": [{"code": "SAMPLE", "properties": [{"code": "$NAME"}, {"code": "ALIAS"}], "terms": []},
                     {"code": "LEVEL", "properties": [], "terms": [{"code": "LOW"}]},
                     {"code": "SAMPLE.BATCH", "properties": [], "terms": []},
                     {"code": "OTHER.NEW", "properties": [], "terms": []}]}
    changes = standard.diff(standard.index(old), standard.index(new))
    assert changes == {"added": ["OTHER.NEW", "SAMPLE.BATCH"], "removed": ["GONE"],
                       "changed": [{"code": "SAMPLE", "added": ["ALIAS"], "removed": []}]}
    (tmp_path / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.BATCH", "parent_class": "Sample"}],
                                                       "vocabularies": [], "reused_types": ["SAMPLE"]}), encoding="utf-8")
    (tmp_path / "gap-report.md").write_text("| `GONE` | Typ | a.py:1 | vorhanden | |", encoding="utf-8")
    assert standard.touches(changes, tmp_path) == {"now_in_standard": ["SAMPLE.BATCH"], "used_changed": ["GONE", "SAMPLE"]}
    assert standard.touches({"added": ["OTHER.NEW"], "removed": [], "changed": []}, tmp_path) == {"now_in_standard": [], "used_changed": []}


def test_age():
    now = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
    assert standard.age((now - timedelta(hours=2)).isoformat(), now) == 7200


def test_ensure_installed_installs_the_clone_when_it_is_not_the_one_in_use(tmp_path, monkeypatch):
    calls = []

    class Done:
        returncode, stderr, stdout = 0, "", ""

    monkeypatch.setattr(standard.importlib.util, "find_spec", lambda n: None)
    assert standard.ensure_installed(tmp_path, run=lambda cmd, **kw: calls.append(cmd) or Done()) == ""
    assert calls[0][-3:] == ["-e", str(tmp_path), "pybis==1.37.4"]
