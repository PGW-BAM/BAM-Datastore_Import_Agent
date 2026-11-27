"""Regression tests for the task engine: links, all-or-nothing takeover, review inputs, robustness."""

import copy
import json
import os
import shutil
import stat

import pytest

from bam_app import tasks
from bam_app.providers.fake import FakeProvider
from bam_app.state import State
from bam_app.tasks import Ctx, Part, TaskSpec, run_task
from bam_app.workspace import Workspace

SPEC = TaskSpec(id="prd", inputs=("prd.md",), outputs=("note.md",))
HINWEIS = {"art": "hinweis", "stelle": "entwurf.md", "regel": "P4", "text": "Schritte ließen sich bündeln"}
needs_nt = pytest.mark.skipif(os.name != "nt", reason="Windows junctions")


@pytest.fixture(autouse=True)
def prompts(tmp_path, monkeypatch):
    folder = tmp_path / "prompts"
    folder.mkdir()
    for n in ("prd", "struktur", "objektliste", "gegenpruefung", "inventar_auswertung"):
        (folder / f"{n}.md").write_text(f"Anweisung für {n}.", encoding="utf-8")
    (folder / "_regeln.md").write_text("- Nichts erfinden.", encoding="utf-8")
    monkeypatch.setattr(tasks, "PROMPTS", folder)


def make_ctx(root, name, handler, size="klein"):
    ws = Workspace(root)
    state = State.new(ws.project_dir(name))
    state.data["size"] = {"class": size}
    return Ctx(ws=ws, name=name, provider=FakeProvider(handler), state=state)


def write_note(task, text="ok"):
    (task.out / "note.md").write_text(text, encoding="utf-8")


def junction(target, link):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@needs_nt
def test_junction_in_out_is_removed_not_followed(root, name, tmp_path):
    target = tmp_path / "fremd"
    target.mkdir()
    (target / "secret.txt").write_text("geheim", encoding="utf-8")

    def handler(task):
        write_note(task)
        junction(target, task.out / "link")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, SPEC)
    assert res.ok
    assert (target / "secret.txt").read_text(encoding="utf-8") == "geheim"
    assert not os.path.lexists(ctx.provider.calls[0].out / "link")
    assert list(ctx.pdir.rglob("secret.txt")) == []


@needs_nt
def test_junction_named_like_a_writable_folder(root, name, tmp_path):
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("datamodel/x.py",))
    target = tmp_path / "fremd"
    target.mkdir()
    (target / "x.py").write_text("geheim", encoding="utf-8")

    def handler(task):
        write_note(task)
        junction(target, task.out / "datamodel")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, spec)
    assert res.ok
    assert not (ctx.pdir / "datamodel" / "x.py").exists()
    assert (target / "x.py").read_text(encoding="utf-8") == "geheim"


def test_file_symlink_is_not_taken_over(root, name, tmp_path):
    outside = tmp_path / "aussen.txt"
    outside.write_text("geheim", encoding="utf-8")
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("extra.md",))

    def handler(task):
        write_note(task)
        try:
            os.symlink(outside, task.out / "extra.md")
        except OSError:
            pytest.skip("no privilege for symbolic links")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, spec)
    assert res.ok and outside.read_text(encoding="utf-8") == "geheim"
    assert not (ctx.pdir / "extra.md").exists()


def test_takeover_is_all_or_nothing(root, name, monkeypatch):
    spec = TaskSpec(id="prd", inputs=(), outputs=("a.md", "b.md"))
    ctx = make_ctx(root, name, lambda t: [(t.out / n).write_text("neu", encoding="utf-8") for n in ("a.md", "b.md")])
    (ctx.pdir / "a.md").write_text("alt a", encoding="utf-8")
    (ctx.pdir / "b.md").write_text("alt b", encoding="utf-8")
    real = tasks._replace

    def flaky(src, dst):
        if str(src).endswith("b.md.neu"):       # the swap only; the rollback must be able to restore b.md
            raise PermissionError("gesperrt")
        return real(src, dst)

    monkeypatch.setattr(tasks, "_replace", flaky)
    res = run_task(ctx, spec)
    assert not res.ok and res.setup_problem
    assert (ctx.pdir / "a.md").read_text(encoding="utf-8") == "alt a"
    assert (ctx.pdir / "b.md").read_text(encoding="utf-8") == "alt b"
    leftovers = [p for p in ctx.pdir.rglob("*") if ".work" not in p.parts and p.suffix in (".neu", ".alt")]
    assert leftovers == []
    assert not any("übernommen" in e["text"] for e in ctx.state.data["log"])


