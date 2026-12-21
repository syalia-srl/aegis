"""The artifact operations: five for agents, six for the page's bridge.

An agent creates a draft, edits it with its own tools, and sends it; the send
runs the static checks, snapshots the draft like ``file.send`` does, asks the
browsers on the transcript to run it hidden (``Board.probe``), and records the
artifact only when the page started or nobody was there to try. The page's
side is six person operations the bridge (``client/js/artifacts.js``) calls
with the artifact id the host holds, never one the page sent.
"""

from __future__ import annotations

import asyncio
import shutil
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from . import artifacts, canvas_v5_ops, dictation, files, tables
from . import canvas as document
from .canvas_ops import apply_edit, document_path, register_canvas_ops
from . import attachments as att
from . import layout as canvas
from .artifacts import ArtifactError
from .ops import Caller, OpError
from .tables import TableError

if TYPE_CHECKING:
    from .app import App


class _Strict(BaseModel):
    model_config = {"extra": "forbid"}


Label = Field(min_length=1, max_length=artifacts.LABEL_MAX, pattern=r"^[^\n]+$")
# Characters of a page's error message or stack kept in the wake.
ERROR_MESSAGE_MAX = 4000


class ArtifactCreate(_Strict):
    format: Literal["canvas_v5", "legacy_html"] = "canvas_v5"
    title: str = Field(
        min_length=1,
        max_length=artifacts.TITLE_MAX,
        pattern=r"^[^\n]+$",
        description="The page's heading and title.",
    )
    caption: str | None = Field(
        None, description="One line of Markdown shown above the card."
    )
    state: Any = Field(None, description="JSON the page receives on init; up to 64 KB.")


class ArtifactId(_Strict):
    id: str


class ArtifactRead(ArtifactId):
    owner: str | None = None
    since: int = Field(0, ge=0)
    through: int | None = Field(None, ge=0)


class ArtifactSend(ArtifactId):
    request_id: UUID | None = None
    markdown: str = Field(
        "", max_length=65536, description="Initial Markdown above the component."
    )
    dock: str | None = Field(None, description=canvas.DOCK_DOC)


class ArtifactUpdate(ArtifactId):
    owner: str | None = None
    base: int | None = Field(None, ge=1, strict=True)
    request_id: UUID | None = None
    revision: int | None = Field(None, ge=0)
    edit: document.Edit | None = None
    state: Any = Field(None, description="New state, pushed into the live page.")
    caption: str | None = None
    resend: bool = Field(
        False, description="Snapshot the edited draft again and swap the page."
    )


class ArtifactClose(_Strict):
    id: str
    label: str | None = Field(None, max_length=artifacts.LABEL_MAX, pattern=r"^[^\n]+$")


class TableEdit(_Strict):
    cells: bool | list[str] = Field(
        True,
        description="true: every cell; false: none; or column ids that may be edited.",
    )
    add_rows: bool = False
    remove_rows: bool = False
    add_columns: bool = False
    remove_columns: bool = False


class TableSend(_Strict):
    title: str = Field(
        min_length=1,
        max_length=artifacts.TITLE_MAX,
        pattern=r"^[^\n]+$",
        description="The page's heading and title.",
    )
    columns: list[Any] | None = Field(
        None,
        description="Column labels, or {id, label, input, options} objects: input is text (default), number or select; select takes options, a list of one-line strings. With rows; not with markdown/html.",
    )
    rows: list[Any] | None = Field(
        None,
        description="Row lists (positional) or objects keyed by column id.",
    )
    markdown: str | None = Field(
        None, description="A GFM Markdown table; alternative to columns+rows."
    )
    html: str | None = Field(
        None, description="An HTML <table>; alternative to columns+rows."
    )
    edit: TableEdit | bool | None = Field(
        None,
        description="Omit or false for view-only (filter/search/sort). "
        "true or an object enables edits the person may make; Done submits "
        "{columns, rows}.",
    )
    caption: str | None = Field(
        None, description="One line of Markdown shown above the card."
    )
    dock: str | None = Field(None, description=canvas.DOCK_DOC)
    submit_label: str = Field(
        "Done",
        min_length=1,
        max_length=artifacts.LABEL_MAX,
        pattern=r"^[^\n]+$",
        description="Label on the Done button and on the collapsed card after submit.",
    )


class PageRef(_Strict):
    log_id: str
    artifact_id: str


class PageState(PageRef):
    state: Any = None


