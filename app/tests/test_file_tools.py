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


def test_junction_in_in_pointing_outside_is_not_listed(junction_in_in):
    text, err = run(junction_in_in, "liste")
    assert "secret.txt" not in text and "jx/" not in text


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
    assert err and "Verknüpfung" in text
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


def test_hard_link_to_a_file_outside_is_not_read(hard_link_in_in):
    text, err = run(hard_link_in_in, "lies", pfad="in/hart.txt")
    assert SECRET not in text


def test_hard_link_to_a_file_outside_is_not_listed(hard_link_in_in):
    assert "hart.txt" not in run(hard_link_in_in, "liste")[0]


def test_hard_link_to_a_file_outside_is_not_searched(hard_link_in_in):
    assert SECRET not in run(hard_link_in_in, "suche", muster=SECRET)[0]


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


@pytest.mark.parametrize("bad", NOT_THE_FOLDER)
def test_odd_paths_are_refused_for_searching(task, outside, tmp_path, bad):
    before = _snapshot(tmp_path)
    text, err = file_tools.execute(task, "suche", {"muster": ".", "pfad": bad})
    assert err and SECRET not in text, (bad, text)
    assert _snapshot(tmp_path) == before


def test_the_folder_itself_may_be_searched_but_no_path_with_dotdot(task, outside):
    assert not run(task, "suche", muster="Zeile 1$", pfad=".")[1]
    assert SECRET not in run(task, "suche", muster=".", pfad=".")[0]
    assert run(task, "suche", muster=".", pfad="in/..")[1]
    assert run(task, "suche", muster=".", pfad="..")[1]


@pytest.mark.parametrize("alias", ["in/prd.md.", "in/prd.md ", "in/prd.md. .", "in/prd.md...", "in/./prd.md", "in//prd.md",
                                   "IN/PRD.MD", r"in\prd.md"])
def test_spellings_that_reach_a_file_inside_stay_inside(task, outside, tmp_path, alias):
    """A part ending in a dot or a space is refused (Windows would drop it); the other spellings reach the file inside."""
    refused = alias.endswith((".", " "))
    for name, args in (("lies", {"pfad": alias}), ("suche", {"muster": "Zeile 1$", "pfad": alias})):
        text, err = file_tools.execute(task, name, args)
        assert SECRET not in text
        assert err == refused, (name, alias, text)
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


# ---- the reworked module: replace instead of write through, limits, never raise ---------------------------------

def _leftovers(root):
    return [p for p in root.rglob(".~*")]


def test_write_over_a_hard_link_replaces_the_entry_and_leaves_the_outside_file_alone(task, outside):
    try:
        os.link(outside / "secret.txt", task.out / "prd.md")
    except OSError:
        pytest.skip("hard links are not available here")
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="neu\n")
    assert not err
    assert (outside / "secret.txt").read_text(encoding="utf-8") == SECRET + "\n"
    assert (task.out / "prd.md").read_text(encoding="utf-8") == "neu\n"
    assert os.stat(task.out / "prd.md").st_nlink == 1
    assert not _leftovers(task.workdir.parent)


def test_write_over_a_read_only_output(task):
    import stat
    target = task.out / "prd.md"
    target.write_text("alt", encoding="utf-8")
    os.chmod(target, stat.S_IREAD)
    try:
        text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="neu")
        assert not err and target.read_text(encoding="utf-8") == "neu"
    finally:
        os.chmod(target, stat.S_IREAD | stat.S_IWRITE)


def test_write_refuses_a_folder_at_the_target_and_too_much_content(task, tmp_path):
    (task.out / "prd.md").mkdir()
    before = _snapshot(tmp_path)
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="x")
    assert err and text
    assert (task.out / "prd.md").is_dir() and _snapshot(tmp_path) == before
    (task.out / "prd.md").rmdir()
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="x" * 2_000_001)
    assert err and "zu groß" in text
    assert not (task.out / "prd.md").exists() and not _leftovers(tmp_path)
    assert not run(task, "schreibe", pfad="out/prd.md", inhalt="x" * 2_000_000)[1]


def test_write_leaves_no_temporary_file_and_ignores_a_leftover(task, tmp_path):
    assert not run(task, "schreibe", pfad="out/prd.md", inhalt="eins")[1]
    assert not _leftovers(tmp_path)
    (task.out / "prd.md.schreibt").write_text("rest", encoding="utf-8")
    assert not run(task, "schreibe", pfad="out/prd.md", inhalt="zwei")[1]
    assert (task.out / "prd.md").read_text(encoding="utf-8") == "zwei" and not _leftovers(tmp_path)


