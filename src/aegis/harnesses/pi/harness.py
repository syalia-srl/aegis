"""pi behind the harness interface: ``pi --mode rpc`` over stdio."""

from __future__ import annotations

from pathlib import Path

from ..events import Catalog
from ...harness import Launch
from ..common import DefaultHarness
from ...harness_ports import UnavailableGenerator
from . import DEFAULT_BIN, NAME
from .config import EFFORTS as PI_EFFORTS
from .config import SERVER
from .process import PiProcess, probe
from .stream import LABEL


class Pi(DefaultHarness):
    name = NAME
    src = "pi"
    label = LABEL
    default_bin = DEFAULT_BIN
    steers_mid_turn = True  # a mid-turn message goes as pi's own `steer`
    # Notices still ride on aegis tool results until a run with a real model
    # shows how pi's steer reads one.
    steers_notices = False
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset()
    # pi names MCP tools as Claude Code does (measured: mcp__aegis__meta).
    tool_prefix = f"mcp__{SERVER}__"
    efforts = PI_EFFORTS

    def __init__(self, bin: str) -> None:
        self.bin = bin
        self.generator = UnavailableGenerator(f"{self.label} has no one-shot calls")

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        root = Path(state_root) / "pi"
        found = []
        folder = root / "sessions" / log_id
        if folder.exists():
            found.append(("pi", folder))
        if resume_id:
            path = Path(resume_id)
            try:
                path.resolve().relative_to(root.resolve())
            except (OSError, ValueError):
                return found
            if path.exists() and path != folder:
                found.append(("pi", path))
        return found

    def process(self, launch: Launch) -> PiProcess:
        return PiProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.bin, spec.cwd, stderr_path, spec.model)