class PageEmit(PageRef):
    name: str
    data: Any = None
    # The page got dictated text since its last answer: the agent reads the
    # answer with dictation.NOTE after it. The bridge sets it, not the page.
    dictated: bool = False


class PageSubmit(PageRef):
    data: Any = None
    label: str = Label
    dictated: bool = False


class PageUpload(PageRef):
    upload_id: str


class _CutError(BaseModel):
    """A page's error text is uncapped on its side; what reaches the agent, as
    a wake or as a failed send, carries at most ERROR_MESSAGE_MAX of each."""

    @field_validator("message", "stack", mode="before", check_fields=False)
    @classmethod
    def _cut(cls, v: object) -> object:
        return v[:ERROR_MESSAGE_MAX] if isinstance(v, str) else v


class PageError(PageRef, _CutError):
    message: str
    stack: str = ""


class Probed(_Strict, _CutError):
    log_id: str
    probe_id: str
    started: bool
    message: str = ""
    stack: str = ""


def _err(e: ArtifactError) -> OpError:
    return OpError(e.code, e.message)


def _sized(obj: Any, what: str) -> None:
    n = artifacts.json_size(obj)
    if n > artifacts.MAX_STATE_BYTES:
        raise OpError(
            "too_large",
            f"{what} is {n} bytes; the limit is {artifacts.MAX_STATE_BYTES}",
        )


