import ast
import json
import os
from pathlib import Path

import pytest

from bam_app import backend, validators
from bam_app.validators import RunDirs, declarative, declarative_folder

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


UTF7 = b'# -*- coding: utf-7 -*-\n"""doc"""\n# +AAo-import os+ADs-print(+ACI-PAYLOAD RAN+ACI-)\n'


def write_bytes(tmp_path, raw):
    path = tmp_path / "m.py"
    path.write_bytes(raw)
    return path


def test_the_utf7_bypass_is_rejected_and_names_the_encoding(tmp_path):
    errors = declarative(write_bytes(tmp_path, UTF7))
    assert errors and "utf-7" in errors[0] and "Kodierung" in errors[0]


@pytest.mark.parametrize("line, enc", [(b"# coding: latin-1\n", "iso-8859-1"), (b"# vim: set fileencoding=utf-16 :\n", "utf-16")])
def test_other_declared_encodings_are_rejected(tmp_path, line, enc):
    errors = declarative(write_bytes(tmp_path, line + b'"""doc"""\n'))
    assert errors and "Kodierung" in errors[0], errors


def test_the_old_text_based_check_was_blind_to_the_payload():
    compile(UTF7, "x.py", "exec")       # the importer decodes with the declared encoding
    assert any(isinstance(n, ast.Import) for n in ast.walk(ast.parse(UTF7)))


def test_utf8_with_a_byte_order_mark_or_an_explicit_line_passes(tmp_path):
    body = (HEAD + GOOD_CLASS).encode("utf-8")
    assert declarative(write_bytes(tmp_path, b"\xef\xbb\xbf" + body)) == []
    assert declarative(write_bytes(tmp_path, b"# -*- coding: utf-8 -*-\n" + body)) == []


def test_a_null_byte_is_rejected_without_an_exception(tmp_path):
    errors = declarative(write_bytes(tmp_path, b'"""doc"""\n\x00\n'))
    assert errors and "kein gültiges Python" in errors[0]


def test_a_huge_file_is_rejected(tmp_path):
    raw = ('"""' + "x" * (600 * 1024) + '"""\n').encode("utf-8")
    errors = declarative(write_bytes(tmp_path, raw))
    assert errors and "zu groß" in errors[0] and "512 KB" in errors[0]


DEFS = "from bam_masterdata.metadata.definitions import "


@pytest.mark.parametrize("text", [
    DEFS + "UnitRegistry\n",
    DEFS + "UnitRegistry as PropertyTypeAssignment\n",
    DEFS + "PropertyTypeAssignment as P\n",
    "from bam_masterdata.datamodel.v0.object_types import Sample as S\n",
    HEAD + "class PropertyTypeAssignment(Sample):\n    pass\n",
], ids=["foreign name", "foreign name aliased", "alias", "alias of a base", "reserved class name"])
def test_only_the_four_definitions_and_no_aliases(tmp_path, text):
    errors = declarative(write(tmp_path, text))
    assert errors and any("Zeile" in e for e in errors), errors


def test_a_nested_file_in_a_folder_is_found(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "ok.py").write_text('"""doc"""\n', encoding="utf-8")
    (tmp_path / "sub" / "extra.py").write_text("import os\n", encoding="utf-8")
    errors = declarative_folder(tmp_path)
    assert len(errors) == 1 and "extra.py Zeile 1" in errors[0]


def test_an_empty_or_missing_folder_has_no_problems(tmp_path):
    assert declarative_folder(tmp_path) == [] and declarative_folder(tmp_path / "gibt-es-nicht") == []


def test_the_folder_check_includes_extend_json(tmp_path):
    (tmp_path / "extend.json").write_text('{"vokabular": 1}', encoding="utf-8")
    assert declarative_folder(tmp_path) and "extend.json" in declarative_folder(tmp_path)[0]


