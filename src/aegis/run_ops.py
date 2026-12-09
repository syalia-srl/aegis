"""``run``: start one agent, send one prompt, return one value.

A run is a normal session that the caller waits on. It is spawned quiet, given
one prompt, and its final message is read from the transcript when the turn
ends. With a JSON Schema, the schema and one instruction ride on the prompt, a
fenced ``json`` block is accepted as the whole message, and a value that does
not validate is sent back with the error, up to ``retries`` times, in the same
session.

The exit code is the contract, so a failure is still a result: the operation
returns it instead of raising, and the CLI prints the value and exits with it.
A run that never starts is another thing: a bad parameter, a scope, quota or
connection refusal raises before the session exists, and the CLI exits 15 so a
script can tell it from a harness that crashed (14). A run inside a run is
carried in ``AEGIS_RUN_DEPTH``; the session it starts gets the next depth, and
depth 4 is refused. A run never has more permission than the caller or than
the agent's own preset (ops.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import re
import time
from typing import TYPE_CHECKING, Any

import jsonschema
from pydantic import BaseModel, Field

from .agents import PERMISSION_ORDER, resolve
from .ops import OpError
from .scopes import check_name

if TYPE_CHECKING:
    from .app import App
    from .ops import Caller
    from .session import Session

# The child's depth, and the tag that carries it to the server for a tool call:
# a harness process's environment reaches its shell, not the server's.
RUN_DEPTH = "AEGIS_RUN_DEPTH"
RUN_DEPTH_TAG = "aegis.run.depth"
MAX_DEPTH = 3

# The marker the retry prompt opens with. The fake harness matches it.
RETRY_MARKER = "AEGIS-RUN-RETRY"

# Exit codes, exactly the contract in the spec. REFUSED is a run that never
# started; FAILED is a harness or session that started and then broke.
OK = 0
NO_MESSAGE = 10
NOT_JSON = 11
SCHEMA_VIOLATION = 12
TIMEOUT = 13
FAILED = 14
REFUSED = 15

# The operations' codes that mean "refused before the session started". The CLI
# turns these into REFUSED and every other OpError into FAILED, so a script can
# tell a refusal from a crash. resolve()'s codes and the host policy's are here
# because a spec that never resolved is a refusal too; the depth and self checks
# raise their own before anything is spawned.
REFUSALS = frozenset(
    {
        "bad_agent",
        "bad_model",
        "bad_params",
        "bad_schema",
        "connection_failed",
        "harness_unsupported",
        "no_agent",
        "out_of_scope",
        "quota_closed",
        "refused",
        "run_depth",
        "run_self",
        "unknown_agent",
    }
)

FENCE = re.compile(r"\A```json[ \t]*\n(.*?)\n```[ \t]*\Z", re.S)


class RunParams(BaseModel):
    model_config = {"extra": "forbid", "populate_by_name": True}

    agent: str = Field(description="The agent preset that runs the session.")
    prompt: str | None = Field(
        None, description="The first message. The CLI reads a file or stdin into it."
    )
    cwd: str | None = Field(None, description="Where the session starts.")
    schema_: str | None = Field(
        None,
        alias="schema",
        description="A JSON Schema (2020-12). Without it the final message is text.",
    )
    timeout_s: int = Field(1800, description="Seconds before the run is a timeout.")
    retries: int = Field(2, description="Schema retries in the same session.")
    permission: str | None = Field(
        None,
        description="read, write, auto or full; the run gets the lowest of it, "
        "the agent's configured permission and the caller's.",
    )
    keep: bool = Field(False, description="Leave the session open when the run ends.")
    allow_self: bool = Field(
        False, description="Let an agent run itself. Refused by default."
    )
    depth: int = Field(
        0,
        description="The depth the CLI read from AEGIS_RUN_DEPTH; a tool call's "
        "depth comes from its session instead.",
    )


def schema_instruction(prompt: str, schema: str) -> str:
    """The caller's prompt with the one instruction and the schema pasted on."""
    return (
        f"{prompt}\n\n"
        "Return exactly one JSON object that matches this JSON Schema, and "
        "nothing else: no prose before or after it.\n"
        f"{schema}"
    )


def retry_prompt(schema: str, problem: str) -> str:
    """The correction a failed value gets, in the same session."""
    return (
        f"{RETRY_MARKER}\n"
        f"Your previous final message did not satisfy the schema: {problem}\n"
        "Return exactly one JSON object that matches this JSON Schema, and "
        "nothing else:\n"
        f"{schema}"
    )


