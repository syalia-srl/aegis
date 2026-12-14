"""Trusted Canvas host operations. Guest dispatch must allowlist its calls."""

from __future__ import annotations

import asyncio
import re
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from uuid import UUID

import httpx
from pydantic import Field
from ruamel.yaml import YAML, YAMLError

from . import canvas, canvas_https, canvas_v5, canvas_v5_ops
from .host_connection import RUNTIME_PREFIX, HostConnection
from .ops import Caller, NoParams, OpError

if TYPE_CHECKING:
    from .app import App

OWNER = (("log_id", "session"),)
MAX_MOUNTS = 64
MAX_ORIGINS = 64
MAX_IN_FLIGHT = 32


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


@dataclass(eq=False)
class Mount:
    id: str
    owner: str
    artifact: str
    executing_revision: int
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
            revision = canvas_v5.revision(doc)
            mounts = self.windows.get(connection)
            if mounts is None:
                mounts = self.windows[connection] = {}
                connection.cleanup.append(lambda: self.close(connection))
            if p.view_id not in mounts and len(mounts) >= MAX_MOUNTS:
                raise OpError(
                    "mount_limit", "Too many Canvas mounts on this connection"
                )
            key = secrets.token_hex(16)
            item = Mount(key, p.log_id, p.artifact_id, revision["id"])
            if previous := mounts.get(p.view_id):
                previous.close()
            mounts[p.view_id] = item
            return {
                **canvas_v5.manifest(doc, revision),
                "mount_id": key,
                "presentation": presentation(revision["files"]["artifact.md"]),
                "initial_state": doc.get("initial_state"),
                "state_version": 0,
                "artifact_id": item.artifact,
                "executing_revision": item.executing_revision,
                "network_origins": sorted(self.grants(item.owner, item.artifact)),
            }

        @r.op(RUNTIME_PREFIX + "status", MountRef, names=OWNER, access="read")
        async def status(p: MountRef, caller):
            """Read the executing and currently published revision identities."""
            return self.identities(self.resolve(p, caller))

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
