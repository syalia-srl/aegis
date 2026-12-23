"""Immutable three-file snapshots. Only the server opens the database.

A session owns the card. The draft paths are the agent's working copy and
are never populated from a read, nor overwritten by a browser autosave.
"""

import asyncio
import json
import sqlite3
from typing import Any
from contextlib import contextmanager, closing
from pathlib import Path
from pydantic import BaseModel, Field

from . import artifact_changes, artifacts, attachments, tables
from .ops import OpError

FILES = ("md", "css", "js")
LIMIT = 256 * 1024


class Ref(BaseModel, extra="forbid"):
    log_id: str
    artifact_id: str


class State(Ref):
    revision: int = Field(ge=1)
    version: int = Field(ge=0)
    value: Any


class Save(Ref):
    version: int = Field(0, ge=0)
    revision: int = Field(ge=1)
    md: str
    css: str
    js: str


def draft(session, a):
    directory = artifacts.draft_dir(session.drafts, a.id)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key in FILES:
        path = directory / f"artifact.{key}"
        path.touch()
        paths[key] = str(path)
    return dict(id=a.id, title=a.title, revision=0, paths=paths)


def path_for(session, a):
    return session.state_root / "markdown" / session.log_id / f"{a.id}.db"


@contextmanager
def database(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sources
            (revision INTEGER PRIMARY KEY, md TEXT, css TEXT, js TEXT, author TEXT)""")
        db.execute("""CREATE TABLE IF NOT EXISTS interactions
            (version INTEGER PRIMARY KEY, revision INTEGER, value TEXT, review INTEGER)""")
        yield db


def snapshot(db, a, revision=None):
    row = db.execute(
        "SELECT revision,md,css,js FROM sources WHERE ? IS NULL OR revision=? ORDER BY revision DESC LIMIT 1",
        (revision, revision),
    ).fetchone()
    if not row:
        raise OpError("bad_revision", "No such published revision")
    return dict(
        id=a.id,
        title=a.title,
        closed=a.status == "closed",
        revision=row[0],
        md=row[1],
        css=row[2],
        js=row[3],
    )


def interaction(db):
    row = db.execute(
        "SELECT version,value,review FROM interactions ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if not row:
        return dict(version=0, state=None, review=False)
    return dict(version=row[0], state=json.loads(row[1]), review=bool(row[2]))


def compatible(old, new):
    if old["js"] != new["js"]:
        return False
    if old["md"] == new["md"]:
        return True

    def shape(text):
        # Ignore plain Markdown paragraphs and heading text only outside
        # controls. Keep labels, HTML blocks, code and nested text intact.
        from html5lib import parseFragment
        from markdown_it import MarkdownIt

        md = MarkdownIt("commonmark", {"html": True})
        tokens = md.parse(text)
        for token in tokens:
            if token.type in ("paragraph_open", "heading_open"):
                token.attrSet("data-markdown-prose", "")
        html = md.renderer.render(tokens, md.options, {})
        root = parseFragment(html, namespaceHTMLElements=False, scripting=True)
        keep = []
        for node in root:
            # Text after a complete block may still be part of the same
            # Markdown HTML token. Only ignore it outside the element.
            if node.tail and node.tail.startswith("\n"):
                node.tail = None
            if "data-markdown-prose" in node.attrib:
                if node.tag == "p" and not len(node):
                    continue
                if not len(node):
                    node.text = None
                elif node[-1].tail and node[-1].tail.startswith("\n"):
                    node[-1].tail = None
            keep.append(node)
        root[:] = keep
        return [(n.tag, n.attrib, n.text, n.tail, len(n)) for n in root.iter()]

    return shape(old["md"]) == shape(new["md"])


def binding_for(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='table_policy'").fetchone():
        return json.loads(db.execute("SELECT binding FROM table_policy").fetchone()[0])
    return None


def reconcile(db, binding, old, new, state):
    if not binding:
        return state if state is not None and compatible(old, new) else None

    # A partial source must expose no old answers to Interactive or Send.
    # Keep one private baseline across saves, even if an invalid numeric
    # grid mounts and writes its own state before the next keystroke.
    db.execute("CREATE TABLE IF NOT EXISTS table_repair (revision INTEGER, value TEXT)")
    if old["js"] != new["js"]:
        db.execute("DELETE FROM table_repair")
        return None
    repair = db.execute(
        "SELECT md,value FROM table_repair JOIN sources USING(revision)"
    ).fetchone()
    if not repair and old["md"] == new["md"]:
        return state
    try:
        grid = tables.source_grid(binding, new["md"])
    except tables.TableError:
        if not repair and state is not None:
            db.execute(
                "INSERT INTO table_repair VALUES (?,?)",
                (old["revision"], json.dumps(state, allow_nan=False)),
            )
        return None
    if repair:
        db.execute("DELETE FROM table_repair")
        return tables.reconcile_grid(binding, repair[0], grid, json.loads(repair[1]))
    return tables.reconcile_grid(binding, old["md"], grid, state)


def current_interaction(db, a):
    prior = interaction(db)
    if not prior["review"]:
        return prior
    # Older servers copied a blocked value forward across publications.
    # Replay from its last confirmed source, leaving frozen versions intact.
    row = db.execute(
        "SELECT revision,value FROM interactions WHERE review=0 ORDER BY version DESC LIMIT 1"
    ).fetchone()
    latest = snapshot(db, a)["revision"]
    value = None
    if row:
        binding = binding_for(db)
        old, value = snapshot(db, a, row[0]), json.loads(row[1])
        for revision in range(row[0] + 1, latest + 1):
            new = snapshot(db, a, revision)
            value = reconcile(db, binding, old, new, value)
            old = new
            if value is None and not binding:
                break
    return record(db, latest, value)


def record(db, revision, value):
    db.execute(
        "INSERT INTO interactions (revision,value,review) VALUES (?,?,?)",
        (revision, json.dumps(value, allow_nan=False), False),
    )
    return interaction(db)


def publish(session, a, base, files=None, version=None, *, table=None):
    if base is None:
        raise OpError("bad_revision", "Specify the Markdown base revision")
    author = "person" if files is not None else "agent"
    if files is None:
        directory = artifacts.draft_dir(session.drafts, a.id)
        files = {}
        for key in FILES:
            path = directory / f"artifact.{key}"
            try:
                if not path.is_file() or path.is_symlink():
                    raise OpError("bad_file", f"Expected a regular file: {path.name}")
                with path.open("rb") as f:
                    files[key] = f.read(LIMIT + 1).decode()
            except (OSError, UnicodeError) as e:
                raise OpError("unreadable", f"Cannot read {path.name} as UTF-8") from e
    if sum(len(files[k].encode()) for k in FILES) > LIMIT:
        raise OpError("too_large", "Sources must fit in 256 KiB together")
    with database(path_for(session, a)) as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT coalesce(max(revision),0) FROM sources"
        ).fetchone()[0]
        prior = current_interaction(db, a)
        if current != base or (version is not None and prior["version"] != version):
            return dict(error="conflict", base=base, current=current)
        if table is not None:
            db.execute("CREATE TABLE table_policy (binding TEXT)")
            db.execute(
                "INSERT INTO table_policy VALUES (?)",
                (json.dumps(dict(columns=table["columns"], edit=table["edit"])),),
            )
        if base and prior["version"]:
            binding = binding_for(db)
            old = snapshot(db, a)
            value = reconcile(db, binding, old, files, prior["state"])
            prior = record(db, base + 1, value)
            # A queued Send can follow this local save, including a partial
            # step on the way to a repair. Never authorize a state reset.
            if binding and (
                value is not None or db.execute("SELECT 1 FROM table_repair").fetchone()
            ):
                prior["reconciled"] = True
        elif not base and a.state is not None:
            prior = record(db, 1, a.state)
        db.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?)",
            (base + 1, *[files[k] for k in FILES], author),
        )
    if a.status == "draft":
        session.artifacts.land(a, "", "artifact.md", a.caption, None)
    elif author == "agent":
        session.record_artifact(
            {"kind": "artifact_markdown", "artifact_id": a.id, "revision": base + 1}
        )
    return dict(id=a.id, revision=base + 1, **(prior if author == "person" else {}))


def resolve(app, p, *, reading=False):
    session = app.sessions.open(p.log_id)
    try:
        a = (
            session.artifacts.get(p.artifact_id)
            if reading
            else session.artifacts.live(p.artifact_id)
        )
    except artifacts.ArtifactError as e:
        raise OpError(e.code, e.message) from e
    if not a.markdown or a.status == "draft":
        raise OpError("bad_format", "Expected a Markdown artifact")
    return session, a


class Send(Ref):
    nonce: str = Field(pattern=r"^[a-f0-9-]{36}$")
    revision: int = Field(ge=1)
    version: int = Field(ge=0)
    attachments: list[str] = Field(max_length=attachments.MAX_FILES)


def freeze(db, a, p, previous):
    sources = snapshot(db, a, p.revision)
    state = response = None
    if p.version:
        row = db.execute(
            "SELECT value,review FROM interactions WHERE version=? AND revision=?",
            (p.version, p.revision),
        ).fetchone()
        if not row or row[1]:
            raise OpError("bad_version", "No confirmed answers for that revision")
        state = json.loads(row[0])
        if isinstance(state, dict):
            response = state.get("response")
    elif db.execute(
        "SELECT 1 FROM interactions WHERE revision=?", (p.revision,)
    ).fetchone():
        raise OpError("bad_version", "Specify the saved version")
    if binding := binding_for(db):
        try:
            # A send from Source need not mount the grid first.
            response = tables.validate_response(
                binding, response, sources["md"], from_source=state is None
            )
        except tables.TableError as error:
            raise OpError(error.code, error.message) from error
    before = snapshot(db, a, previous["revision"] if previous else 1)
    if previous:
        baseline = previous["response"]
    elif binding:
        columns, rows = tables.source_grid(binding, before["md"])
        baseline = dict(columns=columns, rows=rows)
    else:
        baseline = a.state.get("response") if isinstance(a.state, dict) else None
    changes = ["artifact." + key for key in FILES if sources[key] != before[key]]
    text = artifact_changes.message(
        sources,
        before,
        p.version,
        previous["version"] if previous else 0,
        response,
        baseline,
        changes,
        grid=bool(binding),
    )
    return dict(
        **p.model_dump(exclude={"log_id"}),
        accepted=False,
        text=text,
        changes=changes,
        response=response,
    )


@contextmanager
def receipts(session):
    path = session.state_root / "markdown" / session.log_id / "receipts.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS sends
          (nonce TEXT PRIMARY KEY, artifact TEXT, revision INTEGER, receipt TEXT, accepted INTEGER)""")
        yield db


