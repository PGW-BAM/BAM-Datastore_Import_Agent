def test_package_and_fixture(root, name):
    import bam_app

    assert bam_app.__version__ == "0.1.0"
    assert (root / "projects" / name / "project.yaml").exists()
