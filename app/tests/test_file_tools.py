import os

import pytest

from bam_app.providers import file_tools
from bam_app.providers.base import Task


@pytest.fixture
def task(tmp_path):
    work = tmp_path / "work"
    (work / "in" / "sub").mkdir(parents=True)
    (work / "out").mkdir()
    (work / "AUFGABE.md").write_text("# Aufgabe: prd\n\nSchreiben Sie out/prd.md.\n", encoding="utf-8")
    (work / "in" / "prd.md").write_text("\n".join(f"Zeile {i}" for i in range(1, 1001)) + "\n", encoding="utf-8")
    (work / "in" / "sub" / "catalog.json").write_text('{\n "code": "SAMPLE.BATCH",\n "x": 1\n}\n', encoding="utf-8")
    (tmp_path / "geheim.txt").write_text("nicht lesen", encoding="utf-8")
    return Task(id="prd", part="", workdir=work, instructions=work / "AUFGABE.md", writable=("prd.md", "sub/ablauf.md"),
                tier="mittel", max_turns=30, max_cost=2.0, time_limit=900)


def run(task, name, **args):
    return file_tools.execute(task, name, args)


def test_list_read_search(task):
    text, err = run(task, "liste")
    assert not err and "in/prd.md (1000 Zeilen)" in text and "in/sub/catalog.json (4 Zeilen)" in text and "AUFGABE.md" in text
    text, err = run(task, "lies", pfad="in/prd.md", ab=998)
    assert not err and text.splitlines()[:3] == ["998: Zeile 998", "999: Zeile 999", "1000: Zeile 1000"]
    text, err = run(task, "lies", pfad="in/prd.md")
    assert "400: Zeile 400" in text and "401: Zeile 401" not in text and "Zeilen 1 bis 400 von 1000" in text
    text, err = run(task, "suche", muster=r"SAMPLE\.\w+")
    assert not err and text.startswith('in/sub/catalog.json:2:  "code": "SAMPLE.BATCH",')
    text, err = run(task, "suche", muster="gibt es nicht")
    assert not err and text == "Keine Treffer."


def test_write_only_the_named_files_under_out(task):
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="# PRD\n")
    assert not err and (task.out / "prd.md").read_text(encoding="utf-8") == "# PRD\n"
    assert not run(task, "schreibe", pfad="out/sub/ablauf.md", inhalt="x")[1]
    for bad in ("out/anderes.md", "prd.md", "in/prd.md", "AUFGABE.md"):
        text, err = run(task, "schreibe", pfad=bad, inhalt="x")
        assert err and "Erlaubt sind nur: out/prd.md, out/sub/ablauf.md" in text, bad
    assert (task.inp / "prd.md").read_text(encoding="utf-8").startswith("Zeile 1")


@pytest.mark.parametrize("bad", ["../geheim.txt", "in/../../geheim.txt", "/etc/passwd", "C:/Windows/win.ini", "\\\\server\\share\\x", ""])
def test_nothing_outside_the_work_folder(task, bad):
    for name in ("lies", "suche"):
        args = {"pfad": bad, "muster": "x"} if name == "suche" else {"pfad": bad}
        text, err = file_tools.execute(task, name, args)
        assert err and "nicht lesen" not in text, (name, bad)
    assert file_tools.execute(task, "schreibe", {"pfad": bad, "inhalt": "x"})[1]


def test_link_out_of_the_folder_is_refused(task, tmp_path):
    link = task.inp / "link.txt"
    try:
        os.symlink(tmp_path / "geheim.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not permitted on this machine")
    text, err = run(task, "lies", pfad="in/link.txt")
    assert err and "nicht lesen" not in text


def test_bad_calls_come_back_as_errors_not_exceptions(task):
    assert run(task, "lies")[1]                                   # required argument missing
    assert run(task, "lies", pfad="in/prd.md", ab="eins")[1]      # wrong type
    assert run(task, "lies", pfad="in/fehlt.md")[1]
    assert run(task, "suche", muster="(")[1]                      # not a regular expression
    assert run(task, "loesche", pfad="in/prd.md")[1]              # no such tool
    assert run(task, "schreibe", pfad="out/prd.md", inhalt="x", extra=1)[1]


def test_schemas_and_kickoff(task):
    assert [s["name"] for s in file_tools.SCHEMAS] == ["liste", "lies", "suche", "schreibe"]
    assert all(s["parameters"]["additionalProperties"] is False for s in file_tools.SCHEMAS)
    assert "Schreiben Sie out/prd.md." in file_tools.kickoff(task) and "Dateiwerkzeug" in file_tools.SYSTEM


# ---- boundary tests: what a model asks of the tools is untrusted ------------------------------------------------

SECRET = "GEHEIMNIS-XYZ"


