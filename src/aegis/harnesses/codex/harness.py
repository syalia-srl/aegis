"""Codex behind the harness interface: ``codex app-server`` over stdio."""

from __future__ import annotations

from pathlib import Path

from ..events import Catalog
from ...harness import Launch
from ..common import DefaultHarness
from ...harness_ports import CliGenerator, Meter, PriceTable, QuotaSource
from .quota import PROVIDER as CODEX_QUOTA
from .prices import codex_prices_for
from . import DEFAULT_BIN, NAME
from .config import split_model
from .process import CodexProcess, probe
from .config import SERVER
from .stream import LABEL


class CodexGenerator(CliGenerator):
    asks_schema_in_message = True

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        _, model_id = split_model(model)
        return [
            binary or self.binary,
            "exec",
            "--ephemeral",
            "--model",
            model_id,
            "--json",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "-",
        ]

    @property
    def available(self) -> bool:
        sample = self.argv(self.binary, "openai/model", type("S", (), {}), "")
        return (
            "--sandbox" in sample
            and sample[sample.index("--sandbox") + 1] == "read-only"
        )


class CodexMeter(Meter):
    def billing(
        self, key_source: str | None, model: str | None, account: str | None
    ) -> str:
        return "codex"


class Codex(DefaultHarness):
    name = NAME
    src = "codex"
    label = LABEL
    default_bin = DEFAULT_BIN
    steers_mid_turn = True  # turn/steer
    steers_notices = False  # not yet run with a real model
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset()
    # The name Codex shows the model for aegis's server (config.SERVER).
    tool_prefix = f"mcp__{SERVER}__"
    native_locks = True
    mcp_env_conflict = True
    scan_prices = True
    scan_default_model = ""

    def mcp_conflict(self, servers, environ) -> str | None:
        from .config import env_conflict

        return env_conflict(servers, environ)

    def __init__(self, bin: str) -> None:
        self.bin = bin
        self.generator = CodexGenerator(bin)
        self.pricer = PriceTable(codex_prices_for)
        self.quota = QuotaSource((CODEX_QUOTA,))
        self.meter = CodexMeter()

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        import os

        if not resume_id or "/" in resume_id or "\\" in resume_id:
            return []
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        sessions = home / "sessions"
        if not sessions.is_dir():
            return []
        return [
            ("codex", path) for path in sessions.rglob("*") if resume_id in path.name
        ]

    def check_model(self, model: str) -> str | None:
        if "/" not in model:
            return "a Codex model is provider/model, such as openai/gpt-5.5"
        return None

    def pool(self, model: str | None) -> str | None:
        return "codex"

    def launch_extras(self, native) -> dict:
        env = {}
        if native is not None:
            from ... import file_lock_native

            env[file_lock_native.SOCKET_ENV] = str(native.path)
        return {"env": env, "pin_hook": None, "pin_plugin": None}

    def process(self, launch: Launch) -> CodexProcess:
        return CodexProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.bin, spec.cwd, stderr_path, spec.model)
