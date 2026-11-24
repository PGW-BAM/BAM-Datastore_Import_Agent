import json
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from bam_app import backend, standard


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
                       "changed": [{"code": "SAMPLE", "added": ["prop ALIAS|||0"], "removed": []}],
                       "properties_added": ["ALIAS"]}
    (tmp_path / "design.json").write_text(json.dumps({"object_types": [{"code": "SAMPLE.BATCH", "parent_class": "Sample"}],
                                                       "vocabularies": [], "reused_types": ["SAMPLE"]}), encoding="utf-8")
    (tmp_path / "gap-report.md").write_text("| `GONE` | Typ | a.py:1 | vorhanden | |", encoding="utf-8")
    assert standard.touches(changes, tmp_path) == {"now_in_standard": ["SAMPLE.BATCH"], "used_changed": ["GONE", "SAMPLE"]}
    assert standard.touches({"added": ["OTHER.NEW"], "removed": [], "changed": []}, tmp_path) == {"now_in_standard": [], "used_changed": []}


def test_age():
    now = datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc)
    assert standard.age((now - timedelta(hours=2)).isoformat(), now) == 7200


# ---- the review of the first version -----------------------------------------------------------------------

VOC_FILE = "bam_masterdata/datamodel/v0/vocabularies.py"


def head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()