def test_stale_optional_output_is_removed_but_feedback_keeps_it(root, name):
    spec = TaskSpec(id="prd", inputs=(), outputs=("note.md",), optional_outputs=("hinweise.md",))
    ctx = make_ctx(root, name, write_note)
    (ctx.pdir / "hinweise.md").write_text("alt", encoding="utf-8")
    assert run_task(ctx, spec).ok
    assert not (ctx.pdir / "hinweise.md").exists()
    (ctx.pdir / "hinweise.md").write_text("alt", encoding="utf-8")
    assert run_task(ctx, spec, feedback="mehr").ok
    assert (ctx.provider.calls[-1].out / "hinweise.md").read_text(encoding="utf-8") == "alt"
    assert (ctx.pdir / "hinweise.md").read_text(encoding="utf-8") == "alt"


def review_ctx(root, name, main=None, findings=lambda: []):
    seen = {}

    def handler(task):
        if task.id == "gegenpruefung":
            seen["prd"] = (task.inp / "prd.md").read_text(encoding="utf-8")
            wish = task.inp / "aenderungswunsch.md"
            seen["wish_text"] = wish.read_text(encoding="utf-8") if wish.exists() else None
            seen["aufgabe"] = task.instructions.read_text(encoding="utf-8")
            text = json.dumps({"befunde": findings()})
            (task.out / "befunde.json").write_text(text, encoding="utf-8-sig")
        else:
            if main:
                main(task)
            (task.out / "entwurf.md").write_text("x", encoding="utf-8")

    return make_ctx(root, name, handler, size="mittel"), seen


REVIEWED = TaskSpec(id="struktur", inputs=("prd.md",), outputs=("entwurf.md",))


def test_reviewer_sees_the_original_inputs(root, name):
    ctx, seen = review_ctx(root, name, main=lambda t: (t.inp / "prd.md").write_text("manipuliert", encoding="utf-8"))
    original = (ctx.pdir / "prd.md").read_text(encoding="utf-8")
    assert run_task(ctx, REVIEWED).ok
    assert seen["prd"] == original != "manipuliert"


def test_reviewer_sees_the_change_request(root, name):
    ctx, seen = review_ctx(root, name)
    assert run_task(ctx, REVIEWED, feedback="Bitte Variante B").ok
    assert seen["wish_text"] == "Bitte Variante B" and "in/aenderungswunsch.md" in seen["aufgabe"]


def test_findings_file_with_bom(root, name):
    ctx, _ = review_ctx(root, name, findings=lambda: [HINWEIS])
    res = run_task(ctx, REVIEWED)
    assert res.ok and res.hints == [HINWEIS]


def test_provider_deleting_out_is_survived(root, name):
    calls = []

    def handler(task):
        calls.append(task)
        if len(calls) == 1:
            shutil.rmtree(task.workdir / "out")
        else:
            write_note(task)

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2
    assert "note.md: Datei fehlt" in (calls[1].inp / "pruefung.md").read_text(encoding="utf-8")


