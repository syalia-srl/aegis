"""Registry operations and transcript projection for Canvas v5 documents."""

from __future__ import annotations

import html
import json
from uuid import UUID

from pydantic import BaseModel, Field

from . import artifacts, canvas, canvas_v5 as source, layout
from .ops import OpError

OWNER = (("owner", "session"),)
POSITION = Field(ge=1, strict=True)


class DocumentRef(BaseModel):
    model_config = {"extra": "forbid"}

    id: str
    owner: str | None = None


class DocumentRequest(DocumentRef):
    request_id: UUID


class Restore(DocumentRequest):
    base: int = POSITION
    revision: int = POSITION


class HostSource(BaseModel):
    model_config = {"extra": "forbid"}

    log_id: str
    artifact_id: str
    revision: int | None = Field(None, ge=1, strict=True)


class HostRead(HostSource):
    changes_since: int | None = Field(None, ge=1, strict=True)


class HostEdit(HostSource):
    include_changes: bool = Field(False, strict=True)
    require_current: bool = Field(False, strict=True)
    base: int = POSITION
    request_id: UUID
    patches: source.Patches


class HostRestore(HostSource):
    base: int = POSITION
    request_id: UUID
    revision: int = POSITION


def own(app, caller):
    if not caller.is_agent or caller.log_id not in app.sessions.sessions:
        raise OpError("agents_only", "Only an agent's session can do this")
    return app.sessions.sessions[caller.log_id]


def lookup(session, artifact_id):
    try:
        return session.artifacts.get(artifact_id)
    except artifacts.ArtifactError as e:
        raise OpError(e.code, e.message) from e


def document(session, artifact_id, *, live=True):
    artifact = lookup(session, artifact_id)
    if artifact.canvas_version != 5:
        raise OpError("legacy_artifact", "This operation requires a Canvas v5 document")
    if live and artifact.status != "live":
        raise OpError("not_live", f"{artifact_id} is {artifact.status}")
    path = source.path_for(session.state_root, session.log_id, artifact_id)
    return path, canvas.load(path)


def project(session, doc):
    """Repair the transcript's projection from the committed source ledger."""
    aid = doc["id"]
    existing = session.fold().entry(aid)
    artifact = session.artifacts.items.get(aid)
    if artifact is None:
        artifact = session.artifacts.items[aid] = artifacts.Artifact(
            id=aid,
            title=doc["title"],
            caption=doc["caption"],
            canvas_version=5,
            state=doc.get("initial_state"),
        )
    if not doc["revisions"]:
        return
    manifest = source.manifest(doc, source.revision(doc))
    manifest.pop("files")
    if existing is None:
        session.artifacts.land(
            artifact, None, "artifact.md", artifact.caption, None, manifest
        )
        return
    detail = existing["detail"] if existing else {}
    if detail.get("canvas_revision") != manifest["revision"]:
        session.record_artifact(
            {
                "kind": "artifact_canvas",
                "artifact_id": aid,
                "revision": manifest["revision"],
                "manifest": manifest,
            }
        )


def recover(session):
    for path in (session.state_root / "canvas-v5" / session.log_id).glob("art-*.json"):
        project(session, canvas.load(path))


def create(session, title, caption, state):
    aid = artifacts.mint_id()
    doc = {
        "id": aid,
        "owner": session.log_id,
        "title": title,
        "caption": caption,
        "initial_state": state,
        "revisions": [],
        "requests": {},
        "copies": {},
    }
    files = {
        "artifact.md": f"---\nstyles: extend\n---\n\n# {html.escape(title)}\n",
        "artifact.css": "",
        "artifact.js": "",
    }
    copy = source.write_copy(session.state_root, doc, session.log_id, 0, files)
    source.save(source.path_for(session.state_root, session.log_id, aid), doc)
    project(session, doc)
    return {"id": aid, "owner": session.log_id, "format": "canvas_v5", **copy}


def send(session, p):
    path, doc = document(session, p.id, live=False)
    if p.markdown:
        raise OpError(
            "bad_params", "Write the initial Markdown to artifact.md before sending"
        )
    key = request_key(agent(session), p.request_id or "first-send")
    identity = {"op": "send", "dock": p.dock}
    result = source.replay(doc, key, identity)
    if result is not None:
        project(session, doc)
        return result
    if doc["revisions"]:
        raise OpError("not_draft", "This document has already been published")
    dock = None
    if p.dock is not None:
        try:
            dock = layout.place(session.layout, p.id, p.dock, session.dockable)
        except layout.LayoutError as e:
            raise OpError("bad_params", str(e)) from e
    files = source.capture(
        session.state_root, source.copy_path(session.state_root, doc, session.log_id)
    )
    item = source.append(doc, files, agent(session), p.request_id)
    doc["copies"][session.log_id].update(base=item["id"], digests=item["digests"])
    result = {
        "status": "ok",
        **source.manifest(doc, item),
        # First-send receipts retain the initial defaults on every replay.
        "recipient": doc["owner"],
        "message_permission": "manual",
        "network_origins": [],
        "copy": source.copy_info(session.state_root, doc, session.log_id),
    }
    source.remember(doc, key, identity, result)
    source.save(path, doc)
    project(session, doc)
    if dock is not None:
        session.set_layout(dock, "agent")
    return result


