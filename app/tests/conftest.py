"""Shared test setup: import paths and a throwaway workspace with the synthesis test project."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
REPO = APP.parent
for p in (APP, REPO / "tools", REPO / "tools" / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_second_project import NAME, fake_instance, make_repo  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line("markers", "browser: drives the real server in a real browser (deselect with -m \"not browser\")")


@pytest.fixture(autouse=True)
def no_real_standard_clone(tmp_path, monkeypatch):
    """The person's own checkout of bam-masterdata must never change what a test sees (PYTHONPATH of the tools)."""
    from bam_app import backend
    monkeypatch.setattr(backend, "STANDARD_CLONE", tmp_path / "kein-standard")


@pytest.fixture
def keys(monkeypatch) -> dict:
    """The key store of a test: one dict in memory behind all three hooks (read, write, delete), empty at the start.
    A test puts a key in with keys[name] = value (or settings.store_key) and reads what was stored from the dict."""
    from bam_app import settings
    store: dict = {}

    def delete(name):
        store.pop(name, None)
        return ""

    def put(name, value):
        store[name] = value
        return ""

    monkeypatch.setattr(settings, "_keyring", lambda name: store.get(name))
    monkeypatch.setattr(settings, "_keyring_set", put)
    monkeypatch.setattr(settings, "_keyring_delete", delete)
    return store


@pytest.fixture(autouse=True)
def no_real_settings_or_keys(tmp_path, monkeypatch, keys):
    """The person's own settings file and key store must never change what a test sees. A test that needs a settings
    file writes it to the path below; a test that needs a key uses the keys fixture (or replaces settings._keyring itself,
    or sets an environment variable). Nothing a test does reaches the real key store: all three hooks are in memory."""
    from bam_app import settings
    monkeypatch.setattr(settings, "FILE", tmp_path / "kein-bam_app" / "config.toml")
    # The person's own key variables (REQUESTY_API_KEY set on the machine, ...) win over the key store in api_key():
    # a test that sets one itself does so after this fixture.
    for name in [*settings.ENV_NAMES, *(n for n in os.environ if n.upper().startswith(settings.ENV_PREFIX) and "KEY" in n.upper())]:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_real_server_files(tmp_path, monkeypatch):
    """The state file and the log of the web server of this person (~/.bam_app) are never read or written by a test."""
    try:
        from bam_app.web import server
    except ImportError:            # the web extra is not installed: nothing to redirect
        return
    monkeypatch.setattr(server, "STATE_FILE", tmp_path / "kein-bam_app" / "server.json")
    monkeypatch.setattr(server, "LOG_FILE", tmp_path / "kein-bam_app" / "server.log")


@pytest.fixture
def root(tmp_path) -> Path:
    """Workspace root with projects/synthese, generated/catalog.json and schemas/. Its PRD carries the short table of
    P1-P8 that the app's PRD task writes (the fixture of the tools predates it), so a replay of it passes the check."""
    ws = make_repo(tmp_path / "ws")
    with_principles(ws / "projects" / NAME / "prd.md")
    return ws


PRINCIPLES = (APP / "bam_app" / "prompts" / "prinzipien.md").read_text(encoding="utf-8")


def with_principles(prd: Path) -> None:
    text = prd.read_text(encoding="utf-8")
    if "| P1 |" not in text:
        head, _, rest = text.partition("## 2.")
        title, _, body = rest.partition("\n")
        prd.write_text(f"{head}## 2.{title}\n\n{PRINCIPLES}{body}", encoding="utf-8")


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
