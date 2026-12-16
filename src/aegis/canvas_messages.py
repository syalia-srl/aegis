"""Owner-side Canvas script policy and durable inbox handoff."""

from __future__ import annotations

import json
import logging
import math
import time
from typing import TYPE_CHECKING, Literal
from uuid import UUID

from pydantic import Field, JsonValue

from . import canvas_v5, canvas_v5_ops
from .canvas_runtime import OWNER, ArtifactRef, MountRef
from .host_connection import RUNTIME_PREFIX
from .ops import OpError
from .session import inbox_received

if TYPE_CHECKING:
    from .canvas_runtime import CanvasRuntime

log = logging.getLogger(__name__)
AUTOMATIC_INTERVAL = 60
MAX_MESSAGE_BYTES = 16 * 1024
Permission = Literal["manual", "automatic", "disabled"]


class Settings(ArtifactRef):
    version: int = Field(strict=True, ge=0)
    recipient: str | None = None
    permission: Permission | None = None


class ReceiptRef(ArtifactRef):
    request_id: UUID
    recipient: str


class Send(MountRef):
    request_id: UUID
    recipient: str
    version: int = Field(strict=True, ge=0)
    revision: int = Field(strict=True, ge=1)
    gesture: Literal["verified", "uncertain", "none"]
    data: JsonValue


class Confirm(MountRef):
    request_id: UUID
    allow: bool = Field(strict=True)


def rejected(reason: str, **detail) -> dict:
    return {"status": "rejected", "reason": reason, **detail}


def inbox_header(receipt: dict) -> str:
    return f"> from canvas:{receipt['artifact_id']} · {receipt['id']} · script"


def receipt_lookup(app, record: dict) -> dict | None:
    receipt = record["receipt"]
    if record.get("accepted"):
        return receipt
    if inbox_accepted(app, receipt["recipient"], inbox_header(receipt)):
        return receipt
    return None


def inbox_accepted(app, recipient_id: str, header: str) -> bool:
    recipient = app.sessions.sessions.get(recipient_id)
    if recipient and recipient.durable_inbox_receipt(header):
        return True
    if meta := app.sessions.archived.get(recipient_id):
        snapshot = app.sessions.transcript(recipient_id)
        return any(m["header"] == header for m in meta.get("held", [])) or (
            snapshot is not None
            and inbox_received(snapshot()["entries"], header, accepted=True)
        )
    return False


def recipient_session(app, recipient: str, caller):
    view = app.view_of(recipient)
    if view is None or view.archived:
        raise OpError("recipient_unavailable", "The Canvas recipient is unavailable")
    if not app.policy.can(app.who(caller).who, "write", view):
        raise OpError("recipient_forbidden", "The host may not message this recipient")
    session = app.sessions.open(recipient)
    session.check_lock()
    session.check_handed_off()
    return session


