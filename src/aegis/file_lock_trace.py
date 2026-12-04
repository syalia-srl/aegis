"""Write evidence from an Aegis-owned Linux shell launch."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from . import launch

OPTIONS = (
    "-f",
    "-qq",
    "-yy",
    "-s",
    "0",
    "--kill-on-exit",
    "-e",
    "trace=write,pwrite64,writev,pwritev,pwritev2",
    "-e",
    "status=successful",
    "-e",
    "signal=none",
)
# Ignore unfinished, ambiguous, deleted and escaped fd identities. A matching
# row has a positive byte count on the named open fd of a tracee.
WRITE = re.compile(
    rb"^\d+\s+(?:write|pwrite64|writev|pwritev|pwritev2)"
    rb"\(\d+<(/[a-zA-Z0-9_./ @+,=%-]+)>, .*\)\s+= ([1-9]\d*)$"
)


@lru_cache(maxsize=4)
def _usable(executable: str) -> bool:
    try:
        result = launch.run(
            [executable, *OPTIONS, "-o", os.devnull, "/bin/true"], timeout=3
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@dataclass
class Trace:
    command: list[str]
    log: Path
    members: dict[Path, bool]

    def writes(self) -> list[str]:
        found = set()
        try:
            with self.log.open("rb") as stream:
                for line in stream:
                    match = WRITE.fullmatch(line.rstrip(b"\n"))
                    if match is None:
                        continue
                    target = Path(os.fsdecode(match[1]))
                    if target in self.members or any(
                        self.members.get(parent, False) for parent in target.parents
                    ):
                        found.add(str(target))
        except FileNotFoundError:
            pass
        return sorted(found)


@contextmanager
def command(
    argv: list[str], members: dict[Path, bool], executable: str | None
) -> Iterator[Trace | None]:
    if not executable:
        yield None
        return
    with TemporaryDirectory(prefix="aegis-pin-trace-") as directory:
        log = Path(directory) / "writes"
        yield Trace([executable, *OPTIONS, "-o", str(log), *argv], log, members)


def executable() -> str | None:
    path = shutil.which("strace")
    return path if path and _usable(path) else None