def accept(store, nonce):
    # A retry may be accepted after a newer reservation. Keep accepted
    # receipts in delivery order, including databases from older builds.
    store.execute(
        "UPDATE sends SET accepted=1, rowid=(SELECT max(rowid)+1 FROM sends) "
        "WHERE nonce=? AND NOT accepted",
        (nonce,),
    )


def reserve(session, a, p):
    # The ordinary message lane scopes nonces to the session, not the card.
    with receipts(session) as store:
        # Reservations now run in worker threads. A concurrent retry must
        # observe the first receipt before deciding whether to insert.
        store.execute("BEGIN IMMEDIATE")
        row = store.execute(
            "SELECT receipt,accepted FROM sends WHERE nonce=?", (p.nonce,)
        ).fetchone()
        if row:
            receipt = json.loads(row[0])
            if any(
                receipt[k] != v for k, v in p.model_dump(exclude={"log_id"}).items()
            ):
                raise OpError(
                    "nonce_conflict", "That request already names different content"
                )
            return receipt | dict(accepted=bool(row[1]))
        previous = store.execute(
            "SELECT receipt FROM sends WHERE accepted AND artifact=? ORDER BY rowid DESC LIMIT 1",
            (a.id,),
        ).fetchone()
        with database(path_for(session, a)) as db:
            receipt = freeze(db, a, p, json.loads(previous[0]) if previous else None)
        store.execute(
            "INSERT INTO sends VALUES(?,?,?,?,0)",
            (p.nonce, a.id, p.revision, json.dumps(receipt)),
        )
        return receipt


