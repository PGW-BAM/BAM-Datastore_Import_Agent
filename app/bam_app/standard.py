"""bam-masterdata is a living project: fetch it fresh from GitHub, rebuild the catalog, compare with last time.

The clone belongs to the app. Nothing here trusts its state: local changes are thrown away, a broken clone is set
aside and made anew, and whatever goes wrong ends in an Update that says what kind of problem it is. update() never
raises; the workspace keeps working with the catalog it has.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import backend

URL = "https://github.com/BAMresearch/bam-masterdata.git"
CLONE = backend.STANDARD_CLONE      # for readers only: nothing uses it as a default, backend.STANDARD_CLONE is read at call time
MAX_AGE_CHECK = 3600        # seconds: do not ask GitHub again within the hour
MAX_AGE_SEND = 24 * 3600    # seconds: checkpoint D needs a check at most this old
RETRY_AFTER = 600           # seconds: after a failed check, wait this long before the next automatic one
LOCK_WAIT = 120             # seconds to wait for another window of the app that is updating the clone

# what the app's git may see of the person's environment: enough to reach GitHub through the institute's proxy,
# nothing that is a key or a token
ENV_KEEP = frozenset({
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "TEMP", "TMP", "TMPDIR",
    "USERPROFILE", "HOME", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR",
    "GIT_SSL_CAINFO", "CURL_CA_BUNDLE", "XDG_CONFIG_HOME",
})
# git never asks, never runs a hook or a helper of the person, and gives up on a connection that stands still
GIT = ["git", "-c", "credential.helper=", "-c", "core.askPass=", "-c", "core.fsmonitor=false",
       "-c", f"core.hooksPath={os.devnull}", "-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30",
       "-c", "advice.detachedHead=false"]

# what git says when GitHub cannot be reached; anything else that fails in clone or fetch is a problem of the folder
NETWORK = re.compile(r"could not resolve|failed to connect|couldn.t connect|timed out|timeout|proxy|ssl|tls|certificate|"
                     r"unable to access|connection|unreachable|could not read from remote|does not appear to be a git "
                     r"repository|not found|rpc failed|early eof|http", re.I)
MARKER = "bam_app"     # file in .git: this clone was made by the app and may be reset at will

REASONS = {
    "git": "Git ist auf diesem Rechner nicht installiert oder nicht im Suchpfad. Ohne Git kann die App den Standard "
           "nicht von GitHub holen.",
    "network": "GitHub ist nicht erreichbar (Netz, Proxy oder Zeitüberschreitung).",
    "ref": "Den Stand „{ref}“ gibt es in bam-masterdata nicht, weder als Zweig noch als Marke.",
    "clone": "Die lokale Kopie von bam-masterdata lässt sich nicht aktualisieren ({clone}). Hilft ein neuer Versuch nicht, "
             "können Sie diesen Ordner löschen; die App holt ihn dann neu.",
    "busy": "Ein anderes Fenster der App aktualisiert den Standard gerade. Bitte gleich noch einmal versuchen.",
    "build": "Der neue Stand von bam-masterdata lässt sich nicht auswerten. Die App arbeitet mit dem bisherigen "
             "Katalog weiter.",
}


@dataclass
class Update:
    fresh: bool           # True: GitHub answered, the checkout is on the newest state of ref and the catalog matches it
    ref: str
    sha: str = ""         # the commit the catalog of the workspace was made from, as far as known
    date: str = ""        # commit date
    checked_at: str = ""  # when GitHub answered (UTC, ISO); empty when it did not
    rebuilt: bool = False
    kind: str = ""        # why it is not fresh: git | network | ref | clone | busy | build
    reason: str = ""      # the same for the person, a whole German sentence
    detail: str = ""      # what git or the builder said, for the log


class _Stop(Exception):
    def __init__(self, kind: str, detail: str = ""):
        super().__init__(kind)
        self.kind, self.detail = kind, detail
        self.repair = False      # True: an existing clone could not be brought up to date; a new clone may help


def _env() -> dict:
    with backend._LOCK:        # a tool run may be changing os.environ right now
        env = {k: v for k, v in os.environ.items() if k.upper() in ENV_KEEP}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="", SSH_ASKPASS="", LC_ALL="C")
    return env


def _git(*args: str, clone: Path | None = None, timeout: int = 180) -> tuple[int, str, str]:
    """Run git. (exit code, stdout, stderr). Output goes to files, not pipes: on Windows a helper process that
    survives the timeout would otherwise keep the pipe open and the app waiting."""
    cmd = GIT + (["-C", str(clone)] if clone is not None else []) + list(args)
    try:
        out, err = tempfile.TemporaryFile(), tempfile.TemporaryFile()
    except OSError as e:
        raise _Stop("clone", f"Ordner für temporäre Dateien nicht benutzbar: {e}") from None
    with out, err:
        try:
            code = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=timeout, env=_env()).returncode
        except FileNotFoundError:
            raise _Stop("git") from None
        except subprocess.TimeoutExpired:
            raise _Stop("network", f"git {args[0]}: keine Antwort nach {timeout} Sekunden") from None
        except OSError as e:
            raise _Stop("clone", f"git {args[0]}: {e}") from None
        texts = []
        for stream in (out, err):
            stream.seek(0)
            texts.append(stream.read().decode("utf-8", errors="replace").strip())
    return code, texts[0], texts[1]


def _usable(clone: Path) -> tuple[bool, str]:
    """(git can read the folder, what git said when not)"""
    if not (clone / ".git").exists():
        return False, ""
    code, _, err = _git("rev-parse", "--git-dir", clone=clone)
    return code == 0, err


def _head(clone: Path) -> tuple[str, str]:
    """(commit, commit date) of the checkout, or ("", "") when there is none that git can read."""
    try:
        if not (Path(clone) / ".git").exists():
            return "", ""
        code, sha, _ = _git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", clone=clone)
        if code != 0 or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            return "", ""
        return sha, _git("log", "-1", "--format=%cs", clone=clone)[1]
    except Exception:  # noqa: BLE001 - only used to describe a failure
        return "", ""


def _try_lock(handle) -> bool:
    """Take the lock on an open file without waiting. The operating system drops it when the process ends."""
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


@contextmanager
def _locked(clone: Path):
    """One update of the clone at a time, across all windows and workspaces of the person. The lock file stays;
    what counts is the lock on it, which cannot be left behind by a crash."""
    try:
        clone.parent.mkdir(parents=True, exist_ok=True)
        handle = open(clone.parent / (clone.name + ".lock"), "a+b")
    except OSError as e:
        raise _Stop("clone", f"Sperrdatei neben {clone}: {e}") from None
    try:
        deadline = time.monotonic() + LOCK_WAIT
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise _Stop("busy")
            time.sleep(0.5)
        try:
            yield
        finally:
            _unlock(handle)
    finally:
        handle.close()


def _drop_git_locks(clone: Path) -> None:
    """A git that was killed leaves *.lock files behind and every later call fails. Safe here: the app's own lock is
    held and the clone belongs to the app."""
    for here, _dirs, names in os.walk(clone / ".git"):
        for n in names:
            if n.endswith(".lock"):
                try:
                    path = Path(here) / n
                    if path.is_file() and not path.is_symlink():
                        path.unlink()
                except OSError:
                    pass


def _remove_tree(path: Path) -> None:
    """Best effort. Git's object files are read-only, which Windows does not let rmtree delete."""
    link = os.path.islink(path) or bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)      # symlink, junction
    if link or not os.path.isdir(path):
        try:
            os.rmdir(path) if link and os.path.isdir(path) else os.unlink(path)      # the link, never what it points to
        except OSError:
            pass
        return
    for here, _dirs, names in os.walk(path):
        for n in names:
            try:
                os.chmod(os.path.join(here, n), stat.S_IREAD | stat.S_IWRITE)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