def extract(text: str) -> tuple[Any, str | None]:
    """The value a final message means, or why it is not JSON.

    A lone fenced ```json block is the whole message, as the harnesses often
    wrap structured output; anything else is parsed as-is.
    """
    body = text.strip()
    if (match := FENCE.match(body)) is not None:
        body = match.group(1).strip()
    try:
        return json.loads(body), None
    except json.JSONDecodeError as e:
        return None, f"not JSON: {e.msg} at line {e.lineno} column {e.colno}"


def _path(error: jsonschema.ValidationError) -> str:
    path = getattr(error, "json_path", None)
    if path:
        return path
    parts = ["$"]
    for step in error.absolute_path:
        parts.append(f"[{step}]" if isinstance(step, int) else f".{step}")
    return "".join(parts)


def violation(value: Any, schema: Any) -> str | None:
    """The first schema error, naming the failing path, or None when valid."""
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(value), key=lambda e: list(e.absolute_path))
    if not errors:
        return None
    error = errors[0]
    return f"{_path(error)}: {error.message}"


def schema_hash(schema: str) -> str:
    return hashlib.sha256(schema.encode("utf-8")).hexdigest()


def _prose(s: "Session") -> str:
    """The turn's final assistant message, or an empty string when it said none."""
    last = s.standing.get("last_message")
    if not last:
        return ""
    for entry in reversed(s.entries()):
        if entry.get("id") == last:
            return entry.get("md") or ""
    return ""


async def _wait_turn(s: "Session", before: object) -> str:
    """Wait for the turn whose end is not ``before``; "done" or "failed"."""
    while True:
        if s.status in ("error",) or (s.status == "asleep" and not s.has_finished_turn):
            return "failed"
        ended = s.standing.get("ended")
        if ended is not None and ended is not before and not s.in_turn:
            return "done" if not s.standing.get("turn_error") else "failed"
        if s.status == "asleep":
            # The process ended between turns; no later turn is coming.
            return "failed"
        await asyncio.sleep(0.05)


async def _turn(s: "Session", text: str) -> tuple[str, str]:
    """Send one message and wait for its turn; the outcome and the final message."""
    before = s.standing.get("ended")
    await s.send(text)
    outcome = await _wait_turn(s, before)
    return outcome, _prose(s)


def _outcome(text: str, schema: Any | None) -> tuple[int, Any, str | None]:
    """The exit code, the value, and the error for one final message."""
    if not text.strip():
        return NO_MESSAGE, text, "the session ended with no final message"
    if schema is None:
        return OK, text, None
    value, why = extract(text)
    if why is not None:
        return NOT_JSON, text, why
    if problem := violation(value, schema):
        return SCHEMA_VIOLATION, value, problem
    return OK, value, None