def confirm(session, nonce):
    with receipts(session) as db:
        accept(db, nonce)


def register(app):
    @app.registry.op("markdown.read", Ref, names=(("log_id", "session"),))
    async def read(p: Ref, caller):
        session, a = resolve(app, p, reading=True)
        with database(path_for(session, a)) as db:
            db.execute("BEGIN IMMEDIATE")
            return snapshot(db, a) | current_interaction(db, a)

    @app.registry.op("markdown.save", Save, names=(("log_id", "session"),))
    async def save(p: Save, caller):
        session, a = resolve(app, p)
        return publish(
            session, a, p.revision, p.model_dump(include=set(FILES)), p.version
        )

    @app.registry.op("markdown.state", State, names=(("log_id", "session"),))
    async def state(p: State, caller):
        session, a = resolve(app, p)
        if artifacts.json_size(p.value) > artifacts.MAX_STATE_BYTES:
            raise OpError("too_large", "State must fit in 64 KiB")
        with database(path_for(session, a)) as db:
            db.execute("BEGIN IMMEDIATE")
            prior = current_interaction(db, a)
            if (
                snapshot(db, a)["revision"] != p.revision
                or p.version != prior["version"]
            ):
                return {"error": "conflict"}
            if p.value is None and binding_for(db):
                raise OpError("table_policy", "A table requires a response.")
            return dict(revision=p.revision, **record(db, p.revision, p.value))

    deliveries: dict[tuple[str, str], asyncio.Task] = {}

    @app.registry.op("markdown.send", Send, names=(("log_id", "session"),))
    async def send(p: Send, caller):
        session, a = resolve(app, p)
        receipt = await asyncio.to_thread(reserve, session, a, p)
        if receipt["accepted"]:
            return receipt

        async def deliver():
            await app.registry.call(
                "session.send",
                dict(
                    log_id=p.log_id,
                    text=receipt["text"],
                    canvas=True,
                    nonce="md:" + p.nonce,
                    attachments=receipt["attachments"],
                ),
                caller,
            )
            await asyncio.to_thread(confirm, session, p.nonce)
            return receipt | dict(accepted=True)

        key = (p.log_id, p.nonce)
        if key not in deliveries:
            task = deliveries[key] = asyncio.create_task(deliver())

            def finished(f):
                deliveries.pop(key, None)
                if not f.cancelled():
                    f.exception()

            task.add_done_callback(finished)
        return await asyncio.shield(deliveries[key])
