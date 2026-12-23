"""Devin behind the harness interface: ``devin acp`` over stdio, profiled.

The harness is built with a :class:`~aegis.acp.profile.Profile`; Devin is the
only built-in profile. Copy Cursor's harness so the move of Cursor onto this
driver, later, is a change of profile, not a change of code.
"""

from __future__ import annotations

from pathlib import Path

from ..claude.control import Catalog
from ..harness import Launch
from .process import AcpProcess, probe
from .profile import Profile


class AcpHarness:
    def __init__(self, profile: Profile, bin: str) -> None:
        self.profile = profile
        self.name = profile.name
        self.src = profile.name
        self.label = profile.label
        # Mid-turn input is queued by the process itself.
        self.steers_mid_turn = False
        self.steers_notices = False
        self.mcp_transports = frozenset({"http", "stdio"})
        self.contains = frozenset()
        # The agent names aegis's MCP tools under this prefix; the fold strips
        # it again.
        self.tool_prefix = profile.tool_prefix
        self.bin = bin

    def process(self, launch: Launch) -> AcpProcess:
        return AcpProcess(self.profile, self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.profile, self.bin, spec.cwd, stderr_path, spec.model)
