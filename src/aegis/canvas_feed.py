"""Canvas revision feed reads and the shared durable coverage boundary.

Selection, staging and inbox acceptance run synchronously on the owner event
loop. One unresolved attempt per document and recipient suffices: the next
reader reconciles that exact inbox identity before selecting more revisions.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

from . import canvas_v5, canvas_v5_ops
from .canvas_messages import inbox_accepted
from .ops import Caller, OpError

if TYPE_CHECKING:
    from .app import App
    from .feeds import Feed
    from .session import Session

log = logging.getLogger(__name__)


def document(app: App, recipient: str, source: dict):
    ref = source["canvas"]
    owner = ref["owner"]
    if not app.sees(app.who(Caller("agent", recipient)), owner, "read"):
        raise OpError("forbidden", "The session may not read this Canvas")
    return canvas_v5_ops.document(app.sessions.open(owner), ref["id"])


def covered(app: App, path, doc: dict, recipient: str) -> set[int]:
    ledger = doc.setdefault("revision_coverage", {}).setdefault(recipient, {})
    revisions = set(ledger.get("accepted", []))
    if pending := ledger.get("pending"):
        if inbox_accepted(app, recipient, pending["header"]):
            revisions.update(pending["revision_ids"])
        ledger.update(accepted=sorted(revisions))
        del ledger["pending"]
        canvas_v5.save(path, doc)
    return revisions


def eligible(feed: Feed, item: dict) -> bool:
    author = item["author"]
    authors = feed.source["canvas"]["authors"]
    return item["id"] > feed.pos["start_revision"] and (
        author["kind"] in authors or author.get("session") in authors
    )


def human_items(app: App, path, doc: dict, recipient: str, cutoff: int) -> list[dict]:
    seen = covered(app, path, doc, recipient)
    feeds = [
        f
        for f in app.feeds.live(recipient)
        if f.kind == "canvas"
        and f.source["canvas"]["id"] == doc["id"]
        and f.source["canvas"]["owner"] == doc["owner"]
    ]
    if not feeds or not app.sees(
        app.who(Caller("agent", recipient)), doc["owner"], "read"
    ):
        return []
    return [
        item
        for item in doc["revisions"][:cutoff]
        if item["id"] not in seen and any(eligible(f, item) for f in feeds)
    ]


def item_text(item: dict) -> str:
    return json.dumps(
        {"revision": item["id"], "author": item["author"]},
        ensure_ascii=True,
    )


def accept(
    app: App,
    path,
    doc: dict,
    session: Session,
    header: str,
    body: str,
    revision_ids: list[int],
    *,
    by_person: bool = False,
) -> None:
    if revision_ids:
        ledger = doc["revision_coverage"][session.log_id]
        ledger["pending"] = {"header": header, "revision_ids": revision_ids}
        canvas_v5.save(path, doc)
    session.accept_durable_inbox(header, body, by_person=by_person)
    if revision_ids:
        try:
            covered(app, path, doc, session.log_id)
        except OSError:
            log.exception(
                "Could not checkpoint Canvas revision coverage for %s", header
            )
