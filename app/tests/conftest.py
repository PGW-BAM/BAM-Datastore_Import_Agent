"""Shared test setup: import paths and a throwaway workspace with the synthesis test project."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
for p in (APP, REPO / "tools", REPO / "tools" / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_second_project import NAME, fake_instance, make_repo  # noqa: E402


@pytest.fixture(autouse=True)
def no_real_standard_clone(tmp_path, monkeypatch):
    """The person's own checkout of bam-masterdata must never change what a test sees (PYTHONPATH of the tools)."""
    from bam_app import backend
    monkeypatch.setattr(backend, "STANDARD_CLONE", tmp_path / "kein-standard")


@pytest.fixture(autouse=True)
def no_real_settings_or_keys(tmp_path, monkeypatch):
    """The person's own settings file and key store must never change what a test sees. A test that needs a settings
    file writes it to the path below; a test that needs a key replaces settings._keyring or sets an environment variable."""
    from bam_app import settings
    monkeypatch.setattr(settings, "FILE", tmp_path / "kein-bam_app" / "config.toml")
    monkeypatch.setattr(settings, "_keyring", lambda name: None)


@pytest.fixture
def root(tmp_path) -> Path:
    """Workspace root with projects/synthese, generated/catalog.json and schemas/."""
    return make_repo(tmp_path / "ws")


@pytest.fixture
def name() -> str:
    return NAME


@pytest.fixture
def openbis(root):
    """A fake openBIS that already has the requested types and the inventory objects."""
    return fake_instance(root)


@pytest.fixture
def openbis_fake(openbis):
    return openbis
