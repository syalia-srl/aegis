"""OpenCode behind the harness interface: ``opencode serve`` over HTTP."""

from __future__ import annotations

from pathlib import Path

from ..claude.control import Catalog
from ..harness import Launch
from ..harness_ports import CliGenerator, Meter, Ports, QuotaSource
from ..quota.opencode import PROVIDER as OPENCODE_QUOTA
from .process import OpenCodeProcess, probe
from .stream import LABEL


class OpenCodeGenerator(CliGenerator):
    asks_schema_in_message = True

    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        return [
            binary or self.binary,
            "run",
            "--standalone",
            "--model",
            model,
            "--agent",
            "plan",
            "--format",
            "json",
        ]

    @property
    def available(self) -> bool:
        sample = self.argv(self.binary, "model", type("S", (), {}), "")
        return "--agent" in sample and sample[sample.index("--agent") + 1] == "plan"


class OpenCodeMeter(Meter):
    def billing(
        self, key_source: str | None, model: str | None, account: str | None
    ) -> str:
        if not (model or "").startswith("opencode-go/"):
            return "api"
        return account or "api"

    def fee_window(self) -> str | None:
        return "weekly"


class OpenCode(Ports):
    name = "opencode"
    src = "opencode"
    label = LABEL
    default_bin = "opencode"
    sign_in_label = "OpenCode"
    # A notice written at a tool call is read inside the running turn: measured
    # on 2.1.2 with a real model, 2026-11-30 (#1205). A person's message still
    # waits for the turn to end, which is the route #880 left untested.
    steers_mid_turn = False
    steers_notices = True
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset({"harness_tools", "isolated"})
    tool_prefix = "aegis_"
    native_locks = True
    sign_in = True
    sign_in_paste = True
    dynamic_models = True
    cascade_offered = True
    quota_by_model_prefix = True

    def __init__(self, bin: str) -> None:
        self.bin = bin
        self.generator = OpenCodeGenerator(bin)
        self.quota = QuotaSource((OPENCODE_QUOTA,), by_model_prefix=True)
        self.meter = OpenCodeMeter()

    def check_model(self, model: str) -> str | None:
        if "/" not in model:
            return "an OpenCode model is provider/model, such as opencode-go/deepseek-v4-pro"
        return None

    def pool(self, model: str | None) -> str | None:
        if (model or "").startswith("opencode-go/"):
            return "opencode-go"
        return None

    def launch_extras(self, native) -> dict:
        return {
            "env": {},
            "pin_hook": None,
            "pin_plugin": None if native is None else native.opencode_plugin(),
        }

    def classify(self, text: str):
        from ..cascade import CLAUDE_LIMIT, PROVIDER, QUOTA, match_fall

        return match_fall(
            [
                *((pattern, "model", True) for pattern in QUOTA),
                (CLAUDE_LIMIT, "model", True),
                *((pattern, "model", False) for pattern in PROVIDER),
            ],
            text,
        )

    def credential_probe(self, model: str) -> list[str] | None:
        return [
            self.bin,
            "run",
            "--standalone",
            "-m",
            model,
            "--format",
            "json",
            "Reply with ok",
        ]

    def install_command(self, r, path: str | None, raw_version: str | None):
        p = path or ""
        if "/node_modules/" in p and "/node_modules/opencode-ai/" in p:
            npm = f"npm install -g {r.package}@{r.max_s}"
            return f"npm uninstall -g opencode-ai && {npm}", (
                "The old opencode-ai package must go first,"
                " or its opencode binary shadows the new one.",
            )
        return None

    def process(self, launch: Launch) -> OpenCodeProcess:
        return OpenCodeProcess(self.bin, launch)

    async def probe(self, spec, stderr_path: Path) -> Catalog:
        return await probe(self.bin, spec.cwd, stderr_path)