def test_next_part_none_at_once_is_one_run(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",), next_part=lambda pdir, outs: None)
    ctx = make_ctx(root, name, write_note, size="groß")
    res = run_task(ctx, spec)
    assert res.ok and res.runs == 1


def test_endless_parts_are_stopped(root, name):
    spec = TaskSpec(id="objektliste", inputs=(), outputs=("note.md",), next_part=lambda pdir, outs: Part("x"))
    ctx = make_ctx(root, name, write_note, size="groß")
    res = run_task(ctx, spec)
    assert res.setup_problem and not res.ok and res.runs == tasks.MAX_PARTS
    assert not (ctx.pdir / "note.md").exists()


def test_check_that_raises_is_a_setup_problem(root, name):
    def check(d):
        raise KeyError("x")

    ctx = make_ctx(root, name, write_note)
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert res.setup_problem and not res.ok and "Interner Fehler" in res.errors[0] and res.runs == 1


def test_hints_are_cleared_by_a_clean_review(root, name):
    box = [[HINWEIS]]
    ctx, _ = review_ctx(root, name, findings=lambda: box[0])
    assert run_task(ctx, REVIEWED).ok
    assert ctx.state.data["notes"]["struktur"] == [HINWEIS]
    box[0] = []
    assert run_task(ctx, REVIEWED).ok
    assert "struktur" not in ctx.state.data["notes"]


def test_work_folder_names_and_run_file(root, name):
    spec = TaskSpec(id="inventar_auswertung", inputs=(), outputs=("note.md",))
    ctx = make_ctx(root, name, write_note)
    assert run_task(ctx, spec).ok and run_task(ctx, spec).ok
    work = ctx.pdir / ".work"
    assert sorted(p.name for p in work.iterdir()) == ["001-inventar_aus", "002-inventar_aus"]
    info = json.loads((work / "001-inventar_aus" / "lauf.json").read_text(encoding="utf-8"))
    assert set(info) == {"task", "part", "tier", "model_tier", "provider", "started"}
    shutil.rmtree(work / "001-inventar_aus")
    assert run_task(ctx, spec).ok
    assert sorted(p.name for p in work.iterdir()) == ["002-inventar_aus", "003-inventar_aus"]


def test_case_of_names_is_corrected(root, name):
    ctx = make_ctx(root, name, lambda t: (t.out / "Note.md").write_text("ok", encoding="utf-8"))
    res = run_task(ctx, SPEC)
    assert res.ok
    assert os.listdir(ctx.provider.calls[0].out) == ["note.md"]
    assert [n for n in os.listdir(ctx.pdir) if n.lower() == "note.md"] == ["note.md"]


def test_failing_state_save_rolls_everything_back(root, name):
    ctx = make_ctx(root, name, write_note)
    before = copy.deepcopy(ctx.state.data)
    real = ctx.state.save
    calls = []

    def save():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("voll")
        return real()

    ctx.state.save = save
    res = run_task(ctx, SPEC)
    assert res.setup_problem and not res.ok
    assert not (ctx.pdir / "note.md").exists()
    assert ctx.state.data == before
    assert not (ctx.pdir / "status.json.tmp").exists() and no_leftovers(ctx.pdir)


def no_leftovers(pdir):
    return [p for p in pdir.rglob("*") if ".work" not in p.parts and p.suffix in (".neu", ".alt")] == []


def tree(pdir):
    return {p.relative_to(pdir).as_posix() for p in pdir.rglob("*") if ".work" not in p.parts}


# ---- second rework ------------------------------------------------------------------------------

@needs_nt
def test_a_junction_at_the_check_scratch_folder(root, name, tmp_path):
    fremd = tmp_path / "fremd"
    fremd.mkdir()

    def check(d):
        scratch = d.work / "check"
        (scratch / "projects").mkdir(parents=True, exist_ok=True)
        (scratch / "projects" / "x.txt").write_text("y", encoding="utf-8")
        return []

    ctx = make_ctx(root, name, lambda t: (write_note(t), junction(fremd, t.workdir / "check")))
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert res.ok
    assert fremd.is_dir() and list(fremd.iterdir()) == []
    scratch = ctx.provider.calls[0].workdir / "check"
    assert not tasks._is_link(scratch) and (scratch / "projects" / "x.txt").is_file()


@needs_nt
def test_b_junction_at_check_with_the_real_validator(root, name):
    from bam_app import validators
    spec = TaskSpec(id="struktur", inputs=(), outputs=("design.json", "design.md"), check=validators.design)

    def handler(t):
        (t.out / "design.json").write_text(json.dumps({"object_types": [], "vocabularies": [], "variants": [], "EVIL": 1}),
                                           encoding="utf-8")
        (t.out / "design.md").write_text("# x", encoding="utf-8")
        junction(root, t.workdir / "check")

    ctx = make_ctx(root, name, handler)
    py, dj = ctx.pdir / "project.yaml", ctx.pdir / "design.json"
    py_before = py.read_bytes()
    dj_before = dj.read_bytes() if dj.exists() else None
    top = {p.name for p in root.iterdir()}
    before = tree(ctx.pdir)
    res = run_task(ctx, spec)
    assert not res.ok
    assert py.read_bytes() == py_before
    assert (dj.read_bytes() if dj.exists() else None) == dj_before
    assert {p.name for p in root.iterdir()} == top
    assert tree(ctx.pdir) - before <= {"design.json", "design.md", "status.json", "STATUS.md"}


@needs_nt
def test_c_no_link_survives_a_run(root, name, tmp_path):
    outside = {}
    for n in ("x", "y", "z"):
        outside[n] = tmp_path / f"fremd_{n}"
        outside[n].mkdir()
        (outside[n] / "f.txt").write_text(n, encoding="utf-8")

    def handler(t):
        write_note(t)
        (t.inp / "sub").mkdir()
        junction(outside["x"], t.workdir / "x")
        junction(outside["y"], t.inp / "y")
        junction(outside["z"], t.inp / "sub" / "z")

    ctx = make_ctx(root, name, handler)
    assert run_task(ctx, SPEC).ok
    work = ctx.provider.calls[0].workdir
    for link in (work / "x", work / "in" / "y", work / "in" / "sub" / "z"):
        assert not os.path.lexists(link)
    assert all((outside[n] / "f.txt").read_text(encoding="utf-8") == n for n in outside)


def test_d_provider_removes_its_work_folder(root, name):
    from bam_app.providers.base import ProviderError
    ctx = make_ctx(root, name, lambda t: shutil.rmtree(t.workdir))
    res = run_task(ctx, SPEC)
    assert not res.ok and res.provider_error is ProviderError.OTHER and "Arbeitsordner" in res.errors[0]


def two_files(t):
    for n in ("a.md", "b.md"):
        (t.out / n).write_text("neu", encoding="utf-8")


TWO = TaskSpec(id="prd", inputs=(), outputs=("a.md", "b.md"))


def old_two(ctx):
    for n in ("a.md", "b.md"):
        (ctx.pdir / n).write_text("alt " + n, encoding="utf-8")


def test_e_failing_rollback_says_what_is_left(root, name, monkeypatch):
    ctx = make_ctx(root, name, two_files)
    old_two(ctx)
    real = tasks._replace

    def broken(src, dst):
        if str(src).endswith("b.md.neu") or str(src).endswith("a.md.alt"):
            raise PermissionError("gesperrt")
        return real(src, dst)

    monkeypatch.setattr(tasks, "_replace", broken)
    res = run_task(ctx, TWO)
    assert res.setup_problem and "nichts geändert" not in res.errors[0]
    assert "a.md" in res.errors[0] and "a.md.alt" in res.errors[0]
    assert (ctx.pdir / "b.md").read_text(encoding="utf-8") == "alt b.md"
    assert (ctx.pdir / "a.md").read_text(encoding="utf-8") == "neu"     # the state the message reports
    assert any("nicht zurückgesetzt" in e["text"] for e in ctx.state.data["log"])
    monkeypatch.setattr(tasks, "_replace", real)
    calls = len(ctx.provider.calls)
    again = run_task(ctx, TWO)
    assert again.setup_problem and "Reste einer abgebrochenen Übernahme" in again.errors[0] and "a.md.alt" in again.errors[0]
    assert len(ctx.provider.calls) == calls


@pytest.mark.parametrize("leftover", ["note.md.alt", "note.md.neu"])
def test_f_leftovers_stop_the_task_before_the_provider(root, name, leftover):
    ctx = make_ctx(root, name, write_note)
    (ctx.pdir / "note.md").write_text("alt", encoding="utf-8")
    (ctx.pdir / leftover).write_text("rest", encoding="utf-8")
    res = run_task(ctx, SPEC)
    assert res.setup_problem and not res.ok and ctx.provider.calls == []
    assert (ctx.pdir / leftover).read_text(encoding="utf-8") == "rest"
    assert (ctx.pdir / "note.md").read_text(encoding="utf-8") == "alt"


def test_g_non_oserror_in_save_is_rolled_back(root, name):
    spec = TaskSpec(id="prd", inputs=(), outputs=("a.md",))
    ctx = make_ctx(root, name, lambda t: (t.out / "a.md").write_text("neu", encoding="utf-8"))
    (ctx.pdir / "a.md").write_text("alt", encoding="utf-8")
    before = copy.deepcopy(ctx.state.data)

    def bad():
        raise TypeError("kaputt")

    ctx.state.save = bad
    res = run_task(ctx, spec)
    assert res.setup_problem and "TypeError" in res.errors[0]
    assert (ctx.pdir / "a.md").read_text(encoding="utf-8") == "alt"
    assert no_leftovers(ctx.pdir) and ctx.state.data == before


def test_h_interruption_in_save_rolls_back_and_passes_through(root, name):
    spec = TaskSpec(id="prd", inputs=(), outputs=("a.md",))
    ctx = make_ctx(root, name, lambda t: (t.out / "a.md").write_text("neu", encoding="utf-8"))
    (ctx.pdir / "a.md").write_text("alt", encoding="utf-8")
    before = copy.deepcopy(ctx.state.data)

    def stop():
        raise KeyboardInterrupt

    ctx.state.save = stop
    with pytest.raises(KeyboardInterrupt):
        run_task(ctx, spec)
    assert (ctx.pdir / "a.md").read_text(encoding="utf-8") == "alt"
    assert no_leftovers(ctx.pdir) and ctx.state.data == before


def fail_status_once(ctx):
    real = ctx.state.status_md
    calls = []

    def md():
        calls.append(1)
        if len(calls) == 1:
            raise OSError("voll")
        return real()

    ctx.state.status_md = md


def test_i_state_files_come_back_byte_for_byte(root, name):
    ctx = make_ctx(root, name, write_note)
    ctx.state.save()
    ctx.state.save()
    names = ("status.json", "status.json.bak", "STATUS.md")
    before = {n: (ctx.pdir / n).read_bytes() for n in names}
    fail_status_once(ctx)
    res = run_task(ctx, SPEC)
    assert res.setup_problem
    assert {n: (ctx.pdir / n).read_bytes() for n in names} == before
    assert not (ctx.pdir / "status.json.tmp").exists()
    assert not (ctx.pdir / "note.md").exists()


def test_i_fresh_project_stays_without_state_files(root, name):
    ctx = make_ctx(root, name, write_note)
    for n in ("status.json", "status.json.bak", "STATUS.md"):
        assert not (ctx.pdir / n).exists()
    fail_status_once(ctx)
    res = run_task(ctx, SPEC)
    assert res.setup_problem
    for n in ("status.json", "status.json.bak", "STATUS.md", "status.json.tmp"):
        assert not (ctx.pdir / n).exists()


def test_j_staging_failure_leaves_nothing(root, name, monkeypatch):
    ctx = make_ctx(root, name, two_files)
    old_two(ctx)
    real = shutil.copyfile

    def copyfile(src, dst, *a, **k):
        if str(dst).endswith("b.md.neu"):
            raise OSError("voll")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(tasks.shutil, "copyfile", copyfile)
    res = run_task(ctx, TWO)
    assert res.setup_problem
    assert [(ctx.pdir / n).read_text(encoding="utf-8") for n in ("a.md", "b.md")] == ["alt a.md", "alt b.md"]
    assert no_leftovers(ctx.pdir)


def test_k_result_changed_after_the_check(root, name):
    def check(d):
        (d.out / "note.md").unlink()
        (d.out / "note.md").mkdir()
        return []

    ctx = make_ctx(root, name, write_note)
    res = run_task(ctx, TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=check))
    assert res.setup_problem and "fehlt im geprüften Ergebnis" in res.errors[0]
    assert not (ctx.pdir / "note.md").exists()