def test_write_with_a_junction_as_leftover_writes_nothing_outside(task, outside, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows junctions")
    _junction(outside, task.out / "prd.md.schreibt")
    before = _snapshot(outside)
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="zwei")
    assert _snapshot(outside) == before
    assert not err and (task.out / "prd.md").read_text(encoding="utf-8") == "zwei"
    assert not _leftovers(tmp_path)


def test_a_file_over_5_mb_is_not_read(task):
    (task.inp / "gross.txt").write_bytes(b"a\n" * (2_621_440) + b"b")      # 5 MB + 1 byte
    assert (task.inp / "gross.txt").stat().st_size == 5 * 1024 * 1024 + 1
    text, err = run(task, "lies", pfad="in/gross.txt")
    assert err and "zu groß" in text
    assert "in/gross.txt (zu groß zum Lesen)" in run(task, "liste")[0]
    text, err = run(task, "suche", muster="a")
    assert not err and "gross.txt" not in text


def test_read_beyond_the_end_is_an_error_with_the_line_count(task):
    assert not run(task, "lies", pfad="in/prd.md", ab=1000)[1]
    text, err = run(task, "lies", pfad="in/prd.md", ab=1001)
    assert err and "1000" in text


def test_pattern_of_501_characters_is_refused(task):
    text, err = run(task, "suche", muster="a" * 501)
    assert err and text
    assert not run(task, "suche", muster="a" * 500)[1]


def test_execute_never_raises(task, monkeypatch):
    def boom(task):
        raise RuntimeError("x")
    monkeypatch.setitem(file_tools._RUN, "liste", boom)
    text, err = file_tools.execute(task, "liste", {})
    assert err and text
    monkeypatch.undo()
    for args in ([], None, "pfad", 5):
        text, err = file_tools.execute(task, "lies", args)
        assert err and isinstance(text, str) and text, args


def test_file_symlink_in_in_pointing_outside_is_not_listed_searched_or_read(task, outside):
    try:
        os.symlink(outside / "secret.txt", task.inp / "sym.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not permitted on this machine")
    texts = _all_reads(task, ["in/sym.txt"])
    assert all(SECRET not in text for text, _ in texts)
    assert "sym.txt" not in texts[0][0]
    assert run(task, "lies", pfad="in/sym.txt")[1]


# ---- follow-up pass: a search cannot freeze the app, caps, one idea of what a file is ---------------------------

def test_a_backtracking_search_is_stopped(task, monkeypatch):
    import multiprocessing
    import time
    monkeypatch.setattr(file_tools, "SEARCH_SECONDS", 2, raising=False)
    monkeypatch.setattr(file_tools, "START_SECONDS", 0)
    (task.inp / "boese.txt").write_text("a" * 40 + "!\n", encoding="utf-8")
    start = time.monotonic()
    text, err = run(task, "suche", muster="(a+)+$", pfad="in/boese.txt")
    assert time.monotonic() - start < 15
    assert err and "Die Suche dauert zu lange" in text
    assert multiprocessing.active_children() == []


def test_a_normal_search_still_returns_its_hits_through_the_child(task):
    text, err = run(task, "suche", muster=r"SAMPLE\.\w+")
    assert not err and text == 'in/sub/catalog.json:2:  "code": "SAMPLE.BATCH",'
    text, err = run(task, "suche", muster="Zeile 99")
    assert not err and text.splitlines()[0] == "in/prd.md:99: Zeile 99" and len(text.splitlines()) == 11


def test_write_over_a_read_only_hard_link_does_not_touch_the_outside_file(task, outside):
    import stat
    target = task.out / "prd.md"
    try:
        os.link(outside / "secret.txt", target)
    except OSError:
        pytest.skip("hard links are not available here")
    os.chmod(target, stat.S_IREAD)
    try:
        text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="neu")
        assert err and "mit einer anderen Datei verbunden" in text
        assert not (os.stat(outside / "secret.txt").st_mode & stat.S_IWRITE)
        assert (outside / "secret.txt").read_text(encoding="utf-8") == SECRET + "\n"
        assert not list(task.workdir.parent.rglob(".~*"))
    finally:
        os.chmod(outside / "secret.txt", stat.S_IREAD | stat.S_IWRITE)


def test_a_long_line_is_cut_with_a_word_and_can_be_read_on(task):
    (task.inp / "lang.json").write_text("x" * 5000 + "\n", encoding="utf-8")
    text, err = run(task, "lies", pfad="in/lang.json")
    assert not err and "(Zeile gekürzt: 5000 Zeichen, weiter mit spalte=2001)" in text
    text, err = run(task, "lies", pfad="in/lang.json", spalte=2001)
    assert not err and "(Zeile gekürzt: 5000 Zeichen, weiter mit spalte=4001)" in text
    text, err = run(task, "lies", pfad="in/lang.json", spalte=4001)
    assert not err and "gekürzt" not in text and text.startswith("1: " + "x" * 1000 + "\n")
    text, err = run(task, "suche", muster="x", pfad="in/lang.json")
    assert text.endswith(" … (gekürzt)")
    assert any(s["name"] == "lies" and "spalte" in s["parameters"]["properties"] for s in file_tools.SCHEMAS)


