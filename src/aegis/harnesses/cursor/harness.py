"""Cursor behind the harness interface: ``cursor-agent acp`` over stdio."""

from __future__ import annotations

from pathlib import Path

from ..events import Catalog
from ...harness import Launch
from ..common import DefaultHarness
from ...harness_ports import CliGenerator, PriceTable, QuotaSource
from .quota import PROVIDER as CURSOR_QUOTA
from .prices import cursor_prices_for
from . import DEFAULT_BIN, NAME
from .config import SERVER
from .process import CursorProcess, probe
from .stream import LABEL


class CursorGenerator(CliGenerator):
    asks_schema_in_message = True

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        return [
            binary or self.binary,
            "-p",
            "--model",
            model,
            "--output-format",
            "json",
            "--mode",
            "ask",
        ]

    @property
    def available(self) -> bool:
        sample = self.argv(self.binary, "model", type("S", (), {}), "")
        return "--mode" in sample and sample[sample.index("--mode") + 1] == "ask"


class Cursor(DefaultHarness):
    name = NAME
    src = "cursor"
    label = LABEL
    default_bin = DEFAULT_BIN
    steers_mid_turn = False  # the process queues mid-turn input itself
    steers_notices = False
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset()
    # Cursor shows MCP tools under their bare name (measured: ``meta``), so
    # the fold strips aegis's prefix from what it prefixes.
    tool_prefix = f"mcp__{SERVER}__"
    context_estimated = True
    park_measured = True

    def __init__(self, bin: str) -> None:
        self.bin = bin
        self.generator = CursorGenerator(bin)
        self.pricer = PriceTable(cursor_prices_for, estimated=True)
        self.quota = QuotaSource((CURSOR_QUOTA,))

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        if not resume_id or "/" in resume_id or "\\" in resume_id:
            return []
        found = []
        for root in (Path.home() / ".cursor", Path.home() / ".config" / "cursor"):
            if not root.is_dir():
                continue
            found.extend(
                ("cursor", path) for path in root.rglob("*") if resume_id in path.name
            )
        return found

    def pool(self, model: str | None) -> str | None:
        return "cursor"

    def install_command(self, r, path: str | None, raw_version: str | None):
        return "curl https://cursor.com/install -fsS | bash", (
            "Cursor's own installer, which always installs its latest build;"
            " `npm install -g cursor-agent` is a different, unrelated package.",
        )

    def process(self, launch: Launch) -> CursorProcess:
        return CursorProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.bin, spec.cwd, stderr_path, spec.model)
