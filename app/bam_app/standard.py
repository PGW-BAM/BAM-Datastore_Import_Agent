"""bam-masterdata is a living project: fetch it fresh from GitHub, rebuild the catalog, compare with last time."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import backend

URL = "https://github.com/BAMresearch/bam-masterdata.git"
CLONE = Path.home() / ".bam_app" / "bam-masterdata"
MAX_AGE_CHECK = 3600        # seconds: do not ask GitHub again within the hour
MAX_AGE_SEND = 24 * 3600    # seconds: checkpoint D needs a check at most this old


@dataclass
class Update:
    fresh: bool           # True: GitHub answered and the checkout is on the newest state of ref
    ref: str
    sha: str = ""
    date: str = ""        # commit date
    checked_at: str = ""  # when GitHub answered (UTC, ISO); empty when it did not
    rebuilt: bool = False
    reason: str = ""      # why it is not fresh


def _env() -> dict:
    """Environment for git and pip: no token, key or password of the person."""
    with backend._LOCK:
        return backend._tool_env()


def _git(clone: Path, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, timeout=timeout, env=_env())


def _head(clone: Path) -> tuple[str, str]:
    if not (Path(clone) / ".git").exists():
        return "", ""
    return _git(clone, "rev-parse", "HEAD").stdout.strip(), _git(clone, "log", "-1", "--format=%cs").stdout.strip()


def fetch(clone: Path, ref: str, url: str = URL) -> tuple[bool, str]:
    """Clone or fetch, then check out the newest state of a branch or a tag. (ok, reason)"""
    clone = Path(clone)
    try:
        if not (clone / ".git").exists():
            clone.parent.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "--quiet", url, str(clone)], capture_output=True, text=True, timeout=600,
                               env=_env())
        else:
            r = _git(clone, "fetch", "--quiet", "--tags", "--prune", "origin")
        if r.returncode:
            return False, (r.stderr or r.stdout).strip() or "git meldet einen Fehler"
        branch = _git(clone, "rev-parse", "--verify", "--quiet", f"origin/{ref}").returncode == 0
        r = _git(clone, "checkout", "--quiet", "--detach", f"origin/{ref}" if branch else ref)
        if r.returncode:
            return False, f"Den Stand „{ref}“ gibt es in bam-masterdata nicht."
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return True, ""


def age(checked_at: str, now: datetime | None = None) -> float:
    return ((now or datetime.now(timezone.utc)) - datetime.fromisoformat(checked_at)).total_seconds()


def update(ws_root: Path, clone: Path = CLONE, ref: str = backend.STANDARD_REF, url: str = URL, build=None,
           now: datetime | None = None) -> Update:
    """Make the workspace catalog match the newest standard. Rebuilds only when the commit changed."""
    ok, reason = fetch(clone, ref, url)
    sha, date = _head(clone)
    if not ok:
        return Update(fresh=False, ref=ref, sha=sha, date=date, reason=reason)
    cat_file = Path(ws_root) / "generated" / "catalog.json"
    have = json.loads(cat_file.read_text(encoding="utf-8")).get("sha") if cat_file.is_file() else None
    rebuilt = have != sha
    if rebuilt:
        (build or backend.build_catalog)(clone, ws_root)
    return Update(fresh=True, ref=ref, sha=sha, date=date, rebuilt=rebuilt,
                  checked_at=(now or datetime.now(timezone.utc)).isoformat(timespec="seconds"))


def index(catalog: dict) -> dict[str, list[str]]:
    """code -> codes of its properties and terms. Small enough to keep one per project."""
    return {t["code"]: sorted({p["code"] for p in t.get("properties") or []} | {x["code"] for x in t.get("terms") or []})
            for t in catalog["types"] if t.get("code")}


def diff(old: dict[str, list[str]], new: dict[str, list[str]]) -> dict:
    changed = []
    for code in sorted(old.keys() & new.keys()):
        added, removed = sorted(set(new[code]) - set(old[code])), sorted(set(old[code]) - set(new[code]))
        if added or removed:
            changed.append({"code": code, "added": added, "removed": removed})
    return {"added": sorted(new.keys() - old.keys()), "removed": sorted(old.keys() - new.keys()), "changed": changed}


def touches(changes: dict, pdir: Path) -> dict:
    """Which changes of the standard concern this project.

    now_in_standard: the project wants to request it as new, and now it exists
    used_changed:    the project uses it, and it changed or disappeared
    """
    pdir = Path(pdir)
    text = "".join((pdir / n).read_text(encoding="utf-8") for n in ("design.json", "gap-report.md", "spec.json")
                   if (pdir / n).is_file())
    wanted: set[str] = set()
    for n in ("design.json", "spec.json"):
        if (pdir / n).is_file():
            data = json.loads((pdir / n).read_text(encoding="utf-8"))
            wanted |= {x["code"] for key in ("object_types", "vocabularies") for x in data.get(key) or []}

    def used(code: str) -> bool:
        return f'"{code}"' in text or f"`{code}`" in text

    moved = [c["code"] for c in changes["changed"]] + changes["removed"]
    return {"now_in_standard": sorted(set(changes["added"]) & wanted),
            "used_changed": sorted(c for c in moved if used(c) and c not in wanted)}


def ensure_installed(clone: Path = CLONE, run=subprocess.run) -> str:
    """bam_masterdata must be importable from the clone (editable install), so that import test and checker
    use the same state as the catalog. Returns "" or the reason why the install failed."""
    spec = importlib.util.find_spec("bam_masterdata")
    if spec and spec.origin and Path(clone).resolve() in Path(spec.origin).resolve().parents:
        return ""
    r = run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
             "-e", str(clone), "pybis==1.37.4"], capture_output=True, text=True, env=_env())
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()