def test_l_unknown_size_class(root, name):
    ctx = make_ctx(root, name, write_note)
    ctx.state.data["size"] = {"class": "riesig"}
    res = run_task(ctx, SPEC)
    assert res.setup_problem and "riesig" in res.errors[0] and ctx.provider.calls == []
    ctx.state.data["size"] = "kaputt"
    res = run_task(ctx, SPEC)
    assert res.setup_problem and "Interner Fehler" in res.errors[0]


def test_m_hard_link_is_not_taken_over(root, name):
    calls = []

    def handler(t):
        calls.append(t)
        if len(calls) == 1:
            try:
                os.link(t.workdir.parent.parent / "prd.md", t.out / "note.md")
            except OSError:
                pytest.skip("no hard links")
        else:
            write_note(t)

    ctx = make_ctx(root, name, handler)
    before = (ctx.pdir / "prd.md").read_bytes()
    res = run_task(ctx, SPEC)
    assert res.ok and res.runs == 2
    assert "Datei fehlt" in (calls[1].inp / "pruefung.md").read_text(encoding="utf-8")
    assert (ctx.pdir / "prd.md").read_bytes() == before


def test_n_clean_out_collision_on_a_case_sensitive_fs(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "Note.md").write_text("falsch", encoding="utf-8")
    (out / "note.md").write_text("richtig", encoding="utf-8")
    if len(os.listdir(out)) != 2:
        pytest.skip("case-insensitive file system")
    tasks._clean_out(out, ("note.md",))
    assert os.listdir(out) == ["note.md"] and (out / "note.md").read_text(encoding="utf-8") == "richtig"