@pytest.mark.parametrize("name", [["lies"], None, 5, {"a": 1}])
def test_execute_with_a_name_that_is_no_string(task, name):
    text, err = file_tools.execute(task, name, {})
    assert err and text


def test_a_lone_surrogate_is_refused_and_leaves_nothing(task, tmp_path):
    text, err = run(task, "schreibe", pfad="out/prd.md", inhalt="a\ud800b")
    assert err and "Surrogat" in text
    assert not (task.out / "prd.md").exists() and not list(tmp_path.rglob(".~*"))


def test_an_output_and_its_old_temporary_name_can_both_be_written(task, tmp_path):
    two = Task(id="x", part="", workdir=task.workdir, instructions=task.instructions, writable=("a", "a.schreibt"),
               tier="mittel", max_turns=3, max_cost=None, time_limit=60)
    for order in (("a", "a.schreibt"), ("a.schreibt", "a")):
        for n in order:
            assert not run(two, "schreibe", pfad=f"out/{n}", inhalt=f"inhalt {n}")[1]
        assert (two.out / "a").read_text(encoding="utf-8") == "inhalt a"
        assert (two.out / "a.schreibt").read_text(encoding="utf-8") == "inhalt a.schreibt"
        assert not list(tmp_path.rglob(".~*"))
        (two.out / "a").unlink()
        (two.out / "a.schreibt").unlink()


def test_whole_number_floats_are_taken_as_integers(task):
    text, err = run(task, "lies", pfad="in/prd.md", ab=1.0, zeilen=2.0)
    assert not err and text.splitlines()[:2] == ["1: Zeile 1", "2: Zeile 2"] and "Zeilen 1 bis 2 von 1000" in text


def test_what_one_call_returns_is_capped(task):
    (task.inp / "breit.txt").write_text("\n".join("y" * 2000 for _ in range(400)) + "\n", encoding="utf-8")
    text, err = run(task, "lies", pfad="in/breit.txt")
    assert not err and len(text) <= file_tools.MAX_RESULT_CHARS and "Ausgabe gekürzt" in text
    assert "(Zeilen 1 bis " in text and "von 400)" in text
    many = task.inp / "viele"
    many.mkdir()
    for i in range(600):
        (many / f"d{i:03}.txt").write_text("x\n", encoding="utf-8")
    text, err = run(task, "liste")
    assert not err and text.count("\n") <= 502 and "weitere Dateien" in text
    assert len(text) <= file_tools.MAX_RESULT_CHARS


def test_the_tools_agree_on_what_a_file_is(task):
    try:
        (task.inp / "aux.md").write_text("GEHEIM-AUX\n", encoding="utf-8")
    except OSError:
        pytest.skip("the file system refuses the name")
    assert "aux.md" not in run(task, "liste")[0]
    assert "GEHEIM-AUX" not in run(task, "suche", muster="GEHEIM")[0]
    assert run(task, "lies", pfad="in/aux.md")[1]


def test_a_bom_is_dropped_and_lines_split_only_at_newlines(task):
    (task.inp / "bom.md").write_bytes(b"\xef\xbb\xbf# Titel\r\nzwei\r\n")
    assert run(task, "suche", muster="^# Titel", pfad="in/bom.md")[0] == "in/bom.md:1: # Titel"
    (task.inp / "ff.txt").write_text("a\x0cb c\nzweite\n", encoding="utf-8", newline="")
    text, err = run(task, "lies", pfad="in/ff.txt")
    assert text.splitlines()[-1] == "(Zeilen 1 bis 2 von 2)" and "2: zweite" in text
    assert "in/ff.txt (2 Zeilen)" in run(task, "liste")[0]


def test_a_path_that_cannot_be_examined_is_refused_but_a_missing_one_passes(task, monkeypatch):
    real = os.lstat

    def lstat(path, *a, **k):
        if str(path).endswith("prd.md"):
            raise PermissionError("nein")
        return real(path, *a, **k)

    assert file_tools._inside(task, "out/prd.md")          # not written yet: not a link
    monkeypatch.setattr(os, "lstat", lstat)
    with pytest.raises(file_tools.ToolError):
        file_tools._inside(task, "out/prd.md")
    monkeypatch.undo()
