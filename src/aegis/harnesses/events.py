"""Shared harness types and the default harness behavior.

Catalog, Model, ControlError and the stream events are the vocabulary every
harness and the fold share. They live here so no adapter owns them.
``DefaultHarness`` is the abstract harness: it holds the common ports and the
name used when a stored record names none.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

DESC_MAX = 140
_SOURCE = re.compile(r"\s*\(([^()]+)\)\s*$")


@dataclass(frozen=True)
class Model:
    value: str
    resolved: str
    label: str
    doc: str
    efforts: tuple[str, ...]
    # The context window, when the harness's catalog names one (OpenCode).
    window: int | None = None
    # Costs nothing per token and can run an agent: it calls tools and writes
    # text. Only OpenCode's catalog prices its models.
    free: bool = False
    # USD per million tokens: the harness's price (OpenCode's), else the
    # ranking file's list price. ranking.annotate fills these and the scores.
    price_in: float | None = None
    price_out: float | None = None
    # Rank among the models of this harness's catalog, and Artificial
    # Analysis's Coding and Intelligence Indexes; None when unranked.
    rank: int | None = None
    coding: float | None = None
    intelligence: float | None = None
    can_agent: bool = True
    price_source: str | None = None
    sources: dict[str, str] = field(default_factory=dict)

    def wire(self) -> dict:
        return {
            "value": self.value,
            "resolved": self.resolved,
            "label": self.label,
            "doc": self.doc,
            "efforts": list(self.efforts),
            "free": self.free,
            "can_agent": self.can_agent,
            "price_source": self.price_source,
            "sources": self.sources,
            "price_in": self.price_in,
            "price_out": self.price_out,
            "rank": self.rank,
            "coding": self.coding,
            "intelligence": self.intelligence,
        }


def _doc(text: str) -> str:
    """The first sentence, without the trailing ``(source)``, at most DESC_MAX."""
    text = _SOURCE.sub("", text or "").strip()
    first = re.split(r"(?<=\.)\s|\n", text, maxsplit=1)[0].strip()
    return first if len(first) <= DESC_MAX else first[: DESC_MAX - 1] + "…"


@dataclass(frozen=True)
class Catalog:
    commands: tuple[dict, ...]
    models: tuple[Model, ...]

    def has(self, name: str) -> bool:
        return any(c["name"] == name for c in self.commands)

    def model(self, name: str) -> Model | None:
        return next((m for m in self.models if name in (m.value, m.resolved)), None)

    def wire_commands(self, shadowed: Iterable[str]) -> list[dict]:
        skip = set(shadowed)
        return [c for c in self.commands if c["name"] not in skip]

    def wire_models(self) -> list[dict]:
        return [m.wire() for m in self.models]


class ControlError(Exception):
    """A harness answered a control request with an error."""


@dataclass(frozen=True)
class Usage:
    input: int
    cache_creation: int
    cache_read: int
    output: int

    @property
    def context(self) -> int:
        """Tokens in the context window after this message."""
        return self.input + self.cache_creation + self.cache_read + self.output


@dataclass(frozen=True)
class Init:
    session_id: str | None
    model: str | None
    version: str | None
    # Who printed it, for the transcript's first line.
    harness: str = "Claude Code"
    # The session's working directory as the harness reports it: a worktree it
    # entered, or where Claude's Bash was left by a cd. None when not reported.
    cwd: str | None = None


@dataclass(frozen=True)
class Text:
    text: str
    parent: str | None
    usage: Usage | None
    # A harness that updates one part in place (OpenCode) names it; the entry
    # id is then the key. Claude's blocks have none.
    key: str | None = None
    # Claude's whole block names the live entry its deltas drew, which it
    # replaces; a reload saw no delta, so there is none to replace.
    replaces: str | None = None


@dataclass(frozen=True)
class Thinking:
    text: str
    parent: str | None
    usage: Usage | None
    key: str | None = None
    replaces: str | None = None


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict
    parent: str | None
    usage: Usage | None


@dataclass(frozen=True)
class ToolOutput:
    id: str
    text: str
    is_error: bool
    parent: str | None
    patch: list | None = None


@dataclass(frozen=True)
class Echo:
    """A prompt the harness has read: Claude echoes it with
    ``--replay-user-messages``. ``expands`` marks a harness that echoes a slash
    command as its expanded template (OpenCode), never as the line."""

    text: str
    expands: bool = False


@dataclass(frozen=True)
class ExternalUser:
    """A person's message observed outside the composer, with source identity."""

    id: str
    text: str
    source: str