def test_n_has_exact(tmp_path):
    (tmp_path / "Note.md").write_text("x", encoding="utf-8")
    assert not tasks._has_exact(tmp_path / "note.md")
    assert tasks._has_exact(tmp_path / "Note.md")


# ---- third pass: read-only files ----------------------------------------------------------------

@pytest.fixture(autouse=True)
def writable_again(tmp_path):
    yield
    for p in [tmp_path, *tmp_path.rglob("*")]:
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | (stat.S_IEXEC if p.is_dir() else 0))
        except OSError:
            pass


def readonly(path):
    os.chmod(path, stat.S_IREAD)


A_SPEC = TaskSpec(id="prd", inputs=(), outputs=("a.md",))


def writes_a(t, text="neu"):
    (t.out / "a.md").write_text(text, encoding="utf-8")


def test_p_read_only_project_file_is_replaced_cleanly(root, name):
    ctx = make_ctx(root, name, writes_a)
    (ctx.pdir / "a.md").write_text("alt", encoding="utf-8")
    readonly(ctx.pdir / "a.md")
    res = run_task(ctx, A_SPEC)
    assert res.ok and (ctx.pdir / "a.md").read_text(encoding="utf-8") == "neu"
    assert not (ctx.pdir / "a.md.alt").exists() and res.notes == []


