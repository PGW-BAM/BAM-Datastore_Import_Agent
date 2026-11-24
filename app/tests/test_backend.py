from pathlib import Path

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


def test_export_spec_failure_is_a_reason_not_a_crash(tmp_path):
    (tmp_path / "broken.py").write_text("import does_not_exist_anywhere\n", encoding="utf-8")
    spec, err = backend.export_spec(tmp_path)
    assert spec is None and ("does_not_exist_anywhere" in err or "bam_masterdata" in err)


def test_export_spec_names_the_broken_module(tmp_path):
    pytest.importorskip("bam_masterdata")
    (tmp_path / "broken.py").write_text("import does_not_exist_anywhere\n", encoding="utf-8")
    spec, err = backend.export_spec(tmp_path)
    assert spec is None and "does_not_exist_anywhere" in err


def test_unknown_view_and_bad_names_are_tool_errors(root, name):
    with pytest.raises(backend.ToolError, match="Prüfseite"):
        backend.render_review(root, name, "bogus")
    for bad in ("../x", "-h", "", "a/b", ".hidden"):
        with pytest.raises(backend.ToolError):
            backend.render_review(root, bad, "prd")
        with pytest.raises(backend.ToolError):
            backend.check_project(root, bad)


def test_build_request_writes_the_package_and_fails_as_tool_error(root, name):
    r = backend.build_request(root, name, with_tools=False)
    assert r["new_types"] and (root / "projects" / name / "request" / "issue.md").is_file()
    with pytest.raises(backend.ToolError):
        backend.build_request(root, "gibt_es_nicht", with_tools=False)


def test_creating_without_yes_declines_instead_of_asking_the_console(root, name, openbis):
    prj = backend.load_project(root, name)
    code, text = backend.bridge_run(prj, "anlegen", openbis)
    assert code == 1 and "Abgebrochen" in text
    assert "/TEST_SPACE/AG_NANO/AG-01" not in openbis.samples
    code, _ = backend.bridge_run(prj, "anlegen", openbis, yes=True)
    assert code == 0 and "/TEST_SPACE/AG_NANO/AG-01" in openbis.samples


def test_checker_without_the_command_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert backend.checker(tmp_path, tmp_path / "scratch")["ran"] is False


def test_stdout_is_restored_and_calls_do_not_mix(root, name):
    import sys
    import threading

    before, errors = sys.stdout, []

    def work():
        try:
            backend.render_review(root, name, "prd")
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and sys.stdout is before


def test_schema_errors_of_a_plain_dict():
    assert backend.schema_errors({"name": "x"}, "project")            # required fields missing


def test_tests_never_see_the_real_clone(tmp_path):
    assert backend.STANDARD_CLONE != Path.home() / ".bam_app" / "bam-masterdata"
    assert tmp_path in backend.STANDARD_CLONE.parents and not backend.STANDARD_CLONE.exists()


def _checker_with_log(tmp_path, monkeypatch, log):
    def fake(dm, out):
        if log is not None:
            (out / "checker.log").write_text(log, encoding="utf-8")
        return {"ran": True, "errors": 0, "warnings": 0, "warning_texts": []}

    monkeypatch.setattr(backend._build_request, "run_tools", fake)
    return backend.checker(tmp_path / "dm", tmp_path / "scratch")


def test_a_checker_that_crashed_did_not_run(tmp_path, monkeypatch):
    log = "Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\nImportError: cannot import name 'Foo'\n\n"
    res = _checker_with_log(tmp_path, monkeypatch, log)
    assert res["ran"] is False and res["reason"] == "ImportError: cannot import name 'Foo'"


@pytest.mark.parametrize("log", ["", "  \n", None])
def test_a_checker_without_a_log_did_not_run(tmp_path, monkeypatch, log):
    res = _checker_with_log(tmp_path, monkeypatch, log)
    assert res["ran"] is False and res["reason"] == "kein Protokoll"


def test_a_checker_with_a_normal_log_is_unchanged(tmp_path, monkeypatch):
    assert _checker_with_log(tmp_path, monkeypatch, "all good\n") == {"ran": True, "errors": 0, "warnings": 0, "warning_texts": []}
