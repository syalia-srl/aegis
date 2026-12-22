"""One tool-less generation call: the path the recap and /btw share.

Claude's flags were measured in the legacy driver
(``legacy/aegis/drivers/claude.py``, ``_oneshot_argv``): ``--tools ""`` and
``--system-prompt`` stop that call going agentic, while OpenCode and Codex use
their non-interactive, read-only commands. Each caller names its agent under
its own key in ``.aegis.yaml``; nothing defaults (agents.py).

``parse`` keeps an answer only when it validates against the call's schema.
Claude Code is given that schema with ``--json-schema``. Codex is given it as
a file with ``--output-schema``, which ``run`` writes into the call's working
directory before the child starts. OpenCode's one-shot command has no schema
flag this CLI honors, and a free model answers in prose unless the prompt asks
for the object, so ``message`` appends that request for OpenCode and Codex.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from . import launch
from .agents import ConfigError, load_agents, read_config
from .codex.config import split_model

T = TypeVar("T", bound=BaseModel)


# The harnesses ``argv`` can make a one-shot call with.
HARNESSES = ("claude-code", "opencode", "codex")


class OneshotError(Exception):
    """Why a call left nothing to parse, in words a person reads."""


def load_generator(config_root: Path, key: str) -> dict | None:
    """``<key>: {agent: <name>}``: None when absent, else the agent or why not."""
    try:
        raw = read_config(config_root).get(key)
    except ConfigError as e:
        return {"error": str(e)}
    if raw is None:
        return None
    name = raw.get("agent") if isinstance(raw, dict) else None
    if not name:
        return {"error": f"{key}: needs an agent: {key}: {{agent: <name>}}"}
    agent = next((a for a in load_agents(config_root) if a.name == name), None)
    if agent is None:
        return {"error": f"{key}: names agent {name!r}, which agents: does not define"}
    if agent.error:
        return {"error": f"{key}: agent {name!r}: {agent.error}"}
    if agent.harness not in HARNESSES:
        return {
            "error": f"{key}: agent {name!r} runs on {agent.harness}, which has no "
            f"one-shot calls; use one on {', '.join(HARNESSES)}"
        }
    return {"agent": name, "harness": agent.harness, "model": agent.model}


def argv(
    binary: str,
    model: str,
    schema: type[BaseModel],
    system: str,
    *,
    harness: str = "claude-code",
) -> list[str]:
    """One call's argv. The prompt is not here: ``run`` writes ``message(...)``
    on stdin, since an argv is readable by every user on the host and a prompt
    holds a person's transcript."""
    if harness == "claude-code":
        return [
            binary,
            "-p",
            "--model",
            model,
            "--output-format",
            "json",
            "--json-schema",
            json.dumps(schema.model_json_schema()),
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
    if harness == "opencode":
        # With no message argument, run reads it from stdin.
        return [
            binary,
            "run",
            "--standalone",
            "--model",
            model,
            "--agent",
            "plan",
            "--format",
            "json",
        ]
    if harness == "codex":
        _, model_id = split_model(model)
        return [
            binary,
            "exec",
            "--ephemeral",
            "--model",
            model_id,
            "--json",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--output-schema",
            _schema_name(schema),
            "-",  # the prompt is read from stdin
        ]
    raise ValueError(f"unsupported one-shot harness: {harness}")


def _schema_name(schema: type[BaseModel]) -> str:
    """The schema file Codex reads, relative to the one-shot working directory."""
    return f".oneshot-{schema.__name__}.json"


def _asks_for_json(schema: type[BaseModel]) -> str:
    """What a harness with no schema of its own needs in order to answer parse."""
    return (
        "Reply with one JSON object and nothing else: no markdown fence, no prose. "
        "The object must match this schema:\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )


def message(
    system: str,
    prompt: str,
    harness: str = "claude-code",
    schema: type[BaseModel] | None = None,
) -> str:
    """What ``run`` writes on stdin: Claude Code takes the system prompt as a
    flag, the others read it at the head of the message. OpenCode and Codex
    also get the schema, because ``parse`` drops an answer that is not its
    object and OpenCode has no flag that asks for one."""
    text = prompt if harness == "claude-code" else f"{system}\n\n{prompt}"
    if harness == "claude-code" or schema is None:
        return text
    return f"{text}\n\n{_asks_for_json(schema)}"


def _strict_schema(node):
    """A schema Codex will accept: every object closed, every property required.

    Codex rejects ``--output-schema`` unless ``additionalProperties`` is false,
    and its strict mode wants each property named in ``required``. A field with
    a default is optional in the model's own schema, and the answer still
    carries it.
    """
    if isinstance(node, list):
        return [_strict_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _strict_schema(value) for key, value in node.items()}
    if "properties" in out:
        out["required"] = list(out["properties"])
        out["additionalProperties"] = False
    return out


def _write_schema(cwd: Path, argv: list[str], schema: type[BaseModel] | None) -> None:
    """Put the schema where Codex's ``--output-schema`` will read it."""
    if schema is None or "--output-schema" not in argv:
        return
    path = cwd / argv[argv.index("--output-schema") + 1]
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{id(schema)}.tmp")
    tmp.write_text(json.dumps(_strict_schema(schema.model_json_schema())))
    tmp.replace(path)


def _json_values(stdout: str) -> list[dict]:
    """Read one JSON envelope or newline-delimited harness events."""
    values: list[dict] = []
    try:
        value = json.loads(stdout)
    except (ValueError, TypeError):
        value = None
    if isinstance(value, dict):
        values.append(value)
    elif isinstance(value, list):
        values.extend(v for v in value if isinstance(v, dict))
    for line in stdout.splitlines():
        try:
            value = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and value not in values:
            values.append(value)
    return values


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for child in value.values() for text in _strings(child)]
    if isinstance(value, list):
        return [text for child in value for text in _strings(child)]
    return []


def _dicts(value) -> list[dict]:
    if isinstance(value, dict):
        return [value] + [child for item in value.values() for child in _dicts(item)]
    if isinstance(value, list):
        return [child for item in value for child in _dicts(item)]
    return []


def _objects(text: str) -> list[dict]:
    """Find JSON objects embedded in a plain or event-formatted answer."""
    found: list[dict] = []
    decoder = json.JSONDecoder()
    for start, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(text[start:])
        except (ValueError, TypeError):
            continue
        if isinstance(value, dict) and value not in found:
            found.append(value)
    return found


def _number(value, kind: type[float] | type[int]) -> float | int:
    """A bad cost or duration reads as 0, so the answer still lands."""
    try:
        return kind(value or 0)
    except (TypeError, ValueError, OverflowError):
        return kind(0)


def _answer(c: dict, out: type[T]) -> dict:
    """The answer a transport field carries as a serialized object.

    A harness's own ``text`` field can hold the model's JSON answer as a
    string. When that inner object validates, it is the answer, not the
    envelope around it (#1194)."""
    for key, value in c.items():
        if key not in out.model_fields or not isinstance(value, str):
            continue
        for nested in _objects(value):
            try:
                out.model_validate(nested)
            except ValidationError:
                continue
            return nested
    return c


def parse(stdout: str, out: type[T]) -> tuple[T | None, float, int]:
    """The structured answer, cost and time from any supported harness."""
    values = _json_values(stdout)
    cost = 0.0
    ms = 0
    for value in values:
        for key in ("total_cost_usd", "cost_usd", "cost"):
            if key in value:
                cost = _number(value[key], float)
                break
        for key in ("duration_ms", "duration"):
            if key in value:
                ms = int(_number(value[key], int))
                break
    candidates: list[dict] = []
    for value in values:
        candidates.extend(_dicts(value))
        for text in _strings(value):
            candidates.extend(_objects(text))
    for c in candidates:
        try:
            return out.model_validate(_answer(c, out)), cost, ms
        except ValidationError:
            continue
    return None, cost, ms


async def run(
    argv: list[str],
    cwd: Path,
    timeout: float,
    prompt: str,
    schema: type[BaseModel] | None = None,
) -> str:
    """stdout of one call (launch.py). A cancelled caller kills its claude:
    one left running would keep billing. The child inherits the server's
    environment, sign-in included, unchanged."""
    cwd.mkdir(parents=True, exist_ok=True)
    _write_schema(cwd, argv, schema)
    env = {**os.environ, "MAX_THINKING_TOKENS": "0"}
    try:
        proc = await launch.child(
            argv,
            cwd=cwd,
            env=env,
            stdin=launch.PIPE,
            stdout=launch.PIPE,
            stderr=launch.DEVNULL,
            via=launch.resolve_via(),
        )
    except OSError as e:
        raise OneshotError(str(e)) from e
    try:
        out, _ = await asyncio.wait_for(proc.communicate(prompt.encode()), timeout)
    except asyncio.TimeoutError:
        await launch.signal_process_async(proc.pid, signal.SIGKILL)
        await proc.wait()
        raise OneshotError(f"no answer in {timeout:g}s") from None
    except BaseException:
        if proc.returncode is None:
            await launch.signal_process_async(proc.pid, signal.SIGKILL)
            await proc.wait()
        raise
    if proc.returncode != 0:
        raise OneshotError(f"one-shot exited with code {proc.returncode}")
    return out.decode(errors="replace")
