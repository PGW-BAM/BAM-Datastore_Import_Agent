import json
import shutil
import subprocess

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