def test_a_branch_that_is_gone_upstream_is_not_replaced_by_the_local_one(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    standard.update(ws, clone=clone, url=str(origin))
    commit_change(origin)
    git(origin, "branch", "-m", "main", "develop")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert not up.fresh and up.kind == "ref" and "main" in up.reason


def test_a_tag_that_moved_upstream_is_followed(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    git(origin, "tag", "v1")
    first = standard.update(ws, clone=clone, ref="v1", url=str(origin))
    commit_change(origin)
    git(origin, "tag", "-f", "v1")
    up = standard.update(ws, clone=clone, ref="v1", url=str(origin))
    assert up.fresh and up.sha == head(origin) != first.sha


def test_local_changes_in_the_clone_are_thrown_away(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    standard.update(ws, clone=clone, url=str(origin))
    (origin / VOC_FILE).write_text("# oben\n", encoding="utf-8")
    git(origin, "commit", "-qam", "second")
    (clone / VOC_FILE).write_text("# lokal\n", encoding="utf-8")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert up.fresh and up.sha == head(origin) and (clone / VOC_FILE).read_text(encoding="utf-8") == "# oben\n"


def test_an_untracked_file_that_upstream_adds_does_not_block(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    standard.update(ws, clone=clone, url=str(origin))
    (clone / "bam_masterdata" / "_version.py").write_text("v = 'lokal'\n", encoding="utf-8")
    (origin / "bam_masterdata" / "_version.py").write_text("v = 'oben'\n", encoding="utf-8")
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "second")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert up.fresh and up.sha == head(origin)
    assert (clone / "bam_masterdata" / "_version.py").read_text(encoding="utf-8") == "v = 'oben'\n"


def test_another_url_with_the_same_clone(origin, tmp_path):
    other = tmp_path / "other"
    shutil.copytree(origin, other)
    commit_change(other)
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    standard.update(ws, clone=clone, url=str(origin))
    up = standard.update(ws, clone=clone, url=str(other))
    assert up.fresh and up.sha == head(other)


@pytest.mark.parametrize("with_clone", [True, False])
def test_git_missing_is_a_reason_not_an_exception(origin, tmp_path, monkeypatch, with_clone):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    if with_clone:
        standard.update(ws, clone=clone, url=str(origin))
    monkeypatch.setattr(standard, "GIT", ["git-gibt-es-nicht"])
    up = standard.update(ws, clone=clone, url=str(origin))
    assert not up.fresh and up.kind == "git" and "Git ist auf diesem Rechner nicht installiert" in up.reason


@pytest.mark.parametrize("broken", ["empty_git", "file"])
def test_a_broken_clone_is_set_aside_and_made_anew(origin, tmp_path, broken):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    if broken == "empty_git":
        (clone / ".git").mkdir(parents=True)
    else:
        clone.write_text("x", encoding="utf-8")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert up.fresh and up.sha == head(origin)
    assert list(tmp_path.glob("clone.kaputt-*"))


def test_a_corrupt_catalog_is_rebuilt(origin, tmp_path):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    standard.update(ws, clone=clone, url=str(origin))
    (ws / "generated" / "catalog.json").write_text('{"sha": "ab', encoding="utf-8")
    up = standard.update(ws, clone=clone, url=str(origin))
    assert up.fresh and up.rebuilt
    assert json.loads((ws / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == up.sha


def test_a_new_commit_that_cannot_be_parsed_leaves_clone_and_catalog_at_the_last_good_state(origin, tmp_path):
    ws, clone, state = tmp_path / "arbeitsordner", tmp_path / "clone", {"bad": False}

    def build(c, r):
        if state["bad"]:
            raise SyntaxError("x")
        return backend.build_catalog(c, r)

    first = standard.update(ws, clone=clone, url=str(origin), build=build)
    state["bad"] = True
    commit_change(origin)
    for _ in range(2):
        up = standard.update(ws, clone=clone, url=str(origin), build=build)
        assert not up.fresh and up.kind == "build" and up.reason and "SyntaxError" in up.detail
        assert json.loads((ws / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == first.sha
        assert head(clone) == first.sha


def test_no_connection_but_an_older_clone_gives_a_new_workspace_a_catalog(origin, tmp_path):
    clone = tmp_path / "clone"
    first = standard.update(tmp_path / "ws_a", clone=clone, url=str(origin))
    origin.rename(tmp_path / "weg")
    up = standard.update(tmp_path / "ws_b", clone=clone, url=str(origin))
    assert not up.fresh and up.kind == "network" and up.rebuilt
    assert json.loads((tmp_path / "ws_b" / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == first.sha


@pytest.mark.parametrize("ref", ["--orphan=x", "mit leerzeichen"])
def test_a_ref_that_is_no_name_is_refused_before_git_is_asked(origin, tmp_path, ref):
    clone = tmp_path / "clone"
    up = standard.update(tmp_path / "arbeitsordner", clone=clone, ref=ref, url=str(origin))
    assert not up.fresh and up.kind == "ref" and not clone.exists()


def test_a_fresh_lock_means_busy_and_a_stale_one_is_taken_over(origin, tmp_path, monkeypatch):
    ws, clone = tmp_path / "arbeitsordner", tmp_path / "clone"
    lock = tmp_path / "clone.lock"
    lock.write_text("1", encoding="utf-8")
    monkeypatch.setattr(standard, "LOCK_WAIT", 0.5)
    up = standard.update(ws, clone=clone, url=str(origin))
    assert not up.fresh and up.kind == "busy" and up.reason and lock.exists()
    old = time.time() - 7200
    os.utime(lock, (old, old))
    up = standard.update(ws, clone=clone, url=str(origin))
    assert up.fresh and not lock.exists()


def test_git_gets_no_secrets_and_never_asks(origin, tmp_path, monkeypatch):
    for key, value in (("OPENBIS_TOKEN", "a"), ("ANTHROPIC_API_KEY", "b"), ("INTERN_KEY", "c"), ("HTTPS_PROXY", "http://proxy.example:3128")):
        monkeypatch.setenv(key, value)
    real, calls = subprocess.run, []

    def recorder(*args, **kwargs):
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(standard.subprocess, "run", recorder)
    up = standard.update(tmp_path / "arbeitsordner", clone=tmp_path / "clone", url=str(origin), build=lambda c, r: None)
    assert up.fresh and calls
    for kw in calls:
        assert not {"OPENBIS_TOKEN", "ANTHROPIC_API_KEY", "INTERN_KEY"} & set(kw["env"])
        assert kw["env"]["HTTPS_PROXY"] == "http://proxy.example:3128" and kw["env"]["GIT_TERMINAL_PROMPT"] == "0"
        assert kw["stdin"] is subprocess.DEVNULL


def test_an_unknown_ref_on_the_first_update_leaves_no_catalog(origin, tmp_path):
    ws = tmp_path / "arbeitsordner"
    up = standard.update(ws, clone=tmp_path / "clone", ref="v9.9.9", url=str(origin))
    assert not up.fresh and not (ws / "generated" / "catalog.json").exists()


def test_odd_characters_in_the_path(origin, tmp_path):
    clone = tmp_path / "Ordner mit ä ö und Ł" / "clone ü"
    up = standard.update(tmp_path / "arbeitsordner", clone=clone, url=str(origin))
    assert up.fresh and up.sha == head(origin)
    bad = standard.update(tmp_path / "ws2", clone=tmp_path / "Ł ä" / "clone", url=str(tmp_path / "gibt es nicht ü"))
    assert not bad.fresh and isinstance(bad.reason, str) and bad.reason and isinstance(bad.detail, str)


def test_age_of_nothing_is_infinite():
    assert standard.age("") == standard.age(None) == standard.age("kein Datum") == float("inf")


def test_touches_reads_a_bom_and_survives_a_broken_file(tmp_path):
    changes = {"added": ["SAMPLE.BATCH"], "removed": [], "changed": [], "properties_added": []}
    data = json.dumps({"object_types": [{"code": "SAMPLE.BATCH", "properties": []}], "vocabularies": []})
    (tmp_path / "design.json").write_bytes(b"\xef\xbb\xbf" + data.encode("utf-8"))
    assert standard.touches(changes, tmp_path) == {"now_in_standard": ["SAMPLE.BATCH"], "used_changed": []}
    (tmp_path / "design.json").write_text("{kaputt", encoding="utf-8")
    assert standard.touches(changes, tmp_path) == {"now_in_standard": [], "used_changed": []}


def cat(*types):
    return {"types": list(types)}


def test_what_the_comparison_sees():
    parent_old = {"code": "PARENT", "properties": [{"code": "A", "data_type": "VARCHAR"}], "terms": []}
    child_old = {"code": "CHILD", "properties": [], "inherited_properties": [{"code": "A", "data_type": "VARCHAR", "from": "PARENT"}], "terms": []}
    parent_new = {**parent_old, "properties": parent_old["properties"] + [{"code": "NEU", "data_type": "VARCHAR"}]}
    child_new = {**child_old, "inherited_properties": child_old["inherited_properties"] + [{"code": "NEU", "data_type": "VARCHAR", "from": "PARENT"}]}
    changes = standard.diff(standard.index(cat(parent_old, child_old)), standard.index(cat(parent_new, child_new)))
    assert {c["code"] for c in changes["changed"]} == {"PARENT", "CHILD"}
    typed = {"code": "T", "properties": [{"code": "P", "data_type": "VARCHAR", "mandatory": False}], "terms": []}
    controlled = {"code": "T", "properties": [{"code": "P", "data_type": "CONTROLLEDVOCABULARY", "vocabulary_code": "LEVEL", "mandatory": False}], "terms": []}
    mandatory = {"code": "T", "properties": [{"code": "P", "data_type": "VARCHAR", "mandatory": True}], "terms": []}
    assert [c["code"] for c in standard.diff(standard.index(cat(typed)), standard.index(cat(controlled)))["changed"]] == ["T"]
    assert [c["code"] for c in standard.diff(standard.index(cat(typed)), standard.index(cat(mandatory)))["changed"]] == ["T"]
    assert standard.diff(standard.index(cat(typed)), standard.index(cat(typed)))["changed"] == []


def test_a_property_the_project_plans_is_now_in_the_standard(tmp_path):
    design = {"object_types": [{"code": "FATIGUE.TEST", "parent_class": "Sample",
                                "properties": [{"code": "FATIGUE.LOAD_LEVEL", "data_type": "VARCHAR"}]}], "vocabularies": []}
    (tmp_path / "design.json").write_text(json.dumps(design), encoding="utf-8")
    old = cat({"code": "SOMETHING", "properties": [], "terms": []})
    new = cat({"code": "SOMETHING", "properties": [{"code": "FATIGUE.LOAD_LEVEL", "data_type": "VARCHAR"}], "terms": []})
    changes = standard.diff(standard.index(old), standard.index(new))
    assert standard.touches(changes, tmp_path)["now_in_standard"] == ["FATIGUE.LOAD_LEVEL"]


def test_two_updates_at_the_same_time_do_not_break_each_other(origin, tmp_path):
    clone = tmp_path / "clone"
    standard.update(tmp_path / "ws0", clone=clone, url=str(origin))
    commit_change(origin)
    results = []
    threads = [threading.Thread(target=lambda n=n: results.append(standard.update(tmp_path / f"ws{n}", clone=clone, url=str(origin))))
               for n in (1, 2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 2 and all(r.fresh or r.kind == "busy" for r in results)
    assert standard.update(tmp_path / "ws3", clone=clone, url=str(origin)).fresh
