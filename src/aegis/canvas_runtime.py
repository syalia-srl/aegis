"""Trusted Canvas host operations. Guest dispatch must allowlist its calls."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal
from uuid import UUID

import httpx
from pydantic import Field, JsonValue
from ruamel.yaml import YAML, YAMLError

from . import canvas, canvas_https, canvas_v5, canvas_v5_ops
from .host_connection import RUNTIME_PREFIX, HostConnection
from .ops import Caller, NoParams, OpError

if TYPE_CHECKING:
    from .app import App
    from .canvas_messages import Send

OWNER = (("log_id", "session"),)
MAX_MOUNTS = 64
MAX_ORIGINS = 64
MAX_IN_FLIGHT = 32
MAX_STATE_BYTES = 64 * 1024
MAX_STATE_EVENTS = 64


def presentation(markdown: str) -> dict:
    header = re.match(
        r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|$)", markdown, re.M | re.S
    )
    if header is None:
        return {"markdown": markdown, "styles": "extend"}
    try:
        # The base loader reads scalars as strings and avoids arbitrary tags.
        fields = YAML(typ="base", pure=True).load(header[1])
    except YAMLError:
        return {"markdown": markdown, "styles": "extend"}
    styles = fields.get("styles") if isinstance(fields, dict) else None
    return {
        "markdown": markdown[header.end() :],
        "styles": "replace" if styles == "replace" else "extend",
    }


class ArtifactRef(NoParams):
    log_id: str
    artifact_id: str


class MountRequest(ArtifactRef):
    view_id: UUID


class MountRef(ArtifactRef):
    mount_id: str = Field(min_length=32, max_length=32)


class GrantRequest(ArtifactRef):
    origin: str = Field(max_length=8192)
    enabled: bool = Field(strict=True)


class HTTPSRequest(MountRef):
    request: canvas_https.Request


class StateRequest(MountRef):
    base: int = Field(strict=True, ge=0, le=2**53 - 1)
    data: JsonValue


class StateStatus(MountRef):
    after: int = Field(strict=True, ge=0)


class AdoptionRequest(MountRef):
    base: int = Field(strict=True, ge=1)
    target: int = Field(strict=True, ge=1)
    phase: Literal["prepare", "confirm", "cancel"]


class LaunchRequest(MountRef):
    outcome: Literal["ready", "incompatible", "failed"]


class RecoveryRequest(MountRef):
    action: Literal["reset", "restore"]


def runtime_state(doc: dict) -> dict:
    return doc.setdefault(
        "runtime",
        {
            "active": None,
            "generation": 0,
            "failure": None,
            "data": doc.get("initial_state"),
            "version": 0,
            "recovery": [],
        },
    )


def compatible(doc: dict, before: int, after: int) -> bool:
    before, after = sorted((before, after))
    old = canvas_v5.revision(doc, before)["files"]
    new = canvas_v5.revision(doc, after)["files"]
    return (
        old["artifact.js"] == new["artifact.js"]
        and not any(
            item["restored_from"] is not None for item in doc["revisions"][before:after]
        )
        and canvas_v5.prose_correction(old["artifact.md"], new["artifact.md"])
    )


@dataclass(eq=False)
class Mount:
    id: str
    owner: str
    artifact: str
    executing_revision: int
    starting_version: int
    generation: int
    started: bool = False
    adoption: tuple[int, int] | None = None
    message_confirmation: Send | None = None
    events: list[dict] = field(default_factory=list)
    overflow: int | None = None
    pending: set[asyncio.Task] = field(default_factory=set)

    def close(self) -> None:
        for task in self.pending:
            task.cancel()


def host(caller: Caller) -> HostConnection:
    if caller.is_agent or caller.host is None or not caller.host.live():
        raise OpError("host_required", "A live authenticated browser host is required")
    return caller.host


class CanvasRuntime:
    def __init__(self, app: App):
        self.app = app
        self.https = canvas_https.HTTPS()
        self.windows: dict[HostConnection, dict[UUID, Mount]] = {}
        self.in_flight = 0
        self.register()
        from . import canvas_messages, canvas_notices

        canvas_messages.register(self)
        canvas_notices.register(self)

    def exclude_hosts(self, hosts) -> None:
        for entry in hosts:
            try:
                parsed = canvas_https.destination(f"https://{entry}")
            except OpError:
                continue
            self.https.excluded_hosts.add(parsed.raw_host.decode("ascii"))

    def close(self, connection: HostConnection) -> None:
        for mount in self.windows.pop(connection, {}).values():
            mount.close()

    def resolve(self, p: MountRef, caller: Caller) -> Mount:
        """Resolve identity for future state and notice handlers on this host."""
        mounts = self.windows.get(host(caller), {})
        for mount in mounts.values():
            if (mount.id, mount.owner, mount.artifact) == (
                p.mount_id,
                p.log_id,
                p.artifact_id,
            ):
                self.check_live(mount.owner, mount.artifact, caller)
                return mount
        raise OpError(
            "stale_mount", "The Canvas mount ended or belongs to another host"
        )

    def check_live(
        self, owner: str, artifact: str, caller: Caller, *, write: bool = False
    ) -> None:
        host(caller)
        view = self.app.view_of(owner)
        if view is not None and not self.app.policy.can(
            self.app.who(caller).who, "read", view
        ):
            raise OpError("no_session", "The publishing session is unavailable")
        if (
            write
            and view is not None
            and not self.app.policy.can(self.app.who(caller).who, "write", view)
        ):
            raise OpError("forbidden", "The host may not change this session")
        item = canvas_v5_ops.lookup(self.app.sessions.open(owner), artifact)
        if item.status != "live" or item.canvas_version != 5:
            raise OpError("stale_mount", "The Canvas document is no longer live")

    def identities(self, mount: Mount) -> dict:
        """Called after resolve, immediately before accepting a runtime action."""
        _, doc = canvas_v5_ops.document(
            self.app.sessions.open(mount.owner), mount.artifact
        )
        return {
            "mount_id": mount.id,
            "owner": mount.owner,
            "artifact_id": mount.artifact,
            "executing_revision": mount.executing_revision,
            "published_revision": canvas_v5.revision(doc)["id"],
        }

    def record_state(self, item: Mount, doc: dict, state: dict) -> None:
        event = {"data": state["data"], "version": state["version"]}
        for mounts in self.windows.values():
            for peer in mounts.values():
                if (peer.owner, peer.artifact) != (item.owner, item.artifact):
                    continue
                if (
                    not peer.started
                    or peer.generation != state["generation"]
                    or not compatible(doc, peer.executing_revision, state["active"])
                ):
                    continue
                if len(peer.events) == MAX_STATE_EVENTS:
                    peer.overflow = peer.events.pop(0)["version"]
                peer.events.append({**event, "external": peer is not item})

    @staticmethod
    def previous_snapshot(state: dict) -> dict | None:
        failed = state["failure"]["revision"]
        return next(
            (
                snap
                for snap in reversed(state["recovery"])
                if snap["revision"] is not None and snap["revision"] != failed
            ),
            None,
        )

    @classmethod
    def recovery_options(cls, state: dict) -> dict | None:
        if not state["failure"]:
            return None
        return {
            **state["failure"],
            "restore": cls.previous_snapshot(state) is not None,
        }

    def ledger(self, item: Mount):
        session = self.app.sessions.open(item.owner)
        path, doc = canvas_v5_ops.document(session, item.artifact)
        return session, path, doc, runtime_state(doc)

    @staticmethod
    def snapshot(state: dict) -> None:
        state["recovery"].append(
            {
                "revision": state["active"],
                "data": state["data"],
                "version": state["version"],
            }
        )

    def check_destination(self, origin: str) -> None:
        url = canvas_https.destination(origin)
        self.https.check_host(url)
        if any(
            url.raw_host == httpx.URL(link.url).raw_host.rstrip(b".")
            for link in self.app.links.links()
        ):
            raise OpError("bad_destination", "Aegis peers cannot be HTTPS destinations")

    def grants_path(self, owner: str, artifact: str):
        return (
            self.app.roots.state_root / "canvas-v5-https" / owner / f"{artifact}.json"
        )

    def grants(self, owner: str, artifact: str) -> set[str]:
        path = self.grants_path(owner, artifact)
        try:
            return set(canvas.load(path)["origins"])
        except FileNotFoundError:
            return set()

    def register(self) -> None:
        r = self.app.registry

        @r.op(RUNTIME_PREFIX + "mount", MountRequest, names=OWNER, access="read")
        async def mount(p: MountRequest, caller):
            """Start Interact at the current published revision, replacing this host view."""
            connection = host(caller)
            _, doc = canvas_v5_ops.document(
                self.app.sessions.open(p.log_id), p.artifact_id
            )
            state = runtime_state(doc)
            revision = canvas_v5.revision(
                doc, state["failure"]["revision"] if state["failure"] else None
            )
            mounts = self.windows.get(connection)
            if mounts is None:
                mounts = self.windows[connection] = {}
                connection.cleanup.append(lambda: self.close(connection))
            if p.view_id not in mounts and len(mounts) >= MAX_MOUNTS:
                raise OpError(
                    "mount_limit", "Too many Canvas mounts on this connection"
                )
            key = secrets.token_hex(16)
            item = Mount(
                key,
                p.log_id,
                p.artifact_id,
                revision["id"],
                state["version"],
                state["generation"],
            )
            if previous := mounts.get(p.view_id):
                previous.close()
            mounts[p.view_id] = item
            return {
                **canvas_v5.manifest(doc, revision),
                "mount_id": key,
                "presentation": presentation(revision["files"]["artifact.md"]),
                "initial_state": doc.get("initial_state"),
                "state_data": state["data"],
                "state_version": state["version"],
                "recovery": self.recovery_options(state),
                "artifact_id": item.artifact,
                "executing_revision": item.executing_revision,
                "network_origins": sorted(self.grants(item.owner, item.artifact)),
            }

        @r.op(RUNTIME_PREFIX + "status", MountRef, names=OWNER, access="read")
        async def status(p: MountRef, caller):
            """Read the executing and currently published revision identities."""
            return self.identities(self.resolve(p, caller))

        @r.op(RUNTIME_PREFIX + "state_status", StateStatus, names=OWNER, access="read")
        async def state_status(p: StateStatus, caller):
            """Read identities, pending state events and the trusted recovery status."""
            item = self.resolve(p, caller)
            _, _, doc, state = self.ledger(item)
            published = canvas_v5.revision(doc)["id"]
            item.events = [event for event in item.events if event["version"] > p.after]
            return {
                "executing_revision": item.executing_revision,
                "published_revision": published,
                "active_revision": state["active"],
                "generation_changed": item.generation != state["generation"],
                "recovery": self.recovery_options(state),
                "compatible": item.generation == state["generation"]
                and not state["failure"]
                and item.started
                and published > item.executing_revision
                and compatible(doc, item.executing_revision, published)
                and (
                    state["active"] == item.executing_revision
                    or (
                        state["active"] is not None
                        and compatible(doc, item.executing_revision, state["active"])
                    )
                ),
                "events": item.events[:8],
                "overflow": item.overflow is not None and item.overflow > p.after,
            }

        # These ledger mutations have no suspension points. Source operations
        # use the same event loop and atomic ledger replacement.
        @r.op(RUNTIME_PREFIX + "activate", LaunchRequest, names=OWNER)
        async def activate(p: LaunchRequest, caller):
            """Accept the launch result of the current, coherently loaded source."""
            item = self.resolve(p, caller)
            self.check_live(item.owner, item.artifact, caller, write=True)
            _, path, doc, state = self.ledger(item)
            target = item.executing_revision
            if (
                item.started
                or target != canvas_v5.revision(doc)["id"]
                or item.starting_version != state["version"]
                or item.generation != state["generation"]
                or state["failure"]
            ):
                return {"status": "reload_required"}
            if p.outcome == "ready":
                if state["active"] != target:
                    self.snapshot(state)
                    state["active"] = target
                    canvas_v5.save(path, doc)
                item.started = True
                return {"status": "ok"}
            self.snapshot(state)
            state["failure"] = {"revision": target, "reason": p.outcome}
            canvas_v5.save(path, doc)
            return {"status": "recovery_required"}

        @r.op(RUNTIME_PREFIX + "adopt", AdoptionRequest, names=OWNER)
        async def adopt(p: AdoptionRequest, caller):
            """Authorize exact source, then record what the host actually applied."""
            item = self.resolve(p, caller)
            self.check_live(item.owner, item.artifact, caller, write=True)
            _, path, doc, state = self.ledger(item)
            published = canvas_v5.revision(doc)["id"]
            active = state["active"]
            pair = (p.base, p.target)
            if p.phase == "prepare":
                if item.adoption != pair and (
                    not item.started
                    or item.adoption is not None
                    or item.generation != state["generation"]
                    or state["failure"]
                    or active is None
                    or item.executing_revision != p.base
                    or not p.base <= active <= p.target == published
                    or p.base == p.target
                    or not compatible(doc, p.base, p.target)
                    or not compatible(doc, active, p.target)
                ):
                    return {"status": "reload_required"}
                item.adoption = pair
                old = canvas_v5.revision(doc, p.base)["files"]
                target = canvas_v5.revision(doc, p.target)["files"]
                return {
                    "status": "ok",
                    "markdown": (
                        presentation(target["artifact.md"])["markdown"]
                        if old["artifact.md"] != target["artifact.md"]
                        else None
                    ),
                    "css": target["artifact.css"]
                    if old["artifact.css"] != target["artifact.css"]
                    else None,
                }
            if item.adoption != pair:
                if p.phase == "cancel" and item.adoption is None:
                    return {"status": "ok"}
                if p.phase == "confirm" and item.executing_revision == p.target:
                    return {"status": "ok", **self.identities(item)}
                return {"status": "reload_required"}
            if p.phase == "cancel":
                item.adoption = None
                return {"status": "ok"}

            # A later publication or another window may already be ahead.
            # Record what this view applied, without moving shared state back.
            if (
                item.generation == state["generation"]
                and not state["failure"]
                and active is not None
                and p.base <= active < p.target
                and compatible(doc, active, p.target)
            ):
                self.snapshot(state)
                state["active"] = p.target
                canvas_v5.save(path, doc)
            item.executing_revision = p.target
            item.adoption = None
            return {"status": "ok", **self.identities(item)}

        @r.op(RUNTIME_PREFIX + "state", StateRequest, names=OWNER)
        async def state_write(p: StateRequest, caller):
            """Replace the whole value with an explicit compare-and-swap base."""
            item = self.resolve(p, caller)
            self.check_live(item.owner, item.artifact, caller, write=True)
            _, path, doc, state = self.ledger(item)
            if (
                not item.started
                or item.generation != state["generation"]
                or item.executing_revision != state["active"]
                or state["failure"]
            ):
                return {"status": "reload_required"}
            if p.base != state["version"]:
                return {
                    "status": "conflict",
                    "data": state["data"],
                    "version": state["version"],
                }
            try:
                encoded = json.dumps(
                    p.data, allow_nan=False, separators=(",", ":"), ensure_ascii=False
                ).encode()
            except (ValueError, RecursionError) as error:
                raise OpError("bad_state", "Canvas state must be valid JSON") from error
            if len(encoded) > MAX_STATE_BYTES:
                raise OpError("bad_state", "Canvas state exceeds the byte limit")
            state["data"] = p.data
            state["version"] += 1
            canvas_v5.save(path, doc)
            self.record_state(item, doc, state)
            return {"status": "ok", "version": state["version"]}

        @r.op(RUNTIME_PREFIX + "recover", RecoveryRequest, names=OWNER)
        async def recover(p: RecoveryRequest, caller):
            """Resolve the current startup failure through trusted host controls."""
            item = self.resolve(p, caller)
            self.check_live(item.owner, item.artifact, caller, write=True)
            session, path, doc, state = self.ledger(item)
            failure = state["failure"]
            if (
                not failure
                or failure["revision"] != item.executing_revision
                or item.generation != state["generation"]
            ):
                return {"status": "reload_required"}
            previous = self.previous_snapshot(state)
            if p.action == "restore":
                if previous is None:
                    raise OpError("no_recovery", "No earlier running Canvas revision")
                number = previous["revision"]
                old = canvas_v5.revision(doc, number)
                canvas_v5.append(
                    doc, old["files"], canvas_v5_ops.person(caller), None, number
                )
                state["data"] = previous["data"]
            else:
                state["data"] = doc.get("initial_state")
            state["active"] = None
            state["generation"] += 1
            state["version"] += 1
            state["failure"] = None
            canvas_v5.save(path, doc)
            if p.action == "restore":
                canvas_v5_ops.project(session, doc)
            return {"status": "ok", "published_revision": canvas_v5.revision(doc)["id"]}

        @r.op(RUNTIME_PREFIX + "unmount", MountRef, names=OWNER, access="read")
        async def unmount(p: MountRef, caller):
            """End a view's execution when leaving Interact or closing the view."""
            mounts = self.windows.get(host(caller), {})
            for view, item in mounts.items():
                if (item.id, item.owner, item.artifact) == (
                    p.mount_id,
                    p.log_id,
                    p.artifact_id,
                ):
                    del mounts[view]
                    item.close()
                    return {"closed": True}
            return {"closed": False}

        @r.op(RUNTIME_PREFIX + "grants", ArtifactRef, names=OWNER, access="read")
        async def grants(p: ArtifactRef, caller):
            """List the person's current HTTPS origins for this artifact."""
            self.check_live(p.log_id, p.artifact_id, caller)
            return {"origins": sorted(self.grants(p.log_id, p.artifact_id))}

        @r.op(RUNTIME_PREFIX + "grant", GrantRequest, names=OWNER)
        async def grant(p: GrantRequest, caller):
            """Grant or revoke one HTTPS origin in trusted host controls."""
            self.check_live(p.log_id, p.artifact_id, caller, write=True)
            key = canvas_https.grant_origin(p.origin)
            current = self.grants(p.log_id, p.artifact_id)
            if p.enabled:
                self.check_destination(key)
                if key not in current and len(current) >= MAX_ORIGINS:
                    raise OpError(
                        "grant_limit", "Too many HTTPS grants for this Canvas"
                    )
                current.add(key)
            else:
                current.discard(key)
            origins = sorted(current)
            canvas_v5.save(
                self.grants_path(p.log_id, p.artifact_id), {"origins": origins}
            )
            return {"origins": origins}

        @r.op(RUNTIME_PREFIX + "https", HTTPSRequest, names=OWNER)
        async def https(p: HTTPSRequest, caller):
            """Perform a bounded request from a live mount with current HTTPS grants."""
            item = self.resolve(p, caller)
            if len(item.pending) >= 4 or self.in_flight >= MAX_IN_FLIGHT:
                raise OpError(
                    "request_limit", "Too many concurrent Canvas HTTPS requests"
                )

            def authorize(key: str) -> None:
                self.check_live(item.owner, item.artifact, caller, write=True)
                self.check_destination(key)
                if key not in self.grants(item.owner, item.artifact):
                    raise OpError(
                        "https_denied",
                        "This origin has no HTTPS grant for the artifact",
                    )

            task = asyncio.create_task(self.https.fetch(p.request, authorize))
            item.pending.add(task)
            self.in_flight += 1
            try:
                return await task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and not current.cancelling():
                    raise OpError(
                        "stale_mount", "The Canvas mount ended during the request"
                    ) from None
                raise
            finally:
                item.pending.discard(task)
                self.in_flight -= 1