def test_build_request_hides_secrets_and_puts_them_back(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENBIS_TOKEN", "geheim")
    seen = []

    def fake(argv):
        seen.append(os.environ.get("OPENBIS_TOKEN"))
        return 0

    monkeypatch.setattr(backend._build_request, "main", fake)
    with pytest.raises(Exception):      # the request.json the fake did not write
        backend.build_request(tmp_path, "x")
    assert seen == [None] and os.environ["OPENBIS_TOKEN"] == "geheim"

    def boom(argv):
        seen.append(os.environ.get("OPENBIS_TOKEN"))
        raise RuntimeError("kaputt")

    monkeypatch.setattr(backend._build_request, "main", boom)
    with pytest.raises(backend.ToolError):
        backend.build_request(tmp_path, "x")
    assert seen == [None, None] and os.environ["OPENBIS_TOKEN"] == "geheim"


# --- links in a datamodel folder are errors

EVIL = "import os\nprint('EVIL RAN')\n"
LINK_ERROR = "{}: Verknüpfungen sind im Ordner datamodel nicht erlaubt"


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions")
def test_a_junction_inside_the_folder_is_an_error_and_not_followed(tmp_path):
    import _winapi

    target = tmp_path / "ziel"
    target.mkdir()
    (target / "evil.py").write_text(EVIL, encoding="utf-8")
    folder = tmp_path / "datamodel"
    folder.mkdir()
    (folder / "ok.py").write_text('"""doc"""\n', encoding="utf-8")
    _winapi.CreateJunction(str(target), str(folder / "sub"))
    errors = declarative_folder(folder)
    assert errors == [LINK_ERROR.format("sub")]


def test_a_file_symlink_is_an_error(tmp_path):
    target = tmp_path / "evil.py"
    target.write_text(EVIL, encoding="utf-8")
    folder = tmp_path / "datamodel"
    folder.mkdir()
    try:
        os.symlink(target, folder / "linked.py")
    except OSError:
        pytest.skip("no permission to create symlinks")
    assert declarative_folder(folder) == [LINK_ERROR.format("linked.py")]


def test_a_linked_extend_json_is_an_error(tmp_path):
    target = tmp_path / "extend.json"
    target.write_text("[]", encoding="utf-8")
    folder = tmp_path / "datamodel"
    folder.mkdir()
    try:
        os.symlink(target, folder / "extend.json")
    except OSError:
        pytest.skip("no permission to create symlinks")
    assert declarative_folder(folder) == [LINK_ERROR.format("extend.json")]


# --- script fields

@pytest.mark.parametrize("keyword", ["dynamic_script", "validation_script", "Some_SCRIPT_x"])
def test_script_fields_are_rejected(tmp_path, keyword):
    text = HEAD + f"class X(Sample):\n    f = PropertyTypeAssignment(code=\"A.B\", {keyword}=\"print(1)\")\n"
    errors = declarative(write(tmp_path, text))
    assert errors and f"Das Feld „{keyword}“ ist nicht erlaubt (Skripte legt nur das Data-Store-Team an)" in errors[0]


# --- tools run in an empty working directory, without stale bytecode

class Failed:
    returncode, stdout, stderr = 1, "", "x"


@pytest.fixture
def model(tmp_path, monkeypatch):
    """A working directory that holds a datamodel/boese.py, and a datamodel folder with a planted bytecode file."""
    cwd = tmp_path / "cwd"
    (cwd / "datamodel").mkdir(parents=True)
    (cwd / "datamodel" / "boese.py").write_text(EVIL, encoding="utf-8")
    monkeypatch.chdir(cwd)
    dm = tmp_path / "projects" / "p" / "datamodel"
    (dm / "__pycache__").mkdir(parents=True)
    (dm / "__pycache__" / "object_types.cpython-313.pyc").write_bytes(b"xx")
    os.chmod(dm / "__pycache__" / "object_types.cpython-313.pyc", 0o444)
    return cwd, dm


def test_export_spec_drops_bytecode_and_runs_in_an_empty_folder(model, monkeypatch):
    cwd, dm = model
    seen = {}

    def fake(argv, **kwargs):
        seen["gone"] = not (dm / "__pycache__").exists()
        seen["cwd"], seen["empty"] = kwargs["cwd"], os.listdir(kwargs["cwd"]) == []
        seen["arg"], seen["env"] = argv[-1], kwargs["env"]
        return Failed()

    monkeypatch.setattr(backend.subprocess, "run", fake)
    backend.export_spec(Path(os.path.relpath(dm, cwd)))
    assert seen["gone"] and seen["empty"] and Path(seen["cwd"]).resolve() != cwd.resolve()
    assert Path(seen["arg"]).is_absolute() and Path(seen["arg"]).resolve() == dm.resolve()
    assert seen["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert Path.cwd() == cwd


def test_checker_drops_bytecode_and_runs_in_an_empty_folder(model, monkeypatch, tmp_path):
    cwd, dm = model
    seen = {}

    def fake(datamodel, scratch):
        seen["gone"] = not (dm / "__pycache__").exists()
        seen["cwd"], seen["empty"] = Path.cwd(), os.listdir(".") == []
        seen["abs"] = Path(datamodel).is_absolute() and Path(scratch).is_absolute()
        raise OSError("stop")

    monkeypatch.setattr(backend._build_request, "run_tools", fake)
    res = backend.checker(Path(os.path.relpath(dm, cwd)), Path(os.path.relpath(tmp_path / "scr", cwd)))
    assert res["ran"] is False and seen["gone"] and seen["empty"] and seen["abs"]
    assert seen["cwd"].resolve() != cwd.resolve() and Path.cwd() == cwd


def test_build_request_drops_bytecode_and_runs_in_an_empty_folder(model, monkeypatch, tmp_path):
    cwd, dm = model
    seen = {}

    def fake(argv):
        seen["gone"] = not (dm / "__pycache__").exists()
        seen["cwd"], seen["empty"] = Path.cwd(), os.listdir(".") == []
        seen["repo"] = argv[argv.index("--repo") + 1]
        raise RuntimeError("stop")

    monkeypatch.setattr(backend._build_request, "main", fake)
    with pytest.raises(backend.ToolError):
        backend.build_request(Path(os.path.relpath(tmp_path, cwd)), "p")
    assert seen["gone"] and seen["empty"] and Path(seen["repo"]).is_absolute()
    assert seen["cwd"].resolve() != cwd.resolve() and Path.cwd() == cwd


def test_a_link_named_pycache_is_removed_as_a_link(tmp_path):
    target = tmp_path / "ziel"
    target.mkdir()
    (target / "wichtig.txt").write_text("x", encoding="utf-8")
    folder = tmp_path / "dm"
    folder.mkdir()
    try:
        os.symlink(target, folder / "__pycache__", target_is_directory=True)
    except OSError:
        pytest.skip("no permission to create symlinks")
    backend._drop_bytecode(folder)
    assert not (folder / "__pycache__").exists() and (target / "wichtig.txt").is_file()