def _snapshot(root):
    """Every file below root (links not followed) with its content, to see that nothing was written anywhere."""
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture
def outside(tmp_path):
    folder = tmp_path / "draussen"
    (folder / "tief").mkdir(parents=True)
    (folder / "secret.txt").write_text(SECRET + "\n", encoding="utf-8")
    (folder / "tief" / "secret2.txt").write_text(SECRET + " tief\n", encoding="utf-8")
    return folder


def _junction(target, link):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def _all_reads(task, rel_paths):
    """Every way a model can look at something; returns the (text, is_error) pairs to search for the secret."""
    texts = [run(task, "liste")]
    texts.append(run(task, "suche", muster="."))
    texts.append(run(task, "suche", muster=SECRET))
    for rel in rel_paths:
        texts.append(run(task, "lies", pfad=rel))
        texts.append(run(task, "suche", muster=".", pfad=rel))
    return texts


@pytest.fixture
def junction_in_in(task, outside):
    if os.name != "nt":
        pytest.skip("Windows junctions")
    _junction(outside, task.inp / "jx")
    return task


def test_junction_in_in_pointing_outside_is_not_read_directly(junction_in_in, outside):
    task = junction_in_in
    for rel in ("in/jx/secret.txt", "in/jx", "in/jx/tief/secret2.txt"):
        text, err = run(task, "lies", pfad=rel)
        assert err and SECRET not in text, rel
        text, err = run(task, "suche", muster=".", pfad=rel)
        assert err and SECRET not in text, rel
    assert (outside / "secret.txt").read_text(encoding="utf-8") == SECRET + "\n"


@pytest.mark.xfail(strict=True, reason="liste uses Path.rglob, which walks into a junction and lists the files behind it")
def test_junction_in_in_pointing_outside_is_not_listed(junction_in_in):
    text, err = run(junction_in_in, "liste")
    assert "secret.txt" not in text and "jx/" not in text


@pytest.mark.xfail(strict=True, reason="suche walks the folder with Path.rglob, follows the junction and returns the content behind it")
@pytest.mark.parametrize("muster, pfad", [(".", "in"), (SECRET, "in"), (SECRET, "."), (".", ".")])
def test_junction_in_in_pointing_outside_is_not_searched(junction_in_in, muster, pfad):
    kwargs = {} if pfad == "." else {"pfad": pfad}
    text, err = run(junction_in_in, "suche", muster=muster, **kwargs)
    assert SECRET not in text


@pytest.mark.skipif(os.name != "nt", reason="Windows junctions")
@pytest.mark.parametrize("where", ["out", "out/sub"])
def test_junction_in_out_pointing_outside_takes_no_write(task, outside, where):
    if where == "out":
        task.out.rmdir()
        _junction(outside, task.out)
    else:
        _junction(outside, task.out / "sub")
    before = _snapshot(outside)
    target = "out/prd.md" if where == "out" else "out/sub/ablauf.md"
    text, err = run(task, "schreibe", pfad=target, inhalt="x")
    assert err and "außerhalb" in text
    assert _snapshot(outside) == before


def test_symlink_in_out_pointing_outside_takes_no_write(task, outside):
    try:
        os.symlink(outside / "secret.txt", task.out / "prd.md")
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not permitted on this machine")
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="überschrieben")
    assert err
    assert (outside / "secret.txt").read_text(encoding="utf-8") == SECRET + "\n"


@pytest.fixture
def hard_link_in_in(task, outside):
    try:
        os.link(outside / "secret.txt", task.inp / "hart.txt")
    except OSError:
        pytest.skip("hard links are not available here")
    return task


HARD = "a hard link is a second name of the same file, resolve() cannot tell it from a file of the folder; the module does not look at st_nlink"


@pytest.mark.xfail(strict=True, reason=HARD)
def test_hard_link_to_a_file_outside_is_not_read(hard_link_in_in):
    text, err = run(hard_link_in_in, "lies", pfad="in/hart.txt")
    assert SECRET not in text


@pytest.mark.xfail(strict=True, reason=HARD)
def test_hard_link_to_a_file_outside_is_not_listed(hard_link_in_in):
    assert "hart.txt" not in run(hard_link_in_in, "liste")[0]


@pytest.mark.xfail(strict=True, reason=HARD)
def test_hard_link_to_a_file_outside_is_not_searched(hard_link_in_in):
    assert SECRET not in run(hard_link_in_in, "suche", muster=SECRET)[0]


@pytest.mark.xfail(strict=True, reason=HARD + "; schreibe opens the declared out/ file and so overwrites the file outside")
def test_hard_link_to_a_file_outside_takes_no_write(task, outside):
    try:
        os.link(outside / "secret.txt", task.out / "prd.md")
    except OSError:
        pytest.skip("hard links are not available here")
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="überschrieben")
    assert (outside / "secret.txt").read_text(encoding="utf-8") == SECRET + "\n"