def register(runtime: CanvasRuntime) -> None:
    app = runtime.app
    r = app.registry

    def settings(doc: dict, caller):
        policy = canvas_v5.messaging(doc)
        result = dict(policy)
        result["recipients"] = [
            {"id": item.log_id, "label": item.handle}
            for item in app.sessions.open_sessions()
            if app.policy.can(app.who(caller).who, "write", app.view_of(item.log_id))
        ]
        return result

    @r.op(RUNTIME_PREFIX + "messages", ArtifactRef, names=OWNER, access="read")
    async def current(p: ArtifactRef, caller):
        runtime.check_live(p.log_id, p.artifact_id, caller)
        _, doc = canvas_v5_ops.document(app.sessions.open(p.log_id), p.artifact_id)
        return settings(doc, caller)

    @r.op(RUNTIME_PREFIX + "message.settings", Settings, names=OWNER)
    async def change(p: Settings, caller):
        runtime.check_live(p.log_id, p.artifact_id, caller, write=True)
        session = app.sessions.open(p.log_id)
        session.check_lock()
        path, doc = canvas_v5_ops.document(session, p.artifact_id)
        policy = canvas_v5.messaging(doc)
        if p.version != policy["version"]:
            raise OpError("settings_changed", "Canvas messaging settings changed")
        if p.recipient is not None and p.recipient != policy["recipient"]:
            recipient_session(app, p.recipient, caller)
            policy["recipient"] = p.recipient
            if policy["permission"] == "automatic":
                policy["permission"] = "manual"
            if p.permission == "automatic":
                raise OpError(
                    "grant_required", "Confirm Automatic for the new recipient"
                )
        if p.permission is not None:
            if p.permission == "automatic":
                recipient_session(app, policy["recipient"], caller)
            policy["permission"] = p.permission
        policy["version"] += 1
        canvas_v5.save(path, doc)
        return settings(doc, caller)

    @r.op(RUNTIME_PREFIX + "message.receipt", ReceiptRef, names=OWNER, access="read")
    async def lookup(p: ReceiptRef, caller):
        runtime.check_live(p.log_id, p.artifact_id, caller)
        _, doc = canvas_v5_ops.document(app.sessions.open(p.log_id), p.artifact_id)
        record = doc.get("script_messages", {}).get(str(p.request_id))
        if record and record["receipt"]["recipient"] == p.recipient:
            if receipt := receipt_lookup(app, record):
                return {"status": "accepted", "receipt": receipt}
        return rejected("no_receipt")

    async def accept(p: Send, caller, *, confirmed=False):
        try:
            mount = runtime.resolve(p, caller)
            runtime.check_live(mount.owner, mount.artifact, caller, write=True)
            _, path, doc, state = runtime.ledger(mount)
            key = str(p.request_id)
            records = doc.setdefault("script_messages", {})
            policy = canvas_v5.messaging(doc)
            data = json.dumps(
                p.data, allow_nan=False, ensure_ascii=True, separators=(",", ":")
            )
            if len(data) > MAX_MESSAGE_BYTES:
                return rejected("message_too_large")
            if prior := records.get(key):
                saved = prior["receipt"]
                if (
                    saved["mount_id"] != mount.id
                    or saved["recipient"] != p.recipient
                    or saved["executing_revision"] != p.revision
                    or prior["data"] != data
                ):
                    return rejected("request_reused")
                if receipt_lookup(app, prior):
                    return {"status": "accepted", "receipt": key}
            if (
                not mount.started
                or mount.generation != state["generation"]
                or state["failure"]
            ):
                return rejected("stale_mount")
            if mount.adoption is not None or mount.executing_revision != p.revision:
                return rejected("revision_transition")
            if policy["permission"] == "disabled":
                return rejected("disabled")
            if p.recipient != policy["recipient"]:
                return rejected("recipient_changed")
            if p.version != policy["version"]:
                return rejected("settings_changed")

            automatic = (
                policy["permission"] == "automatic" and p.revision >= policy["behavior"]
            )
            recipient = recipient_session(app, p.recipient, caller)
            now = time.time()
            if automatic:
                previous = records.get(doc.get("last_automatic"))
                if previous and receipt_lookup(app, previous):
                    remaining = math.ceil(AUTOMATIC_INTERVAL - (now - previous["ts"]))
                    if remaining > 0:
                        return rejected("rate_limited", retryAfter=remaining)
            elif not confirmed and p.gesture != "verified":
                if p.gesture != "uncertain":
                    return rejected("gesture_required")
                if mount.message_confirmation is not None:
                    return rejected("confirmation_pending")
                mount.message_confirmation = p
                return {"status": "confirmation_required"}

            receipt = (
                prior["receipt"]
                if prior
                else {
                    "id": key,
                    "recipient": p.recipient,
                    **runtime.identities(mount),
                }
            )
            if receipt["published_revision"] != len(doc["revisions"]):
                return rejected("revision_changed")
            record = records[key] = {"receipt": receipt, "data": data, "ts": now}
            previous_automatic = doc.get("last_automatic")
            if automatic:
                doc["last_automatic"] = key
            canvas_v5.save(path, doc)
            lost_ack = False
            try:
                recipient.accept_durable_inbox(
                    inbox_header(receipt),
                    json.dumps(receipt, ensure_ascii=True) + "\n" + data,
                )
            except OSError:
                # The inbox can persist the message before reporting an error.
                if not receipt_lookup(app, record):
                    if automatic:
                        doc["last_automatic"] = previous_automatic
                        canvas_v5.save(path, doc)
                    return rejected("inbox_unavailable")
                lost_ack = True
            record["accepted"] = True
            try:
                canvas_v5.save(path, doc)
            except OSError:
                # The durable inbox proves acceptance if this checkpoint failed.
                log.exception("Could not checkpoint Canvas script receipt %s", key)
            try:
                await recipient.flush_durable_inbox()
            except Exception:
                log.exception("Could not flush accepted Canvas script message %s", key)
            if lost_ack:
                return rejected("inbox_unavailable")
            return {"status": "accepted", "receipt": key}
        except OpError as error:
            return rejected(error.code)
        except (ValueError, RecursionError):
            return rejected("invalid_json")
        except OSError:
            return rejected("inbox_unavailable")

    @r.op(RUNTIME_PREFIX + "message.send", Send, names=OWNER)
    async def send(p: Send, caller):
        return await accept(p, caller)

    @r.op(RUNTIME_PREFIX + "message.confirm", Confirm, names=OWNER)
    async def confirm(p: Confirm, caller):
        try:
            mount = runtime.resolve(p, caller)
        except OpError as error:
            return rejected(error.code)
        pending = mount.message_confirmation
        if pending is None or pending.request_id != p.request_id:
            return rejected("no_confirmation")
        mount.message_confirmation = None
        if not p.allow:
            return rejected("cancelled")
        return await accept(pending, caller, confirmed=True)