def test_q_backup_that_cannot_be_deleted_is_reported(root, name, monkeypatch):
    ctx = make_ctx(root, name, writes_a)
    (ctx.pdir / "a.md").write_text("alt", encoding="utf-8")
    real = tasks._delete

    def stuck(path):
        if str(path).endswith("a.md.alt"):
            raise PermissionError("gesperrt")
        return real(path)

    monkeypatch.setattr(tasks, "_delete", stuck)
    res = run_task(ctx, A_SPEC)
    assert res.ok and (ctx.pdir / "a.md").read_text(encoding="utf-8") == "neu" and (ctx.pdir / "a.md.alt").exists()
    assert len(res.notes) == 1 and "a.md.alt" in res.notes[0] and "übernommen" in res.notes[0]
    assert any("nicht gelöscht" in e["text"] for e in ctx.state.data["log"])
    monkeypatch.setattr(tasks, "_delete", real)
    calls = len(ctx.provider.calls)
    again = run_task(ctx, A_SPEC)
    assert again.setup_problem and "a.md.alt" in again.errors[0] and len(ctx.provider.calls) == calls


def test_r_read_only_foreign_file_in_out(root, name):
    def handler(t):
        write_note(t)
        (t.out / "kopie.json").write_text("{}", encoding="utf-8")
        readonly(t.out / "kopie.json")

    ctx = make_ctx(root, name, handler)
    res = run_task(ctx, SPEC)
    assert res.ok and not res.setup_problem
    assert not (ctx.pdir / "kopie.json").exists()
    assert not (ctx.provider.calls[0].out / "kopie.json").exists()