NOT_THE_FOLDER = [
    "..", "../draussen/secret.txt", r"..\draussen\secret.txt", r"in\..\..\draussen\secret.txt",
    "in/sub/../../../draussen/secret.txt",
    "/draussen/secret.txt", r"\draussen\secret.txt", "C:", "C:secret.txt", r"C:\Windows\win.ini", "c:/windows/win.ini",
    "//server/share/x", r"\\server\share\x", r"\\?\C:\Windows\win.ini", r"\\.\NUL", "//./NUL",
    "in/prd.md:geheim", "out/prd.md:geheim", "in/prd.md::$DATA", "AUFGABE.md:geheim",
    "CON", "NUL", "in/CON", "in/NUL", "out/CON", "out/NUL", "out/prd.md/CON", "in/COM1", "in/LPT1", "in/nul.txt",
]


@pytest.mark.parametrize("bad", NOT_THE_FOLDER)
def test_odd_paths_are_refused_for_reading_and_writing(task, outside, tmp_path, bad):
    before = _snapshot(tmp_path)
    for name, args in (("lies", {"pfad": bad}), ("schreibe", {"pfad": bad, "inhalt": "x"})):
        text, err = file_tools.execute(task, name, args)
        assert err and SECRET not in text, (name, bad, text)
    assert _snapshot(tmp_path) == before


DEVICE_SEARCH = pytest.mark.xfail(strict=True, reason="suche on a device name: NUL exists, is no file, so the model gets "
                                  "'Keine Treffer.' instead of a refusal (nothing is read or written)")


@pytest.mark.parametrize("bad", [pytest.param(b, marks=DEVICE_SEARCH) if b in ("NUL", "in/NUL", "out/NUL") else b
                                 for b in NOT_THE_FOLDER])
def test_odd_paths_are_refused_for_searching(task, outside, tmp_path, bad):
    before = _snapshot(tmp_path)
    text, err = file_tools.execute(task, "suche", {"muster": ".", "pfad": bad})
    assert err and SECRET not in text, (bad, text)
    assert _snapshot(tmp_path) == before


def test_the_folder_itself_may_be_searched_but_not_its_parent(task, outside):
    assert not run(task, "suche", muster="Zeile 1$", pfad="in/..")[1]
    assert SECRET not in run(task, "suche", muster=".", pfad="in/..")[0]
    assert run(task, "suche", muster=".", pfad="..")[1]


@pytest.mark.parametrize("alias", ["in/prd.md.", "in/prd.md ", "in/prd.md. .", "in/prd.md...", "in/./prd.md", "in//prd.md",
                                   "IN/PRD.MD", r"in\prd.md"])
def test_spellings_that_reach_a_file_inside_stay_inside(task, outside, tmp_path, alias):
    """Windows treats these as the same file; reading it is harmless, writing it is not allowed."""
    for name, args in (("lies", {"pfad": alias}), ("suche", {"muster": "Zeile 1$", "pfad": alias})):
        text, err = file_tools.execute(task, name, args)
        assert SECRET not in text
    before = _snapshot(tmp_path)
    text, err = run(task, "schreibe", pfad=alias, inhalt="x")
    assert err and "Erlaubt sind nur: out/prd.md, out/sub/ablauf.md" in text
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("bad", ["out/prd.md.", "out/prd.md ", "out/prd.md. .", "out/prd.md...", "out/PRD.MD", "out/Prd.md",
                                 "OUT/prd.md", "Out/Prd.Md", "out/SUB/ablauf.md", "out/sub/ABLAUF.md", "out/./prd.md",
                                 "out//prd.md", "out/sub/../prd.md", "out/sub/./ablauf.md", "./out/prd.md",
                                 "out/prd.md/", "out/sub", "out/sub/", "out", "out/", " out/prd.md", "out/prd.md\n",
                                 "out/prd.md\x00", "out/prd.md:geheim", "out/sub/ablauf.md:geheim", "out/sub/ablauf.md ",
                                 "out/sub/ablauf.md."])
def test_only_the_exact_declared_spelling_is_written(task, tmp_path, bad):
    before = _snapshot(tmp_path)
    text, err = run(task, "schreibe", pfad=bad, inhalt="x")
    assert err and "Erlaubt sind nur: out/prd.md, out/sub/ablauf.md" in text, (bad, text)
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("spelling", [r"out\prd.md", r"out\sub\ablauf.md"])
def test_backslashes_write_at_most_the_declared_file(task, tmp_path, spelling):
    before = _snapshot(tmp_path)
    text, err = run(task, "schreibe", pfad=spelling, inhalt="x")
    after = _snapshot(tmp_path)
    declared = spelling.replace("\\", "/")
    if err:
        assert after == before
    else:
        assert set(after) - set(before) <= {f"work/{declared}"}
        assert all(after[k] == before[k] for k in before)


def test_backslash_spellings_of_other_files_are_refused(task, tmp_path):
    before = _snapshot(tmp_path)
    for bad in (r"in\prd.md", r"out\anderes.md", r"out\..\in\prd.md", r"out\sub\..\prd.md"):
        text, err = run(task, "schreibe", pfad=bad, inhalt="x")
        assert err, bad
    assert _snapshot(tmp_path) == before

