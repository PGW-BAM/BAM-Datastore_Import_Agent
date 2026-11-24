import json
import os
from pathlib import Path

import pytest

from bam_app import backend, validators
from bam_app.validators import RunDirs, declarative

FIXTURE = Path(__file__).resolve().parents[2] / "tools" / "tests" / "fixtures" / "synthese" / "datamodel"

HEAD = ("from bam_masterdata.datamodel.v0.object_types import Sample\n"
        "from bam_masterdata.metadata.definitions import ObjectTypeDef, PropertyTypeAssignment\n\n\n")
GOOD_CLASS = ("class X(Sample):\n    defs = ObjectTypeDef(code=\"SAMPLE.X\", description=\"a//b\")\n"
              "    f = PropertyTypeAssignment(code=\"A.B\", mandatory=False, units=[1, -2])\n")


@pytest.fixture
def d(root, name, tmp_path):
    out = tmp_path / "work" / "out"
    (out / "datamodel").mkdir(parents=True)
    return RunDirs(pdir=root / "projects" / name, work=tmp_path / "work", out=out)


def write(tmp_path, text):
    path = tmp_path / "m.py"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("fname", ["object_types.py", "vocabularies.py"])
def test_the_fixture_modules_are_declarative(fname):
    assert declarative(FIXTURE / fname) == []


def test_a_plain_good_module_passes(tmp_path):
    assert declarative(write(tmp_path, '"""doc"""\n\n' + HEAD + GOOD_CLASS)) == []


BAD = {
    "import os": "import os\n",
    "from os import system": "from os import system\n",
    "star import": "from bam_masterdata.metadata.definitions import *\n",
    "module-level call": HEAD + 'print("x")\n',
    "module-level assignment": HEAD + "x = 1\n",
    "function": HEAD + "def f():\n    return 1\n",
    "method": HEAD + "class X(Sample):\n    def m(self):\n        return 1\n",
    "open call": HEAD + "class X(Sample):\n    x = open('f').read()\n",
    "eval call": HEAD + "class X(Sample):\n    x = eval('1')\n",
    "environ argument": "import os\n" + HEAD + "class X(Sample):\n    x = PropertyTypeAssignment(code=os.environ['X'])\n",
    "f-string": HEAD + "class X(Sample):\n    x = PropertyTypeAssignment(code=f'{1}')\n",
    "decorator": HEAD + "@dec\nclass X(Sample):\n    pass\n",
    "foreign base": HEAD + "class X(object):\n    pass\n",
    "relative import": "from . import x\n",
}


@pytest.mark.parametrize("text", list(BAD.values()), ids=list(BAD))
def test_everything_else_is_rejected_with_a_line_number(tmp_path, text):
    errors = declarative(write(tmp_path, text))
    assert errors and any("Zeile" in e for e in errors), errors


def test_invalid_python_is_rejected(tmp_path):
    errors = declarative(write(tmp_path, "class X(:\n"))
    assert errors and "kein gültiges Python" in errors[0]


def test_datamodel_stops_before_loading_anything(d, monkeypatch):
    (d.out / "datamodel" / "object_types.py").write_text("import os\n", encoding="utf-8")

    def boom(*a):
        raise AssertionError("must not load generated code")

    monkeypatch.setattr(backend, "export_spec", boom)
    monkeypatch.setattr(backend, "checker", boom)
    errors = validators.datamodel(d)
    assert errors and "object_types.py Zeile 1" in errors[0]


GOOD_EXT = [{"vocabulary": "A.B", "terms": [{"code": "X", "label": "x"}]}]


def run_ext(d, monkeypatch, content):
    (d.out / "datamodel" / "extend.json").write_text(json.dumps(content), encoding="utf-8")
    called = []
    monkeypatch.setattr(backend, "export_spec", lambda dm: called.append(1) or ({"object_types": [], "vocabularies": [], "extensions": []}, ""))
    monkeypatch.setattr(backend, "checker", lambda dm, scratch: {"ran": True, "errors": 0, "warnings": 0, "warning_texts": []})
    return validators.datamodel(d), called


def test_a_correct_extend_json_passes(d, monkeypatch):
    errors, called = run_ext(d, monkeypatch, GOOD_EXT)
    assert errors == [] and called


@pytest.mark.parametrize("content, expect", [
    ({"vokabular": "A"}, "Liste"),
    ([{"vocabulary": "A.B"}], "Eintrag 1: „terms“ fehlt oder ist leer"),
    ([GOOD_EXT[0], {"vocabulary": "A.B", "terms": []}], "Eintrag 2: „terms“ fehlt oder ist leer"),
    ([{"terms": [{"code": "X", "label": "x"}]}], "Eintrag 1: „vocabulary“"),
    ([{"vocabulary": "A.B", "terms": [{"code": "X"}]}], "„label“"),
])
def test_a_wrong_extend_json_is_rejected(d, monkeypatch, content, expect):
    errors, called = run_ext(d, monkeypatch, content)
    assert errors and expect in errors[0] and not called


def test_tool_env_drops_secrets(monkeypatch):
    for key in ("OPENBIS_TOKEN", "ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "MY_SECRET", "db_password"):
        monkeypatch.setenv(key, "geheim")
    env = backend._tool_env()
    assert not [k for k in env if k.upper() in {"OPENBIS_TOKEN", "ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "MY_SECRET", "DB_PASSWORD"}]
    assert "PATH" in env or "Path" in env


def test_export_spec_gets_no_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    seen = {}

    def fake(*args, **kwargs):
        seen["env"] = kwargs.get("env")
        raise OSError("stop")

    monkeypatch.setattr(backend.subprocess, "run", fake)
    with pytest.raises(OSError):
        backend.export_spec(tmp_path)
    assert "OPENBIS_TOKEN" not in seen["env"] and seen["env"]["PYTHONUTF8"] == "1"


def test_checker_hides_secrets_and_puts_them_back(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    seen = {}

    def fake(*args, **kwargs):
        seen["visible"] = "OPENBIS_TOKEN" in (kwargs.get("env") or os.environ)
        raise OSError("stop")

    monkeypatch.setattr(backend._build_request.shutil, "which", lambda cmd: "bam_masterdata")
    monkeypatch.setattr(backend._build_request.subprocess, "run", fake)
    res = backend.checker(tmp_path / "dm", tmp_path / "scratch")
    assert res["ran"] is False
    assert seen["visible"] is False
    assert os.environ["OPENBIS_TOKEN"] == "geheim"
