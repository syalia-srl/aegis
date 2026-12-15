"""Trusted host notices, journaled before durable inbox acceptance."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pydantic import Field

from . import canvas_feed, canvas_v5, canvas_v5_ops
from .canvas_messages import ReceiptRef, inbox_accepted, recipient_session, rejected
from .canvas_runtime import OWNER
from .host_connection import RUNTIME_PREFIX
from .ops import OpError

if TYPE_CHECKING:
    from .canvas_runtime import CanvasRuntime


log = logging.getLogger(__name__)


class Notice(ReceiptRef):
    cutoff: int = Field(strict=True, ge=1)
    local_unpublished: bool = Field(strict=True)


class Attempt(ReceiptRef):
    attempt: int = Field(strict=True, ge=0)


class Redirect(Attempt):
    new_recipient: str


def outcome(app, record: dict) -> dict:
    receipt = record["receipt"]
    try:
        accepted = record["status"] == "accepted" or inbox_accepted(
            app, receipt["recipient"], receipt["inbox_id"]
        )
    except OSError:
        return {"status": "uncertain", "receipt": receipt}
    if accepted:
        return {"status": "accepted", "receipt": receipt}
    # Acceptance and its receipt probe are synchronous. If no receipt is
    # present, a previous interrupted attempt can safely be retried.
    return {
        "status": "undelivered",
        "reason": record.get("reason", "not_accepted"),
        "receipt": {k: v for k, v in receipt.items() if k != "revision_ids"},
    }


def route(record: dict, recipient: str, attempt: int) -> None:
    receipt = record["receipt"]
    # Namespace the stable header so a script UUID cannot alias a human notice.
    receipt.pop("revision_ids", None)
    receipt.update(
        recipient=recipient,
        attempt=attempt,
        inbox_id=f"> from canvas-human:{receipt['artifact_id']} · {receipt['id']} · human",
    )
    record["status"] = "pending"
    record.pop("reason", None)


def accept(app, path, doc, record, caller):
    """Accept the human intent even when its revision coverage is empty."""
    receipt = record["receipt"]
    try:
        recipient = recipient_session(app, receipt["recipient"], caller)
    except OpError as error:
        record.update(status="undelivered", reason=error.code)
        canvas_v5.save(path, doc)
        return outcome(app, record), None

    text = (
        f"The person sent a Canvas notice for {receipt['artifact_id']} "
        f"from session {receipt['owner']} through confirmed revision {receipt['cutoff']}."
    )
    if receipt["local_unpublished"]:
        text += " An unpublished local edit remains."
    items = canvas_feed.human_items(app, path, doc, recipient.log_id, receipt["cutoff"])
    previous_ids = receipt.pop("revision_ids", None)
    if items:
        receipt["revision_ids"] = [item["id"] for item in items]
        text += "\n\nCanvas revision feed items:\n" + "\n".join(
            canvas_feed.item_text(item) for item in items
        )
    elif previous_ids:
        # A previous attempt staged a different payload. Clear it durably
        # before accepting this empty retry, in case acknowledgement is lost.
        canvas_v5.save(path, doc)
    canvas_feed.accept(
        app,
        path,
        doc,
        recipient,
        receipt["inbox_id"],
        text,
        receipt.get("revision_ids", []),
        by_person=True,
    )
    record["status"] = "accepted"
    try:
        canvas_v5.save(path, doc)
    except OSError:
        log.exception("Could not checkpoint Canvas human notice %s", receipt["id"])
    return {"status": "accepted", "receipt": receipt}, recipient


def register(runtime: CanvasRuntime) -> None:
    app = runtime.app
    r = app.registry

    def load(p: ReceiptRef, caller, *, write: bool = False):
        runtime.check_live(p.log_id, p.artifact_id, caller, write=write)
        owner = app.sessions.open(p.log_id)
        if write:
            owner.check_lock()
        return canvas_v5_ops.document(owner, p.artifact_id)

    def record_for(doc, p: ReceiptRef):
        return doc.get("human_notices", {}).get(str(p.request_id))

    async def dispatch(path, doc, record, caller):
        try:
            result, recipient = accept(app, path, doc, record, caller)
        except OSError:
            return {"status": "uncertain", "receipt": record["receipt"]}
        if recipient:
            try:
                await recipient.flush_durable_inbox(
                    human_header=record["receipt"]["inbox_id"]
                )
            except Exception:
                log.exception("Could not flush accepted Canvas human notice")
        return result

    @r.op(RUNTIME_PREFIX + "notice.send", Notice, names=OWNER)
    async def send(p: Notice, caller):
        path, doc = load(p, caller, write=True)
        if record := record_for(doc, p):
            saved = record["receipt"]
            if (
                saved["original_recipient"],
                saved["cutoff"],
                saved["local_unpublished"],
            ) != (p.recipient, p.cutoff, p.local_unpublished):
                return rejected("request_reused")
            # Submission replay only reads. Retrying a failed or uncertain
            # attempt requires an explicit action against the current route.
            return outcome(app, record)
        canvas_v5.revision(doc, p.cutoff)
        record = {
            "receipt": {
                "id": str(p.request_id),
                "artifact_id": p.artifact_id,
                "owner": p.log_id,
                "original_recipient": p.recipient,
                "cutoff": p.cutoff,
                "local_unpublished": p.local_unpublished,
            }
        }
        route(record, p.recipient, 0)
        doc.setdefault("human_notices", {})[str(p.request_id)] = record
        try:
            canvas_v5.save(path, doc)
        except OSError:
            return {"status": "uncertain", "receipt": record["receipt"]}
        return await dispatch(path, doc, record, caller)

    @r.op(RUNTIME_PREFIX + "notice.receipt", ReceiptRef, names=OWNER, access="read")
    async def lookup(p: ReceiptRef, caller):
        _, doc = load(p, caller)
        if record := record_for(doc, p):
            if p.recipient in (
                record["receipt"]["original_recipient"],
                record["receipt"]["recipient"],
            ):
                return outcome(app, record)
        return rejected("no_receipt")

    async def resume(p: Attempt, caller, new_recipient: str | None = None):
        path, doc = load(p, caller, write=True)
        record = record_for(doc, p)
        if record is None:
            return rejected("no_receipt")
        saved = record["receipt"]
        if (saved["recipient"], saved["attempt"]) != (p.recipient, p.attempt):
            return rejected("route_changed")
        result = outcome(app, record)
        if result["status"] != "undelivered":
            return result
        if new_recipient is not None:
            if new_recipient == p.recipient:
                return rejected("same_recipient")
            try:
                recipient_session(app, new_recipient, caller)
            except OpError as error:
                return rejected(error.code)
            route(record, new_recipient, p.attempt + 1)
            try:
                canvas_v5.save(path, doc)
            except OSError:
                return {"status": "uncertain", "receipt": saved}
        return await dispatch(path, doc, record, caller)

    @r.op(RUNTIME_PREFIX + "notice.retry", Attempt, names=OWNER)
    async def retry(p: Attempt, caller):
        return await resume(p, caller)

    @r.op(RUNTIME_PREFIX + "notice.redirect", Redirect, names=OWNER)
    async def redirect(p: Redirect, caller):
        return await resume(p, caller, p.new_recipient)
