"""A group's generated name and title (#1047): what its members work on, in a
kebab-case name and one line, written again each time a member joins or leaves.

The registry calls ``changed`` with a group's key whenever its open members
change. Nothing happens unless ``.aegis.yaml`` names an agent under
``group_names: {agent: <name>}`` (nothing defaults, agents.py). The call waits
``DEBOUNCE_S`` so a queue batch joining at once costs one call, skips a
membership it has already named, and runs through the one-shot path the recap
and /btw share (oneshot.py). A name a person or an agent chose is pinned
(group_store.py): the call then writes the title only.

A person can also ask for the name now (``suggest``, #1262): no debounce, and
the call reads the closed members too, since a finished task still says what
the group was for. It uses ``group_names:``'s agent, else ``btw:``'s, and may
replace a pinned name, because the person asked.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re

from pydantic import BaseModel, Field

from . import oneshot
from .ops import OpError

log = logging.getLogger(__name__)

DEBOUNCE_S = 15.0
TIMEOUT_S = 60
TITLE_MAX = 80
PLAN_ITEMS = 5
CLOSED_ITEMS = 10
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+){1,2}$")


class GroupNameOut(BaseModel):
    name: str = Field(
        description="Two or three lowercase words joined by hyphens, naming the "
        "shared work, such as docs-sweep or billing-api-fix."
    )
    title: str = Field(
        description=f"One line of at most {TITLE_MAX} characters: what the group "
        "is working on now."
    )


SYSTEM = (
    "You name a group of coding agent sessions that work together, from what "
    "each member is doing. `name` is two or three lowercase English words "
    "joined by hyphens, naming the shared goal, not any one member (never a "
    "member's handle). `title` is one plain line, at most "
    f"{TITLE_MAX} characters, saying what the group works on now, in the "
    "language the members' titles and plans are written in. No preamble, no "
    "quotes, no trailing period."
)


def prompt(members: list[dict], closed: list[dict] | None = None) -> str:
    """The members as the model reads them: handle, title, plan, last report;
    then the closed ones, newest first, by handle and title."""
    parts = []
    for m in members:
        lines = [f"- {m['handle']}: {m.get('title') or '(no title)'}"]
        if m.get("worker"):
            lines.append(f"  worker of queue {m['worker']}")
        plan = [i for i in m.get("plan") or [] if i.get("state") != "done"]
        lines += [f"  plan [{i['state']}] {i['text']}" for i in plan[:PLAN_ITEMS]]
        if m.get("report"):
            lines.append(f"  last report: {m['report']}")
        parts.append("\n".join(lines))
    out = "Members of the group:\n" + "\n".join(parts) if parts else ""
    if closed:
        done = "\n".join(
            f"- {m.get('handle')}: {m.get('title') or '(no title)'}"
            for m in closed[:CLOSED_ITEMS]
        )
        out += ("\n\n" if out else "") + "Closed members, finished work:\n" + done
    return out


def clean(value: GroupNameOut) -> tuple[str | None, str]:
    """The name when it is a valid handle-shaped name (else None, keeping the
    old one), and the title cut to one line of ``TITLE_MAX``."""
    name = value.name.strip().lower()
    title = " ".join(value.title.split())[:TITLE_MAX].rstrip(" .")
    return (name if NAME_RE.match(name) else None), title


def from_text(text: str) -> GroupNameOut | None:
    """A model that ignores the JSON schema and answers in prose (a cheap or
    free one often does): the first line is the name, the next one the title.
    A line like ``name: docs-sweep`` or a quoted name reads too. None when the
    first line is no valid name."""
    lines = [ln.strip().strip("`\"'*# ") for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None
    name = re.sub(r"^(name|nombre)\s*[:=]\s*", "", lines[0], flags=re.I)
    name = re.sub(r"[\s_]+", "-", name.strip().strip("`\"'*# ")).lower()
    if not NAME_RE.match(name):
        return None
    title = (
        re.sub(r"^(title|titulo|título)\s*[:=]\s*", "", lines[1], flags=re.I)
        if len(lines) > 1
        else ""
    )
    return GroupNameOut(name=name, title=title)


def _member(s) -> dict:
    report = s.standing.get("report") or {}
    return {
        "handle": s.handle,
        "title": s.title,
        "worker": (s.worker or {}).get("queue"),
        "plan": s.standing.get("plan") or [],
        "report": report.get("line"),
    }


class GroupNames:
    """One pending or running call per group; the last membership it named."""

    def __init__(self, app) -> None:
        self.app = app
        self._tasks: dict[str, asyncio.Task] = {}
        self._named: dict[str, frozenset[str]] = {}

    def changed(self, key: str) -> None:
        """A member joined or left ``key``: name it again once things settle."""
        if oneshot.load_generator(self.app.roots.config_root, "group_names") is None:
            return
        if (t := self._tasks.get(key)) is not None:
            t.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no loop: a registry used outside the server
            return
        task = loop.create_task(self._after(key))
        self._tasks[key] = task
        task.add_done_callback(
            lambda t, k=key: (
                self._tasks.pop(k, None) if self._tasks.get(k) is t else None
            )
        )

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t

    async def _after(self, key: str) -> None:
        await asyncio.sleep(DEBOUNCE_S)
        try:
            await self._make(key)
        except Exception:
            log.exception("aegis: naming group %s failed", key)

    async def _make(self, key: str) -> None:
        reg = self.app.sessions
        if reg.groups.get(key) is None:
            self._named.pop(key, None)
            return
        members = [s for s in reg.sessions.values() if s.spec.group == key]
        ids = frozenset(s.log_id for s in members)
        if not members or self._named.get(key) == ids:
            return
        cfg = oneshot.load_generator(self.app.roots.config_root, "group_names")
        if cfg is None or "error" in cfg:
            return
        try:
            value = await self._generate(cfg, members)
        except (oneshot.OneshotError, PermissionError) as e:
            log.warning("aegis: naming group %s: %s", key, e)
            return
        if value is None:
            return
        name, title = clean(value)
        if reg.retitle_group(key, name, title):
            self._named[key] = ids

    async def _generate(self, cfg: dict, members: list, closed: list | None = None):
        """One one-shot call over the members (and the closed ones): the
        generator's answer, or None when it parsed to nothing."""
        out = await oneshot.run(
            oneshot.argv(
                self.app._bin(cfg["harness"]),
                cfg["model"],
                GroupNameOut,
                SYSTEM,
                harness=cfg["harness"],
            ),
            self.app.roots.state_root / "oneshot",
            TIMEOUT_S,
            oneshot.message(
                SYSTEM,
                prompt([_member(s) for s in members], closed),
                cfg["harness"],
            ),
        )
        value, _, _ = oneshot.parse(out, GroupNameOut)
        return value or from_text(oneshot.answer_text(out))

    async def suggest(self, key: str, owner: str | None) -> dict:
        """The person asked for this group's name now (#1262): one call to the
        ``group_names:`` agent, else the ``btw:`` one, over the open members and
        the closed ones. The name replaces a pinned one. ``OpError`` says why
        nothing changed: no group, not yours, no agent named, or the call
        failed."""
        reg = self.app.sessions
        g = reg.groups.get(key)
        if g is None:
            raise OpError("no_group", f"no group {key!r}")
        if (g.owner or owner) != owner:
            raise OpError("not_yours", f"the group {g.name} is not yours")
        root = self.app.roots.config_root
        cfg = next(
            (
                c
                for k in ("group_names", "btw")
                if (c := oneshot.load_generator(root, k))
            ),
            None,
        )
        if cfg is None:
            raise OpError(
                "no_generator",
                "no agent names groups: add `group_names: {agent: <name>}` "
                "(a cheap one) to .aegis.yaml; `btw:`'s agent is used when "
                "group_names is absent",
            )
        if "error" in cfg:
            raise OpError("bad_generator", cfg["error"])
        members = [s for s in reg.sessions.values() if s.spec.group == key]
        closed = reg.group_page(key, self.app.server_name)["closed"]
        if not members and not closed:
            raise OpError("empty_group", f"the group {g.name} has no members to read")
        try:
            value = await self._generate(cfg, members, closed)
        except (oneshot.OneshotError, PermissionError) as e:
            raise OpError("generator_failed", str(e)) from e
        if value is None:
            raise OpError("generator_failed", "the agent's answer had no name")
        name, title = clean(value)
        reg.retitle_group(key, name, title, force=True)
        self._named[key] = frozenset(s.log_id for s in members)
        g = reg.groups.get(key)
        return {"name": g.name, "title": g.title, "agent": cfg["agent"]}
