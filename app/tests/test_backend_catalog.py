import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from bam_app import backend


def test_build_catalog_from_a_checkout(root, name, tmp_path):
    clone = tmp_path / "bam-masterdata"
    v0 = clone / "bam_masterdata" / "datamodel" / "v0"
    v0.mkdir(parents=True)
    shutil.copy(root / "projects" / name / "datamodel" / "vocabularies.py", v0 / "vocabularies.py")
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    subprocess.run(["git", "-C", str(clone), "add", "."], check=True)
    subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "x"], check=True)
    target = tmp_path / "arbeitsordner"
    cat = backend.build_catalog(clone, target)
    spec = json.loads((root / "projects" / name / "spec.json").read_text(encoding="utf-8"))
    assert spec["vocabularies"][0]["code"] in {t["code"] for t in cat["types"]}
    assert len(cat["sha"]) == 40
    assert json.loads((target / "generated" / "catalog.json").read_text(encoding="utf-8"))["sha"] == cat["sha"]
    assert (target / "generated" / "CATALOG.md").is_file()


@pytest.fixture
def clone(root, name, tmp_path):
    repo = tmp_path / "bam-masterdata"
    v0 = repo / "bam_masterdata" / "datamodel" / "v0"
    v0.mkdir(parents=True)
    shutil.copy(root / "projects" / name / "datamodel" / "vocabularies.py", v0 / "vocabularies.py")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-q", "-m", "x"], check=True)
    return repo


def test_the_tools_git_calls_see_no_secrets_and_an_empty_working_directory(clone, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "geheim")
    before, real, seen = os.getcwd(), subprocess.run, []

    def recorder(*args, **kwargs):
        seen.append(({k for k in os.environ if k in ("OPENBIS_TOKEN", "ANTHROPIC_API_KEY")}, os.getcwd()))
        return real(*args, **kwargs)

    monkeypatch.setattr(backend._build_catalog.subprocess, "run", recorder)
    backend.build_catalog(clone, tmp_path / "arbeitsordner")
    assert seen and all(not keys and cwd != before for keys, cwd in seen)
    assert os.environ["OPENBIS_TOKEN"] == "geheim" and os.environ["ANTHROPIC_API_KEY"] == "geheim" and os.getcwd() == before


def test_a_relative_clone_path_works(clone, tmp_path, monkeypatch):
    monkeypatch.chdir(clone.parent)
    cat = backend.build_catalog(Path(clone.name), Path("arbeitsordner"))
    assert len(cat["sha"]) == 40 and (tmp_path / "arbeitsordner" / "generated" / "catalog.json").is_file()


def test_files_are_written_whole_and_nothing_is_left_over(clone, tmp_path):
    backend.build_catalog(clone, tmp_path / "arbeitsordner")
    out = tmp_path / "arbeitsordner" / "generated"
    assert sorted(p.name for p in out.iterdir()) == ["CATALOG.md", "catalog.json"]
    data = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
    assert data["sha"] and isinstance(data["types"], list)


def test_a_catalog_without_commit_is_an_error_and_keeps_the_old_one(clone, tmp_path, monkeypatch):
    target = tmp_path / "arbeitsordner"
    backend.build_catalog(clone, target)
    old = (target / "generated" / "catalog.json").read_bytes()
    monkeypatch.setattr(backend._build_catalog, "build", lambda repo: {"sha": "", "commit_date": "", "types": []})
    with pytest.raises(backend.ToolError):
        backend.build_catalog(clone, target)
    assert (target / "generated" / "catalog.json").read_bytes() == old


def test_tools_import_bam_masterdata_from_the_clone(tmp_path, monkeypatch):
    std = tmp_path / "std"
    (std / "bam_masterdata").mkdir(parents=True)
    monkeypatch.setattr(backend, "STANDARD_CLONE", std)
    monkeypatch.setenv("PYTHONPATH", "vorher")
    assert backend._tool_env()["PYTHONPATH"] == str(std) + os.pathsep + "vorher"
    with backend._tool_context():
        assert os.environ["PYTHONPATH"] == str(std) + os.pathsep + "vorher"
    assert os.environ["PYTHONPATH"] == "vorher"
    monkeypatch.delenv("PYTHONPATH")
    assert backend._tool_env()["PYTHONPATH"] == str(std)
    with backend._tool_context():
        assert os.environ["PYTHONPATH"] == str(std)
    assert "PYTHONPATH" not in os.environ


def test_without_a_clone_the_python_path_stays_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "STANDARD_CLONE", tmp_path / "nichts")
    monkeypatch.setenv("PYTHONPATH", "vorher")
    assert backend._tool_env()["PYTHONPATH"] == "vorher"
    with backend._tool_context():
        assert os.environ["PYTHONPATH"] == "vorher"
    monkeypatch.delenv("PYTHONPATH")
    assert "PYTHONPATH" not in backend._tool_env()
    with backend._tool_context():
        assert "PYTHONPATH" not in os.environ