def read(session, artifact_id, actor, through=None, since=0, *, changes_since=None):
    _, doc = document(session, artifact_id, live=False)
    status = lookup(session, artifact_id).status
    out = {
        "status": status,
        "format": "canvas_v5",
        "id": artifact_id,
        "owner": doc["owner"],
    }
    if doc["revisions"]:
        out.update(source.manifest(doc, source.revision(doc, through)))
    elif through is not None:
        source.revision(doc, through)
    upper = len(doc["revisions"]) if through is None else through
    if since > upper:
        raise OpError("bad_revision", "The requested revision range does not exist")
    if changes_since is not None:
        # Use the same code-point ranges as merge, through the requested snapshot.
        ledger = (
            doc if through is None else {**doc, "revisions": doc["revisions"][:upper]}
        )
        out["changes"] = {
            name: source.published_changes(ledger, changes_since, name)
            for name in source.NAMES
        }
    out["history"] = [
        item for item in source.history(doc) if since < item["id"] <= upper
    ]
    out["copy"] = (
        source.copy_info(session.state_root, doc, actor)
        if actor in doc["copies"]
        else None
    )
    return out


def agent(session):
    return {"kind": "agent", "session": session.log_id, "handle": session.handle}


def person(caller):
    return {
        "kind": "person",
        "principal": caller.principal.name if caller.principal else None,
        "link": caller.link,
    }


def request_key(author, request_id):
    actor = (
        [author["kind"], author["session"]]
        if author["kind"] == "agent"
        else [author["kind"], author["link"], author["principal"]]
    )
    return json.dumps([*actor, str(request_id)])


def conflict(doc, base, conflicts):
    return {
        "status": "conflict",
        "id": doc["id"],
        "owner": doc["owner"],
        "base": base,
        "current": len(doc["revisions"]),
        "conflicts": conflicts,
    }


def transact(session, p, author, operation, *, working=False):
    aid = p.id if isinstance(p, DocumentRef) or working else p.artifact_id
    path, doc = document(session, aid, live=False)
    root = session.state_root
    actor = author.get("session")
    key = request_key(author, p.request_id)
    request = p.model_dump(
        mode="json", exclude={"owner", "log_id", "id", "artifact_id"}
    )
    if isinstance(p, HostEdit):
        if not p.require_current:
            request.pop("require_current")
        if not p.include_changes:
            request.pop("include_changes")
    identity = {"op": operation, "params": source.request_identity(request)}
    result = source.replay(doc, key, identity)
    if result is not None:
        project(session, doc)
        return result
    artifact = lookup(session, aid)
    if artifact.status != "live":
        raise OpError("not_live", f"{aid} is {artifact.status}")
    current = source.revision(doc)
    revision = current["id"]

    guarded = isinstance(p, HostEdit) and p.require_current
    if guarded and p.base != revision:
        result = conflict(doc, p.base, [])
    elif operation == "checkout":
        copy = (
            source.copy_info(root, doc, actor)
            if actor in doc["copies"]
            else source.write_copy(root, doc, actor, revision, current["files"])
        )
        result = {"status": "ok", "revision": revision, "copy": copy}
        proposal = None
    else:
        if operation == "refresh":
            if actor not in doc["copies"]:
                raise OpError("no_copy", "Check out this document before refreshing")
            base = doc["copies"][actor]["base"]
        else:
            base = p.base
        base_files = source.revision(doc, base)["files"]
        local = working or operation == "refresh"
        proposal_hunks = None
        if local:
            if actor not in doc["copies"] or doc["copies"][actor]["base"] != base:
                raise OpError("bad_base", "The base must match your work copy")
            work = source.copy_path(root, doc, actor)
            proposal = source.capture(root, work)
        elif operation == "restore":
            proposal = source.revision(doc, p.revision)["files"]
        else:
            proposal, proposal_hunks = source.patch_source(base_files, p.patches)
        if operation == "restore" and base != revision:
            raise OpError(
                "bad_base", "Use the current published revision as the restore base"
            )
        intervening = (
            {}
            if isinstance(p, HostEdit) and p.include_changes and base != revision
            else None
        )
        merged, conflicts, effective = source.merge(
            doc, base, proposal, proposal_hunks, intervening=intervening
        )
        if conflicts:
            result = conflict(doc, base, conflicts)
            result["proposal"] = proposal
            if local:
                result["copy"] = source.copy_info(root, doc, actor)
        else:
            if operation != "refresh" and (not guarded or merged != current["files"]):
                item = source.append(
                    doc,
                    merged,
                    author,
                    p.request_id,
                    p.revision if operation == "restore" else None,
                    source_changes=effective,
                )
                revision = item["id"]
            result = {"status": "ok", "revision": revision}
            if intervening is not None:
                result["changes"] = intervening
            if local:
                try:
                    unchanged = source.capture(root, work) == proposal
                except OpError:
                    unchanged = False
                if unchanged:
                    result["copy"] = source.write_copy(
                        root, doc, actor, revision, merged
                    )
                    result["copy_sync"] = "synced"
                else:
                    result["copy"] = source.copy_info(root, doc, actor)
                    result["copy_sync"] = "retained"
    source.remember(doc, key, identity, result)
    source.save(path, doc)
    project(session, doc)
    return result