def _set_aside(clone: Path) -> None:
    """A folder at the clone path that the app did not make: move it away with its contents, keep only the newest."""
    stamp = f"{clone.name}.kaputt-{datetime.now():%Y%m%d-%H%M%S}"
    aside, n = clone.with_name(stamp), 1
    while os.path.lexists(aside):
        n += 1
        aside = clone.with_name(f"{stamp}-{n}")
    try:
        os.replace(clone, aside)
    except OSError as e:
        raise _Stop("clone", f"{clone} ist keine brauchbare Kopie und lässt sich nicht beiseitelegen: {e}") from None
    for old in clone.parent.glob(clone.name + ".kaputt-*"):
        if old != aside:
            _remove_tree(old)


def fetch(clone: Path, ref: str, url: str = URL) -> str:
    """Like _fetch; an existing clone that cannot be brought up to date is set aside and cloned anew, once."""
    try:
        return _fetch(clone, ref, url)
    except _Stop as e:
        if e.kind != "clone" or not e.repair or "dubious ownership" in e.detail:
            raise            # (a refused ownership would repeat for ever: set aside, cloned anew, refused again)
    _set_aside(Path(clone))
    return _fetch(clone, ref, url)


def _fetch(clone: Path, ref: str, url: str = URL) -> str:
    """Bring the clone to the newest state of a branch or a tag of the remote. Returns the commit. Raises _Stop.

    Only what the remote has counts: a local branch that happens to have the name is never used, local changes and
    stray files are thrown away, and a folder that is no usable clone is set aside and cloned anew.
    """
    clone = Path(clone)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", ref or ""):
        raise _Stop("ref", f"unzulässiger Name: {ref!r}")
    if os.path.lexists(clone):
        ok, err = _usable(clone)
        if "dubious ownership" in err:
            raise _Stop("clone", err)        # setting it aside would only make the next clone fail the same way
        if not (ok and (clone / ".git" / MARKER).is_file()):
            _set_aside(clone)
    existing = os.path.lexists(clone)
    if not existing:
        clone.parent.mkdir(parents=True, exist_ok=True)
        code, _, err = _git("clone", "--quiet", "--no-checkout", "--", url, str(clone), timeout=600)
        if code:
            raise _Stop("network" if NETWORK.search(err) else "clone", err)
        try:
            (clone / ".git" / MARKER).write_text(url, encoding="utf-8")
        except OSError as e:
            raise _Stop("clone", f"{clone}: {e}") from None
    try:
        if existing:
            _drop_git_locks(clone)
            code, _, err = _git("remote", "set-url", "origin", "--", url, clone=clone)
            if code:
                code, _, err = _git("remote", "add", "origin", "--", url, clone=clone)
            if code:
                raise _Stop("clone", err)
            code, _, err = _git("fetch", "--prune", "--prune-tags", "--force", "--tags", "origin", clone=clone)
            if code:
                raise _Stop("network" if NETWORK.search(err) else "clone", err)
        sha = ""
        for name in (f"refs/remotes/origin/{ref}", f"refs/tags/{ref}"):
            code, out, _ = _git("rev-parse", "--verify", "--quiet", name + "^{commit}", clone=clone)
            if code == 0 and out:
                sha = out
                break
        if not sha:
            raise _Stop("ref")
        _checkout(clone, sha)
    except _Stop as e:
        e.repair = existing          # only a clone that was there before can be repaired by making it anew
        raise
    return sha


