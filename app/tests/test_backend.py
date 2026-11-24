import pytest

from bam_app import backend


def test_tools_are_reachable_through_the_seam(root, name):
    errors, _ = backend.check_project(root, name)
    assert errors == []
    page = backend.render_review(root, name, "prd")
    assert page.exists() and page.with_suffix(".md").exists()


def test_render_review_reports_broken_files(root, name):
    (root / "projects" / name / "design.json").write_text("{}", encoding="utf-8")
    with pytest.raises(backend.ToolError) as e:
        backend.render_review(root, name, "struktur")
    assert "variants" in str(e.value)


def test_bridge_dry_run(root, name, openbis):
    prj = backend.load_project(root, name)
    code, text = backend.bridge_run(prj, "trockenlauf", openbis)
    assert code == 0 and "Trockenlauf" in text
    assert list((prj["dir"] / "reports").glob("dryrun_*.json"))


def test_export_spec_reports_import_errors(tmp_path):
    (tmp_path / "broken.py").write_text("import does_not_exist_anywhere\n", encoding="utf-8")
    spec, err = backend.export_spec(tmp_path)
    assert spec is None and err