def register_artifact_ops(app: App) -> None:
    r, reg = app.registry, app.sessions

    def own(caller: Caller):
        if not caller.is_agent or caller.log_id not in reg.sessions:
            raise OpError("agents_only", "only an agent's session can do this")
        return reg.sessions[caller.log_id]

    register_canvas_ops(app)
    canvas_v5_ops.register(app)

    async def land(s, a, caption: str | None, markdown: str = ""):
        """Checks, snapshot, probe, record; the snapshot goes when the probe fails."""
        run = asyncio.to_thread
        path = artifacts.draft_path(s.drafts, a.id)
        try:
            source = await run(path.read_text, encoding="utf-8")
            if a.status == "live" and not a.canvas_version:
                artifacts.check(source)
            else:
                artifacts.check_theme(source)
        except OSError as e:
            raise OpError("unreadable", f"cannot read the draft {path}: {e}") from e
        except ArtifactError as e:
            raise _err(e) from e
        try:
            (rec,) = await asyncio.to_thread(
                files.store_all, app.roots.state_root, [path], s.log_id
            )
        except files.FileError as e:
            raise OpError(e.code, e.message) from e
        if a.status == "draft" or a.canvas_version:
            stored = app.roots.state_root / "files" / rec["file_id"] / rec["name"]
            await run(document.install_bridge, stored, source)
        url = files.url(rec["file_id"], rec["name"])
        landed = False
        watching = app.channels.subscribers(s.channel)
        try:
            started = await s.artifacts.probe(a, url, watching)
            if a.status not in ("draft", "live"):
                # The person answered the old page while the probe ran.
                raise ArtifactError(
                    "not_live", f"{a.id} was {a.status} while the new page was probed"
                )
            if a.status == "draft":
                document.initialize(
                    document_path(app, s, a.id), markdown, a.state, source
                )
                a.canvas_version = 1
            s.artifacts.land(a, rec["file_id"], rec["name"], caption, started)
            landed = True
        except ArtifactError as e:
            raise _err(e) from e
        finally:
            if (
                not landed
            ):  # a failed probe, a late submit, an interrupt: nothing is served
                shutil.rmtree(
                    app.roots.state_root / "files" / rec["file_id"], ignore_errors=True
                )
                (app.roots.state_root / files.SESSIONS / rec["file_id"]).unlink(
                    missing_ok=True
                )
        return {"id": a.id, "url": url, "started": started, "watching": watching > 0}

    # -- agents ------------------------------------------------------------------
    @r.op("artifact.create", ArtifactCreate, agent=True)
    async def create(p: ArtifactCreate, caller):
        """Create a Canvas document with artifact.md, artifact.css and
        artifact.js. Edit the returned paths before calling artifact_send.
        Use format="legacy_html" for the historical HTML skeleton, path and
        bridge. Use file_send for final presentations.
        """
        s = own(caller)
        if p.state is not None:
            _sized(p.state, "state")
        if p.format == "canvas_v5":
            return canvas_v5_ops.create(s, p.title, p.caption, p.state)
        a = s.artifacts.create(p.title, p.caption, p.state, write=False)
        run = asyncio.to_thread
        path = await run(artifacts.write_draft, s.drafts, a.id, p.title)
        return {"id": a.id, "path": str(path), "html": artifacts.skeleton(p.title)}

    @r.op("table.send", TableSend, agent=True)
    async def table_send(p: TableSend, caller):
        """Land a built-in interactive table for the person. Pass columns and
        rows, or a Markdown/HTML table; they get filter, search and sort.
        Omit edit (or pass false) for a view-only table; pass true or an
        object to let them edit cells and/or add or remove rows and columns
        as you allow. The Canvas toolbar sends Markdown and table changes.
        Returns the same shape as artifact_send (id, url, started, watching);
        use artifact_read / artifact_update / artifact_close on the id. With
        dock, the page also opens beside the transcript."""
        s = own(caller)
        edit = p.edit
        if isinstance(edit, TableEdit):
            edit = edit.model_dump()
        try:
            state = tables.build_state(
                columns=p.columns,
                rows=p.rows,
                markdown=p.markdown,
                html_src=p.html,
                edit=edit,
                submit_label=p.submit_label,
            )
        except TableError as e:
            raise OpError(e.code, e.message) from e
        a = s.artifacts.create(p.title, p.caption, state, write=False)
        try:
            await asyncio.to_thread(tables.write_draft, s.drafts, a.id, p.title)
            if p.dock is not None:
                try:
                    canvas.place(s.layout, a.id, p.dock, s.dockable)
                except canvas.LayoutError as e:
                    raise OpError("bad_params", str(e)) from e
            out = await land(s, a, p.caption)
        except Exception:
            # Nothing for the agent to edit: drop the draft on any failure.
            if a.id in s.artifacts.items and s.artifacts.items[a.id].status == "draft":
                s.artifacts.close(a.id, None)
            raise
        if p.dock is not None:
            try:
                s.set_layout(canvas.place(s.layout, a.id, p.dock, s.dockable), "agent")
            except canvas.LayoutError as e:
                out |= {"docked": False, "reason": str(e)}
        return out

    @r.op("artifact.send", ArtifactSend, agent=True)
    async def send(p: ArtifactSend, caller):
        """Publish the three Canvas v5 files as the first immutable revision.
        Pass request_id for retries and dock to place it beside the transcript.
        For legacy HTML, markdown seeds the separate block document, and
        a watching browser probes the sandboxed component before it lands.
        A page that throws is refused with page_error. A result with started
        null landed without a completed probe.
        """
        s = own(caller)
        try:
            a = s.artifacts.get(p.id)
        except ArtifactError as e:
            raise _err(e) from e
        if a.canvas_version == 5:
            return canvas_v5_ops.send(s, p)
        if a.status != "draft":
            raise OpError(
                "not_draft",
                f"{p.id} is {a.status}; artifact_update with resend to swap a live page",
            )
        # place() lets the page through before it has landed; a bad dock is
        # refused before anything is stored or probed.
        if p.dock is not None:
            try:
                canvas.place(s.layout, a.id, p.dock, s.dockable)
            except canvas.LayoutError as e:
                raise OpError("bad_params", str(e)) from e
        if p.request_id is not None:
            raise OpError("bad_params", "request_id requires a Canvas v5 document")
        out = await land(s, a, a.caption, p.markdown)
        if p.dock is not None:
            # Against the layout as it is now: the probe can take 3 s, and the
            # person may have moved a pane meanwhile. The page has landed, so a
            # placement that no longer fits is reported, not raised.
            try:
                s.set_layout(canvas.place(s.layout, a.id, p.dock, s.dockable), "agent")
            except canvas.LayoutError as e:
                out |= {"docked": False, "reason": str(e)}
        return out

    @r.op(
        "artifact.read",
        ArtifactRead,
        agent=True,
        access="read",
        names=canvas_v5_ops.OWNER,
    )
    async def read(p: ArtifactRead, caller):
        """Read Canvas v5 source, attributed history and your work-copy paths.
        Use owner for the publishing session's log ID. Pass since to filter
        history and through for a particular snapshot. Historical artifacts
        retain their original state, edits and events.
        """
        actor = own(caller)
        s = reg.open(p.owner) if p.owner is not None else actor
        if canvas_v5_ops.lookup(s, p.id).canvas_version == 5:
            return canvas_v5_ops.read(s, p.id, actor.log_id, p.through, p.since)
        if s is not actor:
            raise OpError("legacy_artifact", "Cross-session reads require Canvas v5")
        try:
            out = s.artifacts.read(p.id)
            if s.artifacts.get(p.id).canvas_version:
                doc = document.load(document_path(app, s, p.id))
                canvas_snapshot = document.snapshot(doc, p.since, p.through)
                out.update(canvas=canvas_snapshot, state=canvas_snapshot["state"])
            return out
        except ArtifactError as e:
            raise _err(e) from e

    @r.op("artifact.update", ArtifactUpdate, agent=True, names=canvas_v5_ops.OWNER)
    async def update(p: ArtifactUpdate, caller):
        """Publish your three Canvas v5 work files with base and request_id.
        Pass owner for another authorized session's document. A conflict
        returns the revision IDs and competing text in the same response.
        For block Canvas, apply a scoped edit at a known revision. Text offsets
        are Unicode code points. A stale overlapping change reports a
        conflict. Component state accepts an optional path into the value.
        A caption change or renderer resend keeps the Canvas document.
        """
        actor = own(caller)
        s = reg.open(p.owner) if p.owner is not None else actor
        if canvas_v5_ops.lookup(s, p.id).canvas_version == 5:
            legacy = {"revision", "edit", "state", "caption", "resend"}
            if p.base is None or p.request_id is None or legacy & p.model_fields_set:
                raise OpError(
                    "bad_params", "Canvas v5 updates require base and request_id"
                )
            return canvas_v5_ops.transact(
                s, p, canvas_v5_ops.agent(actor), "update", working=True
            )
        if s is not actor or p.base is not None or p.request_id is not None:
            raise OpError("legacy_artifact", "Work-copy updates require Canvas v5")
        if p.edit is not None:
            if (
                p.revision is None
                or p.resend
                or p.caption is not None
                or p.state is not None
            ):
                raise OpError(
                    "bad_params", "A scoped edit needs its own revision and call"
                )
            _sized(p.edit.value, "value")
            return apply_edit(
                app,
                s,
                p.id,
                p.revision,
                artifacts.mint_id(),
                "agent",
                p.edit,
            )
        if p.state is None and p.caption is None and not p.resend:
            raise OpError("bad_params", "nothing to change")
        if p.state is not None:
            _sized(p.state, "state")  # before a resend swaps the page
        try:
            a = s.artifacts.live(p.id)
            if a.canvas_version and p.state is not None:
                if p.revision is None or p.resend or p.caption is not None:
                    raise OpError(
                        "bad_params",
                        "Canvas state updates require a revision and a separate call",
                    )
                return apply_edit(
                    app,
                    s,
                    a.id,
                    p.revision,
                    artifacts.mint_id(),
                    "agent",
                    document.Edit(kind="state", block="component", value=p.state),
                )
            if p.resend:
                out = await land(
                    s, a, p.caption if p.caption is not None else a.caption
                )
            elif p.caption is not None:
                s.artifacts.land(a, a.file_id, a.name, p.caption, a.started)
                out = {
                    "id": a.id,
                    "url": files.url(a.file_id, a.name),
                    "started": a.started,
                }
            else:
                out = {
                    "id": a.id,
                    "url": files.url(a.file_id, a.name),
                    "started": a.started,
                }
            if p.state is not None:
                s.artifacts.state(a.id, p.state, "agent")
        except ArtifactError as e:
            raise _err(e) from e
        return out

    @r.op("artifact.close", ArtifactClose, agent=True)
    async def close(p: ArtifactClose, caller):
        """Withdraw a published page, collapsing its card to `label`.
        Closing an unsent Canvas v5 draft removes its ledger and API access
        (read, checkout, and send return no_artifact). It keeps the issued work files
        at their existing paths through close and a server restart.
        Closing an unsent legacy_html draft removes its draft directory."""
        s = own(caller)
        try:
            a = s.artifacts.get(p.id)
            draft = a.status == "draft"
            if draft and a.canvas_version == 5:
                path, _ = canvas_v5_ops.document(s, p.id, live=False)
                path.unlink()
                s.artifacts.close(p.id, p.label, drop=False)
                return "closed"
            s.artifacts.close(p.id, p.label, drop=False)
        except ArtifactError as e:
            raise _err(e) from e
        if draft:
            run = asyncio.to_thread
            await run(artifacts.drop_draft, s.drafts, p.id)
        return "closed"

    # -- the page, through the bridge ----------------------------------------------
    def page(p: PageRef):
        s = reg.open(p.log_id)
        try:
            s.artifacts.get(p.artifact_id)
        except ArtifactError as e:
            raise _err(e) from e
        return s

    @r.op("artifact.state", PageState, names=(("log_id", "session"),))
    async def state(p: PageState, caller):
        s = page(p)
        if s.artifacts.get(p.artifact_id).canvas_version:
            raise OpError(
                "canvas_host_only", "Use the Canvas controls for this artifact"
            )
        _sized(p.state, "state")
        try:
            s.artifacts.state(p.artifact_id, p.state, "page")
        except ArtifactError as e:
            raise _err(e) from e
        return "ok"

    @r.op("artifact.emit", PageEmit, names=(("log_id", "session"),))
    async def emit(p: PageEmit, caller):
        s = page(p)
        if s.artifacts.get(p.artifact_id).canvas_version:
            raise OpError(
                "canvas_host_only", "Use the Canvas controls for this artifact"
            )
        s.check_lock()  # a person does not steer a workflow's node
        _sized(p.data, "data")
        try:
            s.artifacts.event(p.artifact_id, p.name, p.data)
        except ArtifactError as e:
            raise _err(e) from e
        text = artifacts.body(p.data)
        await s.deliver(
            artifacts.header(p.artifact_id, p.name),
            dictation.with_note(text) if p.dictated else text,
        )
        return "ok"

    @r.op("artifact.submit", PageSubmit, names=(("log_id", "session"),))
    async def submit(p: PageSubmit, caller):
        s = page(p)
        if s.artifacts.get(p.artifact_id).canvas_version:
            raise OpError(
                "canvas_host_only", "Use the Canvas controls for this artifact"
            )
        s.check_lock()  # a person does not steer a workflow's node
        _sized(p.data, "data")
        try:
            s.artifacts.submit(p.artifact_id, p.data, p.label)
        except ArtifactError as e:
            raise _err(e) from e
        # The person's own answer: the turn it begins is theirs, as /setup's
        # apply is (Session.person_turn).
        text = artifacts.body(p.data, p.label)
        await s.deliver(
            artifacts.header(p.artifact_id, "submit"),
            dictation.with_note(text) if p.dictated else text,
            by_person=not caller.is_agent,
        )
        return "ok"

    @r.op("artifact.upload", PageUpload, names=(("log_id", "session"),))
    async def upload(p: PageUpload, caller):
        """Move a file the page uploaded (attachment.begin and .put) into the
        session's inbox and wake the agent with its path. It counts as an
        event, and the count comes first, so a refused file stays staged and
        reaches nobody. The page gets the record, for the person to see."""
        s = page(p)
        if s.artifacts.get(p.artifact_id).canvas_version:
            raise OpError(
                "canvas_host_only", "Use the Canvas controls for this artifact"
            )
        s.check_lock()  # a person does not steer a workflow's node
        try:
            s.artifacts.rate(p.artifact_id)
        except ArtifactError as e:
            raise _err(e) from e
        try:
            (rec,) = await asyncio.to_thread(
                att.commit,
                app.roots.state_root,
                p.log_id,
                [p.upload_id],
            )
        except files.FileError as e:
            raise OpError(e.code, e.message) from e
        sent = {k: rec[k] for k in ("name", "path", "mime", "size")}
        try:
            s.artifacts.record_event(p.artifact_id, "upload", sent)
        except ArtifactError:
            pass  # closed while the file moved: the agent is still told where it is
        await s.deliver(
            artifacts.header(p.artifact_id, "upload"),
            att.message("", [rec]),
            by_person=not caller.is_agent,
        )
        return sent

    @r.op("artifact.error", PageError, names=(("log_id", "session"),))
    async def error(p: PageError, caller):
        s = page(p)
        s.check_lock()  # a person does not steer a workflow's node
        if s.artifacts.get(p.artifact_id).canvas_version == 5:
            raise OpError("canvas_host_only", "Use the Canvas v5 host")
        if not s.artifacts.error_wakes(p.artifact_id):
            return "dropped"
        await s.deliver(
            artifacts.header(p.artifact_id, "error"),
            artifacts.body(None, error=(p.message, p.stack)),
        )
        return "ok"

    @r.op("artifact.probed", Probed, names=(("log_id", "session"),))
    async def probed(p: Probed, caller):
        s = reg.open(p.log_id)
        return (
            "ok"
            if s.artifacts.probed(p.probe_id, p.started, p.message, p.stack)
            else "dropped"
        )