def _checkout(clone: Path, sha: str) -> None:
    code, _, err = _git("checkout", "--quiet", "--force", "--detach", sha, clone=clone)
    if code == 0:
        code, _, err = _git("clean", "-ffdq", clone=clone)     # not -x: what git ignores may stay
    if code:
        raise _Stop("clone", err)


def age(checked_at: str, now: datetime | None = None) -> float:
    """Seconds since a check. A missing or unreadable time counts as never checked."""
    try:
        return ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(checked_at)).total_seconds()
    except (TypeError, ValueError):
        return float("inf")


def _catalog_sha(cat_file: Path) -> str | None:
    """The commit a workspace catalog was made from; None when there is no catalog that can be read."""
    try:
        data = json.loads(Path(cat_file).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data.get("sha") if isinstance(data, dict) and isinstance(data.get("types"), list) else None


def catalog_commit(ws_root: Path) -> str | None:
    """The commit the workspace catalog was made from; None when there is no catalog that can be read."""
    return _catalog_sha(Path(ws_root) / "generated" / "catalog.json")


def clone_commit(clone: Path | None = None) -> str:
    """The commit of the app's checkout of bam-masterdata; "" when there is none that git can read."""
    return _head(Path(clone) if clone is not None else Path(backend.STANDARD_CLONE))[0]


def update(ws_root: Path, clone: Path | None = None, ref: str = backend.STANDARD_REF, url: str = URL, build=None,
           now: datetime | None = None) -> Update:
    """Make the workspace catalog match the newest standard. Rebuilds only when the commit changed. Never raises."""
    clone = Path(clone) if clone is not None else Path(backend.STANDARD_CLONE)     # looked up now, not at import
    cat_file = Path(ws_root) / "generated" / "catalog.json"
    build = build or backend.build_catalog

    def failed(kind: str, detail: str = "", rebuilt: bool = False, sha: str | None = None) -> Update:
        sha, date = _head(clone) if sha is None else (sha, "")
        return Update(fresh=False, ref=ref, sha=sha, date=date, rebuilt=rebuilt, kind=kind, detail=detail,
                      reason=REASONS[kind].format(ref=ref, clone=clone))

    try:
        with _locked(clone):
            have = _catalog_sha(cat_file)
            try:
                sha = fetch(clone, ref, url)
            except _Stop as e:
                # No connection, but there is a clone from earlier (it is shared by all workspaces of the person):
                # a workspace whose catalog is missing or older than that clone still gets a catalog of it.
                head, rebuilt = _head(clone)[0], False
                if e.kind == "network" and head and have != head:
                    try:
                        _checkout(clone, head)      # a clone that was never checked out has no files to read
                        build(clone, ws_root)
                        rebuilt = True
                    except Exception:  # noqa: BLE001
                        pass
                return failed(e.kind, e.detail, rebuilt)
            if have != sha:
                try:
                    build(clone, ws_root)
                except Exception as e:  # noqa: BLE001 - the newest state of a living project may be broken
                    detail = f"{type(e).__name__}: {e}"
                    if have:
                        try:
                            _checkout(clone, have)      # clone and catalog agree again
                        except _Stop:
                            # the catalog's commit is not in the clone: the broken commit is not the standard either
                            return failed("build", detail + " (Die Kopie ließ sich nicht auf den Stand des Katalogs "
                                                            "zurücksetzen.)", sha=have)
                    return failed("build", detail)
            date = _head(clone)[1]
            return Update(fresh=True, ref=ref, sha=sha, date=date, rebuilt=have != sha,
                          checked_at=(now or datetime.now(timezone.utc)).isoformat(timespec="seconds"))
    except _Stop as e:
        return failed(e.kind, e.detail)
    except Exception as e:  # noqa: BLE001 - the workflow goes on with the catalog it has
        return failed("clone", f"{type(e).__name__}: {e}")


# --------------------------------------------------------------------------------------------
# what changed, and whether it concerns a project


def index(catalog: dict) -> dict[str, list[str]]:
    """code of a type or vocabulary -> what is compared about it. Small enough to keep one per project.

    "prop CODE|data type|vocabulary|mandatory" for every property, own and inherited, and "term CODE" for every term:
    a property that changes its type or becomes mandatory, and a property added to a parent type, show as a change.
    """
    types = [t for t in catalog.get("types") or [] if isinstance(t, dict)]
    own = {(t["class"], p["code"]): p for t in types if t.get("class")
           for p in t.get("properties") or [] if isinstance(p, dict) and p.get("code")}

    def item(p: dict) -> str:
        target = p.get("vocabulary_code") or p.get("object_code") or ""
        return f"prop {p['code']}|{p.get('data_type') or ''}|{target}|{int(bool(p.get('mandatory')))}"

    out: dict[str, list[str]] = {}
    for t in types:
        if not t.get("code"):
            continue
        items = {item(p) for p in t.get("properties") or [] if isinstance(p, dict) and p.get("code")}
        for p in t.get("inherited_properties") or []:
            if isinstance(p, dict) and p.get("code"):
                items.add(item(own.get((p.get("from"), p["code"]), p)))      # what the class it comes from says
        items |= {f"term {x['code']}" for x in t.get("terms") or [] if isinstance(x, dict) and x.get("code")}
        out[t["code"]] = sorted(items)
    return out


def _properties(idx: dict[str, list[str]]) -> set[str]:
    return {e[5:].split("|")[0] for entries in idx.values() for e in entries if e.startswith("prop ")}


def diff(old: dict[str, list[str]], new: dict[str, list[str]]) -> dict:
    changed = []
    for code in sorted(old.keys() & new.keys()):
        added, removed = sorted(set(new[code]) - set(old[code])), sorted(set(old[code]) - set(new[code]))
        if added or removed:
            changed.append({"code": code, "added": added, "removed": removed})
    return {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()), "changed": changed,
            "properties_added": sorted(_properties(new) - _properties(old))}


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _codes(items) -> set[str]:
    return {x["code"] for x in items if isinstance(x, dict) and isinstance(x.get("code"), str)} if isinstance(items, list) else set()


def touches(changes: dict, pdir: Path) -> dict:
    """Which changes of the standard concern this project.

    now_in_standard: the project plans it as new (a type, a vocabulary or a property), and now the standard has it
    used_changed:    the project uses it, and it changed or disappeared
    """
    pdir = Path(pdir)
    text, wanted, wanted_props = "", set(), set()
    for n in ("design.json", "gap-report.md", "spec.json"):
        try:
            text += (pdir / n).read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            pass
    for n in ("design.json", "spec.json"):
        data = _json(pdir / n)
        if not isinstance(data, dict):
            continue
        wanted |= _codes(data.get("object_types")) | _codes(data.get("vocabularies"))
        for t in data.get("object_types") if isinstance(data.get("object_types"), list) else []:
            if isinstance(t, dict):
                wanted_props |= _codes(t.get("properties"))

    def used(code: str) -> bool:
        return f'"{code}"' in text or f"`{code}`" in text

    moved = [c["code"] for c in changes.get("changed") or []] + list(changes.get("removed") or [])
    new = (set(changes.get("added") or []) & wanted) | (set(changes.get("properties_added") or []) & wanted_props)
    return {"now_in_standard": sorted(new), "used_changed": sorted(c for c in moved if used(c) and c not in wanted)}
