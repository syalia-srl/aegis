"""Claude Code behind the harness interface: ``claude -p`` in stream-json.

A prompt and a slash command are both a user message: Claude runs a line as a
command when its first character is ``/``. Model, effort and permission change
live through control requests (``control.py``).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

import os

from ...harness import Launch, session_env
from ..common import DefaultHarness
from ...harness_ports import CliGenerator, Meter, PriceTable, QuotaSource
from .quota import PROVIDER as CLAUDE_QUOTA
from .prices import prices_for
from ...mcp_servers import by_ref
from . import DEFAULT_BIN, NAME, control
from .control import Catalog
from .process import (
    NATIVE_TOOLS,
    NO_AUTO_MEMORY,
    REPLACED_TOOLS,
    ClaudeProcess,
    build_argv,
)

if TYPE_CHECKING:
    from ...session import SpawnSpec

_SETTERS = {
    "model": control.set_model,
    "effort": control.set_effort,
    "permission": control.set_permission,
}


def isolated_env(home: Path) -> dict[str, str]:
    """An isolated session's environment (#983): ``home`` as Claude Code's
    config dir, holding a link to the person's sign-in and nothing else of
    theirs (no CLAUDE.md, skills, plugins or settings). An empty dir without
    the link starts signed out."""
    own = os.environ.get("CLAUDE_CONFIG_DIR") or str(Path.home() / ".claude")
    link, login_file = home / ".credentials.json", Path(own) / ".credentials.json"
    if login_file.exists() and not link.is_symlink():
        link.symlink_to(login_file)
    return {"CLAUDE_CONFIG_DIR": str(home)}


class ClaudeSession:
    def __init__(self, bin: str, launch: Launch) -> None:
        from ...mcp import mcp_config as build

        mcp_config = None
        disallowed: tuple[str, ...] = ()
        url = launch.mcp[0] if launch.mcp is not None else None
        if url is not None or launch.extra_mcp:
            mcp_config = build(url, launch.extra_mcp)
        if launch.mcp is not None:
            # Without aegis's tools there is nothing to replace them with.
            keep = set(launch.keep_harness_tools)
            disallowed = tuple(t for t in REPLACED_TOOLS if t not in keep)
            if launch.knowledge_native:
                disallowed += tuple(NATIVE_TOOLS)
        env = session_env(launch)
        if launch.extra_mcp:
            refs = by_ref(launch.extra_mcp)[1]
            env = {**(os.environ if env is None else env), **refs}
        if launch.knowledge_native:
            env = {**(os.environ if env is None else env), **NO_AUTO_MEMORY}
        if launch.home is not None:
            env = {**(os.environ if env is None else env), **isolated_env(launch.home)}
        argv = build_argv(
            bin,
            launch.model,
            launch.effort,
            launch.permission,
            launch.resume_id,
            **({"mcp_config": mcp_config} if mcp_config else {}),
            system_prompt=launch.system_prompt,
            add_dirs=launch.read_dirs,
            disallowed=disallowed,
            mcp_names=tuple(m.name for m in launch.extra_mcp),
            own_tools=launch.harness_tools,
            pin_hook=launch.pin_hook,
        )
        self._proc = ClaudeProcess(
            argv,
            launch.cwd,
            launch.stderr_path,
            launch.on_line,
            launch.on_exit,
            env=env,
            cgroup=launch.cgroup,
            via=launch.via,
        )

    @property
    def pid(self) -> int | None:
        return self._proc.pid

    @property
    def running(self) -> bool:
        return self._proc.running

    @property
    def session_id(self) -> str | None:
        return None  # Claude names it in its first init line

    async def start(self) -> None:
        await self._proc.start()

    async def send(self, text: str) -> None:
        await self._proc.write(
            {"type": "user", "message": {"role": "user", "content": text}}
        )

    async def interrupt(self) -> None:
        await self._proc.write(
            {
                "type": "control_request",
                "request_id": f"aegis_interrupt_{time.monotonic_ns()}",
                "request": {"subtype": "interrupt"},
            }
        )

    async def set(self, kind: str, value: str) -> None:
        await _SETTERS[kind](self._proc, value)

    async def catalog(self) -> Catalog:
        return await control.catalog(self._proc)

    async def terminate(self) -> None:
        await self._proc.terminate()


class ClaudeGenerator(CliGenerator):
    def argv(self, binary: str, model: str, schema: type, system: str) -> list[str]:
        import json

        return [
            binary or self.binary,
            "-p",
            "--model",
            model,
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(getattr(schema, "model_json_schema")()),
            "--system-prompt",
            system,
            "--tools",
            "",
            "--setting-sources",
            "",
            "--mcp-config",
            json.dumps({"mcpServers": {}}),
            "--strict-mcp-config",
        ]

    def message(self, system: str, prompt: str, schema: type | None = None) -> str:
        return prompt

    @property
    def available(self) -> bool:
        class _Schema:
            @staticmethod
            def model_json_schema():
                return {}

        sample = self.argv(self.binary, "model", _Schema, "")
        return "--tools" in sample and sample[sample.index("--tools") + 1] == ""


class ClaudeMeter(Meter):
    def billing(
        self, key_source: str | None, model: str | None, account: str | None
    ) -> str:
        if key_source not in (None, "none"):
            return "api"
        return account or "api"

    def fee_window(self) -> str | None:
        return "weekly_all"


class ClaudeCode(DefaultHarness):
    name = NAME
    src = "claude"
    label = "Claude Code"
    default_bin = DEFAULT_BIN
    sign_in_label = "Claude"
    steers_mid_turn = True  # a user message read at the next tool boundary
    steers_notices = True
    mcp_transports = frozenset({"http", "stdio"})
    contains = frozenset({"harness_tools", "isolated"})
    tool_prefix = "mcp__aegis__"
    native_locks = True
    keeps_background = True
    cleans_resume = True
    sign_in = True
    sign_in_note = "official"
    cascade_offered = True
    settings_agent = True
    cache_ttl_s = 3600
    park_measured = True
    replaceable_tools = tuple(REPLACED_TOOLS)
    scan_prices = True
    keeps_shell_cwd = True

    def __init__(self, bin: str) -> None:
        self.bin = bin
        self.generator = ClaudeGenerator(bin)
        self.pricer = PriceTable(prices_for)
        self.quota = QuotaSource((CLAUDE_QUOTA,))
        self.meter = ClaudeMeter()

    def propose(self, found, taken=()) -> list[dict]:
        return [
            {
                "name": "opus",
                "harness": self.name,
                "model": "opus",
                "effort": "high",
                "permission": "full",
            }
        ]

    def resume_leftovers(
        self, resume_id: str, *, state_root, log_id: str, claude_home
    ) -> list:
        from pathlib import Path

        if not resume_id:
            return []
        projects = Path(claude_home) / "projects"
        if not projects.is_dir():
            return []
        found = []
        for path in projects.glob(f"*/{resume_id}.jsonl"):
            found.append(("claude", path))
            found.append(("claude", path.with_suffix("")))
        return found

    def pool(self, model: str | None) -> str | None:
        return "claude"

    def launch_extras(self, native) -> dict:
        return {
            "env": {},
            "pin_hook": None if native is None else native.claude_hook,
            "pin_plugin": None,
        }

    def classify(self, text: str):
        from ...cascade import CLAUDE_LIMIT, PROVIDER, QUOTA, match_fall

        return match_fall(
            [
                (CLAUDE_LIMIT, "pool", True),
                *((pattern, "model", True) for pattern in QUOTA),
                *((pattern, "model", False) for pattern in PROVIDER),
            ],
            text,
        )

    def install_command(self, r, path: str | None, raw_version: str | None):
        if "/.local/share/claude/versions/" in (path or ""):
            return f"claude install {r.max_s}", (
                "The native build updates itself unless DISABLE_AUTOUPDATER=1 is set,"
                " so a pinned version does not stay pinned.",
            )
        return None

    def process(self, launch: Launch) -> ClaudeSession:
        return ClaudeSession(self.bin, launch)

    async def probe(self, spec: SpawnSpec, stderr_path: Path) -> Catalog:
        return await control.probe(
            self.bin, spec.model, spec.effort, spec.permission, spec.cwd, stderr_path
        )