@dataclass(frozen=True)
class Delta:
    """A few more characters of an open text (``prose``) or reasoning
    (``thinking``) part. Folded live and never stored: the part's closing
    update carries the whole text."""

    key: str
    kind: str
    text: str
    # A message's final output count, from its message_delta; the assistant
    # lines before it carry the count at message_start (#938).
    output: int = 0


@dataclass(frozen=True)
class Title:
    """The title the harness generated for the conversation."""

    text: str


@dataclass(frozen=True)
class Step:
    """What one finished model step used (OpenCode's ``session.step.ended``)."""

    usage: Usage
    parent: str | None = None
    context_tokens: int | None = None


@dataclass(frozen=True)
class LocalCommand:
    """A command Claude Code ran itself (``/effort``, ``/context``): a synthetic
    assistant line carrying ``local_command_run``. Claude never echoes it."""

    command: str
    args: str
    text: str


@dataclass(frozen=True)
class CommandEcho:
    """The echo of a prompt command or skill (``/hello world``)."""

    name: str
    args: str


@dataclass(frozen=True)
class CommandOutput:
    """A local command's output replayed as a user line: ``/compact``'s
    ``Compacted``, or the note a ``set_model`` control request leaves."""

    text: str


@dataclass(frozen=True)
class Reset:
    """``/clear`` started a new conversation; the next ``init`` has a new id."""

    trigger: str


@dataclass(frozen=True)
class Result:
    is_error: bool
    subtype: str
    duration_ms: int | None
    cost_usd: float | None
    stop_reason: str | None
    context_window: int | None
    turns: int | None = None
    # A failed turn's own words, which a cascade classifies (cascade.py):
    # Claude Code's result text, OpenCode's "<type>: <message>".
    error_text: str | None = None
    # The turn failed because the harness could not sign in (signin/core.py).
    auth_failed: bool = False


@dataclass(frozen=True)
class RateLimit:
    """The account's usage windows, which Claude Code reports on each turn:
    ``unifiedWindows`` as sent, ``{"five_hour": {"utilization": 0.12,
    "resetsAt": 1792768800}, ...}``. The quota gauges read it (quota/claude.py)."""

    windows: dict


@dataclass(frozen=True)
class Notice:
    """A system line that is not part of any turn: hooks, thinking-token
    estimates, task notices. It never moves a session to working.

    Claude's own tasks (a Bash call, a background command) are reported as
    ``task_started`` and closed by ``task_notification`` with a ``status``;
    a session's open tasks are the ids started and not yet notified."""

    subtype: str
    task_id: str | None = None
    status: str | None = None


@dataclass(frozen=True)
class Compact:
    pre_tokens: int
    post_tokens: int


@dataclass(frozen=True)
class Ignored:
    type: str


@dataclass(frozen=True)
class Garbled:
    raw: str


Event = (
    ExternalUser
    | Init
    | Text
    | Thinking
    | ToolCall
    | ToolOutput
    | Echo
    | LocalCommand
    | CommandEcho
    | CommandOutput
    | Reset
    | Result
    | RateLimit
    | Notice
    | Compact
    | Ignored
    | Garbled
    | Delta
    | Title
    | Step
)

# Events that only occur inside a turn. Anything else on the wire (system
# notices above all) arrives between turns too, and promoting it to a turn
# parked old-tree sessions on a read that never returned. An Echo is the
# harness reading a prompt, which is the first thing a turn does: Cursor's
# queued prompts (its second prompt would cancel the running one) start their
# turn without a send, so their echo is what turns the session back on.
TURN_BEARING = (Text, Thinking, ToolCall, ToolOutput, Echo)
