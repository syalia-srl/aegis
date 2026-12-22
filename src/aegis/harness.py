"""A harness is the agent CLI a session runs: Claude Code, OpenCode, Codex,
Cursor, pi or Freebuff.

``Session`` keeps the store, the fold, the status, the inbox and the card.
Everything it asks of the agent's process goes through ``Process``, and the
fold reads every stored line through the parser its ``src`` tag names
(``transcript.entries.PARSERS``). Adding a harness adds a module behind these
two, never a branch in ``Session``.

The host decides what a process starts with (the MCP URL and this session's
token, the system prompt) and hands it over as a ``Launch``; the harness only
uses it, because how a token reaches the CLI is the harness's business
(``--mcp-config`` for Claude, ``OPENCODE_CONFIG_CONTENT`` for OpenCode).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .claude.control import Catalog
    from .policy import McpServer
    from .session import SpawnSpec


def _no_error(text: str, idle: bool, line: str | None) -> None:
    return None


# Above the 0 the server and unrelated user services run at, so in a host OOM
# the kernel kills a session's tree before the server that holds every session
# (#360). An unprivileged process may raise a score, never lower it.
OOM_SCORE_ADJ = 500


def raise_oom_score(pid: int) -> None:
    """Mark a harness child as the OOM killer's first choice.

    The server writes ``/proc/<pid>/oom_score_adj`` as soon as the spawn
    returns, rather than a ``preexec_fn`` in the child, because a
    ``preexec_fn`` is not safe in a process with threads. By then the child
    has exec'd and is still starting up, so everything it spawns later (tools,
    MCP servers, test runs) inherits the score. Off Linux there is no such
    file, and nothing happens.
    """
    try:
        Path(f"/proc/{pid}/oom_score_adj").write_text(f"{OOM_SCORE_ADJ}\n")
    except OSError:
        pass


@dataclass(frozen=True)
class Launch:
    cwd: Path
    model: str
    effort: str
    permission: str
    resume_id: str | None
    # The aegis MCP endpoint and this session's token; None runs without aegis.
    mcp: tuple[str, str] | None
    system_prompt: str | None
    stderr_path: Path
    on_line: Callable[[str], None]
    on_exit: Callable[[int, list[str]], None]
    # A request that failed outside the event stream: its text, whether it
    # means no turn is running, and the line the person typed, if any.
    on_error: Callable[[str, bool, str | None], None] = _no_error
    # Folders outside the cwd the agent may read: its inbox (attachments.py).
    read_dirs: tuple[Path, ...] = ()
    # The session's cgroup the child joins before it execs (cgroups.py), or
    # None when the server's unit is not delegated.
    cgroup: Path | None = None
    # The session's log id, exported to the child as AEGIS_SESSION so park.strays
    # can find its descendants after they leave its process tree.
    log_id: str | None = None
    # Harness tools the agent keeps although aegis replaces them
    # (claude/process.py REPLACED_TOOLS); other harnesses ignore it.
    keep_harness_tools: tuple[str, ...] = ()
    # The owner's knowledge setting is native: the harness starts without its
    # own skills and memory, which aegis's knowledge tools replace.
    knowledge_native: bool = False
    # The linked server this process reaches the internet through (exit.py).
    via: str | None = None
    # What a host's spawn adds to the child's environment (#959).
    env: Mapping[str, str] = field(default_factory=dict)
    # The MCP servers beside aegis's own, values expanded (App.mcp_for, #960);
    # a driver that writes them into an argv or a file calls mcp_servers.by_ref.
    extra_mcp: tuple[McpServer, ...] = ()
    # False: none of the harness's own tools, only MCP tools (#983).
    harness_tools: bool = True
    # An isolated session's own config directory (isolated_dirs); None reads
    # the person's, as every other session does.
    home: Path | None = None
    pin_hook: str | None = None
    pin_plugin: str | None = None
    # The host's private, session-bound browser bridge, for a web harness.
    web: Callable[[str, dict], Awaitable[dict]] | None = None


# The switches a driver may guarantee (Harness.contains, #983).
CONTAINS = ("harness_tools", "isolated")

# Harnesses a person may run only in a main session that person started and
# drives: the service is ad-supported and its terms exclude automated work.
HUMAN_ONLY = frozenset({"freebuff"})


def human_only_refusal(name: str, *, human: bool = True) -> str | None:
    """Why ``name`` may not run from an automated path, or None when it may."""
    if name in HUMAN_ONLY and not human:
        return (
            f"{name} runs only in a human-directed main session; aegis will not "
            "start or drive it from a queue, workflow, schedule, agent, linked "
            "server or automatic wake"
        )
    return None


def isolated_dirs(state_root: Path, harness: str, log_id: str) -> tuple[Path, Path]:
    """An isolated session's working folder and its harness's config dir. The
    folder is empty and outside any project, since harnesses look up from
    their cwd for project config (a state root inside a project would not do),
    and keeps its path across starts for the harnesses that key a resume by
    cwd. The config dir is one per harness, under the state root."""
    cwd = Path(tempfile.gettempdir()) / f"aegis-{os.getuid()}" / log_id
    cwd.mkdir(mode=0o700, parents=True, exist_ok=True)
    home = state_root / "harness-home" / harness
    home.mkdir(parents=True, exist_ok=True)
    return cwd, home


SESSION_VAR = "AEGIS_SESSION"
URL_VAR = "AEGIS_MCP_URL"
# The MCP header that carries a session's token (mcp.py, call.py).
HEADER = "X-Aegis-Session"
# Sent by ``aegis call`` alone: its output is a program's input, so no notice
# rides on it (notices.py).
SHELL_HEADER = "X-Aegis-Shell"
TOKEN_VAR = "AEGIS_SESSION_TOKEN"


def session_env(
    launch: "Launch", base: Mapping[str, str] | None = None
) -> dict[str, str] | None:
    """The child's environment: ``base`` (the server's own when None) with
    AEGIS_SESSION naming the session. Without a log id, ``base`` unchanged, and
    None (inherit) when there is no base either."""
    if launch.log_id is None:
        return None if base is None else dict(base)
    env = {
        **(os.environ if base is None else base),
        **launch.env,
        SESSION_VAR: launch.log_id,
    }
    if launch.mcp is not None:
        # `aegis call` reads these: the same endpoint and token as the MCP tools.
        env[URL_VAR], env[TOKEN_VAR] = launch.mcp
    return env


class Process(Protocol):
    @property
    def pid(self) -> int | None: ...
    @property
    def running(self) -> bool: ...
    @property
    def session_id(self) -> str | None:
        """The harness's id for the conversation, once the process knows it."""
        ...

    async def start(self) -> None: ...
    async def send(self, text: str) -> None: ...
    async def interrupt(self) -> None: ...
    async def set(self, kind: str, value: str) -> None:
        """Change ``model``, ``effort`` or ``permission``; raises
        ``claude.process.ControlError`` when the harness refuses."""
        ...

    async def catalog(self) -> Catalog: ...
    async def terminate(self) -> None: ...


