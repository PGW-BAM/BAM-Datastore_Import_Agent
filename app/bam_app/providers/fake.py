"""A provider without AI: a handler writes the files. For tests and demonstrations."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

from .base import Probe, RunResult, Task


class FakeProvider:
    id = "fake"

    def __init__(self, handler: Callable[[Task], RunResult | None]):
        self.handler = handler
        self.calls: list[Task] = []

    def probe(self) -> Probe:
        return Probe(ready=True, state="bereit")

    def run(self, task: Task, on_event: Callable[[str], None] | None = None) -> RunResult:
        self.calls.append(task)
        result = self.handler(task)
        return result if isinstance(result, RunResult) else RunResult(ok=True)


def replay(source: Path) -> Callable[[Task], None]:
    """Handler that copies the task's writable files from a folder with finished results."""

    def handler(task: Task) -> None:
        for rel in task.writable:
            src = Path(source) / rel
            if src.is_file():
                dst = task.out / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(src, dst)

    return handler
