"""Person-only Canvas editing and delivery through the regular message lane."""

from __future__ import annotations

import asyncio
import json
from typing import Literal

from pydantic import BaseModel, Field

from . import artifacts, attachments, canvas
from .ops import OpError


class CanvasRead(BaseModel):
    model_config = {"extra": "forbid"}

    log_id: str
    artifact_id: str
    since: int = Field(0, ge=0)


class CanvasEdit(CanvasRead):
    nonce: str = Field(pattern=r"^[a-f0-9-]{36}$")
    edit: canvas.Edit


class CanvasSend(CanvasRead):
    nonce: str = Field(pattern=r"^[a-f0-9-]{36}$")
    revision: int = Field(ge=0)
    attachments: list[str] = Field(
        default_factory=list, max_length=attachments.MAX_FILES
    )
    untested: Literal["once", "always"] | None = None


def document_path(app, session, artifact_id: str):
    return app.roots.state_root / "canvas" / session.log_id / f"{artifact_id}.json"


def canvas_path(app, session, artifact_id: str, *, reading=False):
    try:
        artifact = (
            session.artifacts.get(artifact_id)
            if reading
            else session.artifacts.live(artifact_id)
        )
    except artifacts.ArtifactError as e:
        raise OpError(e.code, e.message) from e
    if not artifact.canvas_version:
        raise OpError("legacy_artifact", "This artifact predates Canvas")
    return document_path(app, session, artifact.id)


def apply_edit(app, session, artifact_id, revision, nonce, by, edit):
    path = canvas_path(app, session, artifact_id)
    previous = canvas.load(path)["revision"]
    result = canvas.apply(path, revision, nonce, by, edit)
    if result["revision"] != previous:
        session.record_artifact(
            {
                "kind": "artifact_canvas",
                "artifact_id": artifact_id,
                "revision": result["revision"],
            }
        )
    return result


def register_canvas_ops(app):
    registry = app.registry
    deliveries: dict[tuple[str, str, str], asyncio.Task] = {}

    @registry.op("canvas.read", CanvasRead, names=(("log_id", "session"),))
    async def read(p: CanvasRead, caller):
        path = canvas_path(
            app, app.sessions.open(p.log_id), p.artifact_id, reading=True
        )
        return canvas.snapshot(canvas.load(path), p.since)

    @registry.op("canvas.edit", CanvasEdit, names=(("log_id", "session"),))
    async def edit(p: CanvasEdit, caller):
        session = app.sessions.open(p.log_id)
        if artifacts.json_size(p.edit.value) > artifacts.MAX_STATE_BYTES:
            raise OpError("too_large", "Canvas values may contain up to 64 KB")
        return apply_edit(
            app, session, p.artifact_id, p.since, p.nonce, "person", p.edit
        )

    @registry.op("canvas.send", CanvasSend, names=(("log_id", "session"),))
    async def send(p: CanvasSend, caller):
        session = app.sessions.open(p.log_id)
        path = canvas_path(app, session, p.artifact_id)
        key = (p.log_id, p.artifact_id, p.nonce)
        doc = canvas.load(path)
        receipt = doc["sends"].get(p.nonce)
        if receipt and receipt["accepted"]:
            return receipt
        if not receipt:
            if p.revision > doc["revision"]:
                raise OpError("bad_revision", "This revision does not exist")
            changes = canvas.human_changes(doc, p.revision)
            if not changes and not p.attachments:
                return {"accepted": False, "empty": True}
            text = json.dumps(changes, ensure_ascii=False, indent=2)
            if len(text) > 16000:
                text = (
                    f"Read artifact {p.artifact_id} with artifact_read, "
                    f"since={doc['sent']}, through={p.revision}."
                )
            receipt = {
                "accepted": False,
                "attachments": p.attachments,
                "revision": p.revision,
                "text": f"Canvas {p.artifact_id}, revision {p.revision}\n\n{text}",
            }
            doc["sends"][p.nonce] = receipt
            canvas.save(path, doc)

        async def deliver():
            await registry.call(
                "session.send",
                {
                    "log_id": p.log_id,
                    "text": receipt["text"],
                    "nonce": p.nonce,
                    "untested": p.untested,
                    "canvas": True,
                    "attachments": receipt["attachments"],
                },
                caller,
            )
            current = canvas.load(path)
            receipt["accepted"] = True
            current["sends"][p.nonce] = receipt
            current["sent"] = max(current["sent"], receipt["revision"])
            canvas.save(path, current)
            return receipt

        task = deliveries.get(key)
        if task is None:
            task = deliveries[key] = asyncio.create_task(deliver())

            def finished(f):
                deliveries.pop(key, None)
                if not f.cancelled():
                    f.exception()

            task.add_done_callback(finished)
        return await asyncio.shield(task)