def register_run_ops(app: "App") -> None:
    r = app.registry
    sessions = app.sessions

    @r.op(
        "run",
        RunParams,
        agent=True,
        work=True,
        doc=(
            "Start a fresh session of an agent, send one prompt and wait for its "
            "final message. With a schema, return one JSON object that matches it, "
            "retrying in the same session with the validation error. Returns exit "
            "0 (valid or non-empty text), 10 (no final message), 11 (not JSON), "
            "12 (schema violation after retries), 13 (timeout), 14 (harness or "
            "session failure), the value, the session, the agent, the model, the "
            "duration and the schema's SHA-256. The session closes when the run "
            "ends, success or failure, unless keep is true. A run refused before "
            "it starts (a bad parameter, the agent outside the caller's scope, a "
            "closed quota) raises instead, and the CLI exits 15. A run inside a "
            "run stops at depth 3 (AEGIS_RUN_DEPTH); an agent cannot run itself "
            "unless allow_self is true."
        ),
    )
    async def run(p: RunParams, caller: "Caller"):
        parent = (
            sessions.sessions.get(caller.log_id)
            if caller.is_agent and caller.log_id
            else None
        )
        depth = (
            int(parent.spec.tags.get(RUN_DEPTH_TAG, "0"))
            if parent is not None
            else p.depth
        )
        if depth > MAX_DEPTH:
            raise OpError(
                "run_depth",
                f"a run inside a run stops at depth {MAX_DEPTH}; this one is {depth}",
            )
        if parent is not None and not p.allow_self and p.agent == parent.spec.agent:
            raise OpError(
                "run_self",
                f"{p.agent} cannot run itself; pass allow_self to allow it",
            )
        agents, default = app._agents()
        if parent is not None:
            # Same check session.spawn makes: a preset that names its agents
            # keeps a run from reaching one outside that list.
            check_name(parent.spec.scope, "agents", p.agent or default or "")
        if p.prompt is None:
            raise OpError("bad_params", "a run needs a prompt")
        if p.timeout_s < 1 or p.timeout_s > 14400:
            raise OpError("bad_params", "timeout must be from 1 to 14400 seconds")
        if p.retries < 0:
            raise OpError("bad_params", "retries cannot be negative")

        permission = p.permission
        if permission is not None and permission not in PERMISSION_ORDER:
            raise OpError("bad_params", f"no permission {permission!r}")
        base = parent.spec.cwd if parent is not None else app.roots.harness_cwd
        spec = resolve(
            agents,
            default,
            p.agent,
            {"permission": permission},
            app._resolve_cwd(p.cwd, base),
            spawned_by=parent.log_id if parent is not None else None,
            owner=app.who(caller).name,
            within=parent.spec.scope if parent is not None else None,
        )
        # A run's permission is the lowest of three: the agent's configured
        # permission, the flag when given, and the caller's. The flag cannot
        # raise the agent's own ceiling, and neither can the agent raise the
        # caller's.
        configured = next(a.permission for a in agents if a.name == spec.agent)
        limits = [PERMISSION_ORDER.index(configured)]
        if permission is not None:
            limits.append(PERMISSION_ORDER.index(permission))
        if parent is not None:
            limits.append(PERMISSION_ORDER.index(parent.spec.permission))
        spec = dataclasses.replace(spec, permission=PERMISSION_ORDER[min(limits)])
        spec = dataclasses.replace(
            spec, tags={**spec.tags, RUN_DEPTH_TAG: str(depth + 1)}
        )
        spec, gate = app.start_spec(spec, guarded=False)
        if not gate.may_start:
            raise OpError("quota_closed", gate.why or "this server is paused")

        schema = None
        digest = None
        schema_text = p.schema_ or ""
        if p.schema_ is not None:
            try:
                schema = json.loads(p.schema_)
                jsonschema.Draft202012Validator.check_schema(schema)
            except (ValueError, jsonschema.SchemaError) as e:
                raise OpError("bad_schema", f"not a JSON Schema: {e}") from e
            digest = schema_hash(p.schema_)

        started = time.monotonic()
        s: Session | None = None
        code, value, error, message = FAILED, "", None, ""
        try:
            async with asyncio.timeout(p.timeout_s):
                try:
                    s = await sessions.spawn(
                        spec,
                        quiet=True,
                        launch_by="agent" if parent is not None else "person",
                        env={RUN_DEPTH: str(depth + 1)},
                    )
                except FileNotFoundError as e:
                    raise OpError(
                        "harness_not_found", f"cannot run {spec.harness!r}: {e}"
                    ) from e
                except (OSError, TimeoutError) as e:
                    raise OpError(
                        "harness_failed", f"{spec.harness!r} did not start: {e}"
                    ) from e
                text = (
                    schema_instruction(p.prompt, schema_text)
                    if p.schema_ is not None
                    else p.prompt
                )
                outcome, message = await _turn(s, text)
                if outcome == "failed":
                    code, value, error = (
                        FAILED,
                        message,
                        "the harness or the session failed",
                    )
                else:
                    code, value, error = _outcome(message, schema)
                tries = 0
                while (
                    code in (NOT_JSON, SCHEMA_VIOLATION)
                    and schema is not None
                    and tries < p.retries
                ):
                    tries += 1
                    outcome, message = await _turn(
                        s, retry_prompt(schema_text, error or "it did not match")
                    )
                    if outcome == "failed":
                        code, value, error = (
                            FAILED,
                            message,
                            "the harness or the session failed",
                        )
                        break
                    code, value, error = _outcome(message, schema)
        except TimeoutError:
            code, value, error = (
                TIMEOUT,
                "",
                f"the run did not finish within {p.timeout_s} seconds",
            )
            if s is not None:
                with contextlib.suppress(Exception):
                    await s.interrupt()
        finally:
            # The default is to close, whatever the outcome: a run is a tool
            # call, not a tab. keep is the one way to leave it open.
            if s is not None and not p.keep:
                with contextlib.suppress(Exception):
                    await sessions.close(s.log_id)

        if s is None:
            raise OpError("harness_failed", "the session did not start")
        return {
            "value": value,
            "text": message,
            "exit": code,
            "error": error,
            "session": s.log_id,
            "handle": s.handle,
            "agent": spec.agent,
            "model": spec.model,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "schema_sha256": digest,
        }