def register(app):
    r = app.registry

    @r.op("artifact.checkout", DocumentRequest, agent=True, names=OWNER)
    async def checkout(p: DocumentRequest, caller):
        """Get your own three-file work copy of a published Canvas v5 document.
        Use owner for the publishing session's log ID and request_id for retries.
        A repeat checkout keeps your existing edits.
        """
        actor = own(app, caller)
        session = app.sessions.open(p.owner) if p.owner is not None else actor
        return transact(session, p, agent(actor), "checkout")

    @r.op("artifact.refresh", DocumentRequest, agent=True, names=OWNER)
    async def refresh(p: DocumentRequest, caller):
        """Rebase your Canvas v5 work copy without publishing. On conflict the
        existing files and base are retained.
        """
        actor = own(app, caller)
        session = app.sessions.open(p.owner) if p.owner is not None else actor
        return transact(session, p, agent(actor), "refresh")

    @r.op("artifact.restore", Restore, agent=True, names=OWNER)
    async def restore(p: Restore, caller):
        """Publish a past Canvas v5 snapshot as a new revision. Pass the current
        published base, the revision to restore and a request ID.
        """
        actor = own(app, caller)
        session = app.sessions.open(p.owner) if p.owner is not None else actor
        return transact(session, p, agent(actor), "restore")

    @r.op("canvas.source.read", HostRead, names=(("log_id", "session"),), access="read")
    async def source_read(p: HostRead, caller):
        """Read a Canvas v5 source snapshot and its attributed history."""
        if caller.is_agent:
            raise OpError("person_only", "Use artifact_read")
        session = app.sessions.open(p.log_id)
        from .canvas_runtime import presentation

        snapshot = read(
            session, p.artifact_id, None, p.revision, changes_since=p.changes_since
        )
        if "files" in snapshot:
            markdown = snapshot["files"]["artifact.md"]
            rendered = presentation(markdown)
            front_matter = markdown[: len(markdown) - len(rendered["markdown"])]
            snapshot["presentation"] = {
                "start_byte": len(front_matter.encode("utf-8")),
                "styles": rendered["styles"],
            }
        return snapshot

    @r.op("canvas.source.edit", HostEdit, names=(("log_id", "session"),))
    async def source_edit(p: HostEdit, caller):
        """Publish UTF-8 byte ranges against the visible Canvas v5 revision.
        Send up to 1024 named patches, or group ranges by file as
        [gap from previous end, byte width, text]. An optional fourth entry
        marks an "inferred" insertion or repeats an equal-width deletion.
        With include_changes, a merged save returns intervening code-point
        ranges relative to the submitted proposal. Replays return the same ranges.
        Resolve a conflict with new patches against the displayed current revision.
        """
        if caller.is_agent:
            raise OpError("person_only", "Only the host can submit a human edit")
        session = app.sessions.open(p.log_id)
        session.check_lock()
        return transact(session, p, person(caller), "edit")

    @r.op("canvas.source.restore", HostRestore, names=(("log_id", "session"),))
    async def source_restore(p: HostRestore, caller):
        """Restore a Canvas v5 source revision as a new snapshot."""
        if caller.is_agent:
            raise OpError("person_only", "Only the host can submit a human restore")
        session = app.sessions.open(p.log_id)
        session.check_lock()
        return transact(session, p, person(caller), "restore")
