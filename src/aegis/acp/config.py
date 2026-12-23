"""What an ACP child is started with, and its catalog. No I/O here.

The generic parts of cursor/config.py, shared by every profile. Cursor keeps
its own copy (cursor/config.py) so nothing here forces a Cursor behaviour on
Devin; Devin's measured quirks live in acp/process.py and acp/profile.py.

Measured on devin 3000.14.30821 (FINDINGS.md):

- The token rides in ``session/new``'s ``mcpServers`` as an HTTP entry with an
  ``X-Aegis-Session`` header: that is the only per-session door the driver
  has, exactly as Cursor does.
- Permissions are answered through ``session/request_permission`` with
  ``allow_once`` / ``allow_always`` / ``reject_once`` options; aegis answers at
  its own level and never picks ``allow_always``, which would outlive the
  session.
- Model and mode are set with ``session/set_config_option`` (configId
  ``"model"`` or ``"mode"``); the answer is the full configOptions list.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from ..claude.control import Catalog, Model, _doc

if TYPE_CHECKING:
    from ..policy import McpServer

SERVER = "aegis"
PERMISSIONS = ("read", "write", "auto", "full")
# The kinds a tool call is reported with, as an ACP agent names them, and the
# row each becomes.
KIND_NAMES = {
    "read": "Read",
    "edit": "Edit",
    "delete": "Edit",
    "move": "Edit",
    "search": "Grep",
    "execute": "Bash",
    "fetch": "WebFetch",
}


def mcp_servers(
    mcp: tuple[str, str] | None, servers: Sequence[McpServer] = ()
) -> list[dict]:
    """What ``session/new`` and ``session/load`` get as ``mcpServers``: the
    aegis endpoint, with this session's token as a header, and ``servers``
    (#960). They travel in JSON-RPC on the child's stdin, values and all."""
    out: list[dict] = []
    if mcp is not None:
        url, token = mcp
        out.append(
            {
                "name": SERVER,
                "type": "http",
                "url": url,
                "headers": [{"name": "X-Aegis-Session", "value": token}],
            }
        )
    for s in servers:
        if s.transport == "http":
            pairs = [{"name": k, "value": v} for k, v in s.headers.items()]
            out.append({"name": s.name, "type": "http", "url": s.url, "headers": pairs})
        else:
            pairs = [{"name": k, "value": v} for k, v in s.env.items()]
            out.append(
                {
                    "name": s.name,
                    "command": s.command,
                    "args": list(s.args),
                    "env": pairs,
                }
            )
    return out


def allows(permission: str, kind: str) -> bool:
    """Whether a level answers a permission request with ``allow_once``.

    Only a shell command (``execute``) is gated between write and auto; a
    level's other requests (a file edit outside the allowlist, a fetch) are
    allowed.
    """
    if permission in ("auto", "full"):
        return True
    if permission == "write":
        return kind != "execute"
    return False


def models_from(entries: list, current: str = "") -> tuple[Model, ...]:
    """The catalog the session answers with, one model per entry.

    An entry names its id under ``modelId`` (Cursor) or ``value`` (Devin's
    configOptions); the resolved id is what ``session/set_model`` or
    ``session/set_config_option`` accepts. ``value`` is the short name the
    person writes in ``.aegis.yaml``; ``label`` is what the agent shows.
    """
    models: list[Model] = []
    for m in entries:
        if not isinstance(m, dict):
            continue
        model_id = str(m.get("modelId") or m.get("value") or "")
        if not model_id:
            continue
        short = model_id.partition("[")[0]
        label = str(m.get("name") or short)
        models.append(
            Model(
                value=short,
                resolved=model_id,
                label=label,
                doc=_doc_of(m),
                efforts=(),
                window=None,
            )
        )
    if current and not any(current in (m.value, m.resolved) for m in models):
        models.append(
            Model(
                value=current,
                resolved=current,
                label=current,
                doc="",
                efforts=(),
                window=None,
            )
        )
    return tuple(models)


def _doc_of(m: dict) -> str:
    return _doc(str(m.get("description") or ""))


def catalog_from(models: list[Model], commands: list[dict]) -> Catalog:
    return Catalog(tuple(commands), tuple(models))


def command_list(entries: list) -> list[dict]:
    """``available_commands_update`` entries as the catalog's commands."""
    out: list[dict] = []
    for c in entries:
        if isinstance(c, dict) and c.get("name"):
            out.append(
                {
                    "name": str(c["name"]),
                    "hint": "",
                    "doc": str(c.get("description") or ""),
                    "source": "acp",
                }
            )
    return out


def tool_name(kind: str, title: str, raw_input: dict[str, Any]) -> tuple[str, dict]:
    """The aegis tool row an ACP call becomes, as ``(name, input)``.

    The title of an MCP call names its server (``aegis: meta``), so it becomes
    the prefixed name the fold strips again; a file tool's ``path`` becomes the
    ``file_path`` every view in ``transcript/describe.py`` reads.
    """
    if title.startswith(f"{SERVER}: "):
        name = f"mcp__{SERVER}__{title.partition(': ')[2]}"
    else:
        name = KIND_NAMES.get(kind) or title.strip() or "Tool"
    if "path" in raw_input and "file_path" not in raw_input:
        raw_input = {**raw_input, "file_path": raw_input["path"]}
    return name, raw_input