class Harness(Protocol):
    name: str
    src: str
    label: str
    tool_prefix: str
    # Reads a message sent mid-turn inside that turn (Session.deliver's urgent).
    steers_mid_turn: bool
    # Takes a pending notice that way at each tool call, instead of on the
    # result of an aegis tool. Each one needs a run with a real model first: a
    # harness that hands a steer on as its own message may have it read as a
    # new request.
    steers_notices: bool
    bin: str
    # The transports of the MCP servers it can take besides aegis's (#960).
    mcp_transports: frozenset[str]
    # The product-agent switches it guarantees, out of CONTAINS (#983); a
    # start asking for one it lacks is refused.
    contains: frozenset[str]

    def process(self, launch: Launch) -> Process: ...
    async def probe(self, spec: SpawnSpec, stderr_path: Path) -> Catalog: ...


def terms_refusal(name: str) -> str | None:
    """Why this consumer web adapter may not start, or None for any other."""
    from .web_agent.providers import PROVIDERS

    if (provider := PROVIDERS.get(name)) is None:
        return None
    return provider.assessment.refusal(provider.label)


def harness_for(
    name: str,
    claude_bin: str,
    opencode_bin: str,
    codex_bin: str = "codex",
    cursor_bin: str = "cursor-agent",
    pi_bin: str = "pi",
    freebuff_bin: str = "freebuff",
) -> Harness:
    if name == "claude-code":
        from .claude.harness import ClaudeCode

        return ClaudeCode(claude_bin)
    if name == "opencode":
        from .opencode.harness import OpenCode

        return OpenCode(opencode_bin)
    if name == "codex":
        from .codex.harness import Codex

        return Codex(codex_bin)
    if name == "cursor":
        from .cursor.harness import Cursor

        return Cursor(cursor_bin)
    if name == "pi":
        from .pi.harness import Pi

        return Pi(pi_bin)
    if name == "freebuff":
        from .freebuff.harness import Freebuff

        return Freebuff(freebuff_bin)
    from .web_agent.providers import PROVIDERS

    if provider := PROVIDERS.get(name):
        from .web_agent.harness import WebHarness

        return WebHarness(provider)
    raise ValueError(f"no harness named {name!r}")
