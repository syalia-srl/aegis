"""A profile: everything the Cursor driver hard-codes, lifted into fields.

The Cursor driver is one profile of this generic ACP driver; Devin is the
other, and both are data, not subclasses. A profile names a command line, a
label and the measured quirks of one ACP agent (spec section 04).

Fields mirror what cursor/* hard-codes today, so the first profile is a
transcription and not a new design:

* ``name``      harness name, transcript ``src`` tag, version-range key
* ``label``     what the card and the first transcript line say
* ``bin``       default executable, overridable per server
* ``argv``      arguments after the executable
* ``env``       extra environment for the child
* ``modes``     permission level -> ACP mode id; empty to never call
                ``session/set_mode``
* ``cancel``    ``"rpc"`` sends ``session/cancel``; ``"kill"`` ends the child
* ``mid_turn``  ``"queue"`` holds prompts typed during a turn
* ``tool_prefix`` how the agent names aegis's MCP tools, so the fold strips it
* ``login``     the line a person reads when the agent answers ``auth_required``
* ``install``   the install command the version check prints
"""

from __future__ import annotations

from dataclasses import dataclass

SERVER = "aegis"
PERMISSIONS = ("read", "write", "auto", "full")


@dataclass(frozen=True)
class Profile:
    name: str
    label: str
    bin: str
    argv: list[str]
    env: dict[str, str]
    modes: dict[str, str]
    cancel: str
    mid_turn: str
    tool_prefix: str
    login: str
    install: str


# Measured on devin 3000.14.30821, ``devin acp --process-model in-process``.
# tool_prefix was confirmed in a real aegis session: Devin calls aegis's tools
# through a generic ``mcp_call_tool`` and names them ``mcp__aegis__<tool>`` in
# ``_meta["cognition.ai/inferenceToolName"]``, which the parser reads.
DEVIN = Profile(
    name="devin",
    label="Devin",
    bin="devin",
    argv=["acp", "--process-model", "in-process"],
    env={},
    modes={"read": "ask", "write": "accept-edits", "auto": "bypass", "full": "bypass"},
    cancel="rpc",
    mid_turn="queue",
    tool_prefix=f"mcp__{SERVER}__",
    login="Run 'devin auth login' first",
    install="curl -fsSL https://cli.devin.ai/install.sh | sh",
)

BUILTIN = (DEVIN,)


def profile_named(name: str) -> Profile | None:
    for p in BUILTIN:
        if p.name == name:
            return p
    return None