def scratch_check(d):
    (d.work / "check").mkdir(parents=True, exist_ok=True)
    (d.work / "check" / "x.txt").write_text("y", encoding="utf-8")
    return []


CHECKED = TaskSpec(id="prd", inputs=(), outputs=("note.md",), check=scratch_check)


def test_s_read_only_file_named_check(root, name):
    def handler(t):
        write_note(t)
        (t.workdir / "check").write_text("x", encoding="utf-8")
        readonly(t.workdir / "check")

    assert run_task(make_ctx(root, name, handler), CHECKED).ok


def test_t_read_only_file_inside_a_check_folder(root, name):
    def handler(t):
        write_note(t)
        (t.workdir / "check" / "alt").mkdir(parents=True)
        (t.workdir / "check" / "alt" / "y.txt").write_text("y", encoding="utf-8")
        readonly(t.workdir / "check" / "alt" / "y.txt")

    ctx = make_ctx(root, name, handler)
    assert run_task(ctx, CHECKED).ok
    assert not (ctx.provider.calls[0].workdir / "check" / "alt").exists()


def test_u_feedback_seed_of_a_read_only_project_file_is_writable(root, name):
    def handler(t):
        assert os.access(t.out / "a.md", os.W_OK)
        assert (t.out / "a.md").read_text(encoding="utf-8") == "alt"
        writes_a(t, "geändert")

    ctx = make_ctx(root, name, handler)
    (ctx.pdir / "a.md").write_text("alt", encoding="utf-8")
    readonly(ctx.pdir / "a.md")
    res = run_task(ctx, A_SPEC, feedback="Bitte ändern")
    assert res.ok and (ctx.pdir / "a.md").read_text(encoding="utf-8") == "geändert"


def test_v_inputs_are_writable_copies(root, name, tmp_path):
    seen = {}

    def handler(t):
        seen["prd"] = os.access(t.inp / "prd.md", os.W_OK)
        seen["extra"] = os.access(t.inp / "ro.md", os.W_OK)
        write_note(t)

    ctx = make_ctx(root, name, handler)
    readonly(ctx.pdir / "prd.md")
    extra = tmp_path / "ro_quelle.md"
    extra.write_text("x", encoding="utf-8")
    readonly(extra)
    assert run_task(ctx, SPEC, extra={"ro.md": extra}).ok
    assert seen == {"prd": True, "extra": True}


def test_w_state_files_restore_through_a_temporary_name(tmp_path):
    tmp_path = tmp_path / "proj"
    tmp_path.mkdir()
    for n, c in (("status.json", "A"), ("status.json.bak", "B"), ("STATUS.md", "C")):
        (tmp_path / n).write_text(c, encoding="utf-8")
    keep = tasks._StateFiles(tmp_path)
    (tmp_path / "status.json").write_text("X", encoding="utf-8")
    (tmp_path / "status.json.bak").unlink()
    assert keep.restore() == []
    assert [(tmp_path / n).read_text(encoding="utf-8") for n in ("status.json", "status.json.bak", "STATUS.md")] == ["A", "B", "C"]
    assert sorted(os.listdir(tmp_path)) == ["STATUS.md", "status.json", "status.json.bak"]


def test_w_state_file_that_did_not_exist_is_deleted(tmp_path):
    tmp_path = tmp_path / "proj"
    tmp_path.mkdir()
    keep = tasks._StateFiles(tmp_path)
    (tmp_path / "status.json").write_text("X", encoding="utf-8")
    assert keep.restore() == [] and os.listdir(tmp_path) == []
