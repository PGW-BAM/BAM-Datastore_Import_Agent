"""What every AI provider looks like to the app. The result of a run is always files under out/."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol


class ProviderError(str, Enum):
    NOT_INSTALLED = "nicht_installiert"
    NOT_LOGGED_IN = "nicht_angemeldet"
    LIMIT = "limit"
    TIMEOUT = "zeit"
    ABORTED = "abbruch"
    OTHER = "sonstiges"


@dataclass(frozen=True)
class Task:
    id: str                    # task name, e.g. "struktur"
    part: str                  # label of the partial run, "" for a single run
    workdir: Path              # contains in/, out/ and AUFGABE.md
    instructions: Path         # AUFGABE.md
    writable: tuple[str, ...]  # file names allowed under out/
    tier: str                  # leicht | mittel | schwer; the adapter picks the model
    max_turns: int
    max_cost: float | None     # USD
    time_limit: int            # seconds

    @property
    def out(self) -> Path:
        return self.workdir / "out"

    @property
    def inp(self) -> Path:
        return self.workdir / "in"


@dataclass
class RunResult:
    ok: bool
    error: ProviderError | None = None
    message: str = ""
    cost: float | None = None
    log: Path | None = None


@dataclass
class Probe:
    ready: bool
    state: str          # bereit | nicht installiert | nicht angemeldet | Version zu alt
    detail: str = ""
    version: str = ""


class Provider(Protocol):
    id: str

    def probe(self) -> Probe: ...

    def run(self, task: Task, on_event: Callable | None = None) -> RunResult: ...


def scrub_env(env: dict, personal_account: bool, key_vars: tuple[str, ...] = ()) -> dict:
    """Environment for a CLI subprocess: never the openBIS token; no API key when the personal login is meant."""
    drop = {"OPENBIS_TOKEN"} | (set(key_vars) if personal_account else set())
    return {k: v for k, v in env.items() if k not in drop}
